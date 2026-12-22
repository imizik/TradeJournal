import json
import logging
import os
import time
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import exists, update
from sqlmodel import Session, delete, select

from app.database import get_session
from app.engine.jobs import (
    JOB_POLYGON_ENRICH,
    create_polygon_enrichment_job,
    job_status,
    latest_job,
    running_job,
)
from app.engine.email_parser import ParsedFill, ParsedRoll
from app.engine.option_rolls import resolve_rolls, unresolved_rolls
from app.engine.reconstructor import FillInput, reconstruct
from app.engine.robinhood_fills import email_already_written, written_email_ids
from app.engine.job_runtime import submit_job
from app.environment import require_destructive_confirmation
from app.models import (
    Account, DailyReviewRecord, FILL_LIGHT, Fill, FillMarketContext, FillOut, OptionRollOrder, RobinhoodReconciliation, Trade, TradeFill, TradeTag, TradePathMetrics,
)

MANUAL_FILLS_BACKUP = Path(__file__).parent.parent.parent / "data" / "manual_fills.json"


def _manual_fills_backup_path() -> Path:
    """Return the configured backup path, preserving the production default."""
    return Path(os.environ.get("TJ_MANUAL_FILLS_BACKUP", str(MANUAL_FILLS_BACKUP)))

log = logging.getLogger(__name__)

router = APIRouter()
ET = ZoneInfo("America/New_York")

_ACCOUNT_NAMES = {
    "roth_ira": "Roth IRA",
    "individual": "Individual",
    "traditional_ira": "Traditional IRA",
}
_OPTION_SIDES = {"buy_to_open", "sell_to_open", "buy_to_close", "sell_to_close"}
_STOCK_SIDES = {"buy", "sell"}
_STORED_PLACES = Decimal("0.000001")  # quantities, prices and strikes are stored to six places


def _get_or_create_account(session: Session, last4: str, account_type: str) -> Account:
    """Look up account by last4, creating it if it doesn't exist yet."""
    normalized_last4 = last4.strip()
    if account_type == "roth_ira" and not normalized_last4:
        normalized_last4 = "8267"

    account = session.exec(select(Account).where(Account.last4 == normalized_last4)).first()
    if not account:
        account = Account(
            id=uuid.uuid4(),
            name=_ACCOUNT_NAMES.get(account_type, account_type.replace("_", " ").title()),
            type=account_type,
            last4=normalized_last4,
        )
        session.add(account)
        session.flush()
    return account


def _clear_derived_trade_data(session: Session) -> None:
    session.exec(delete(TradePathMetrics))
    session.exec(delete(TradeTag))
    session.exec(delete(TradeFill))
    session.exec(delete(Trade))
    session.flush()


def backup_manual_fills(session: Session) -> None:
    """Serialize all manual fills to the configured backup for recovery."""
    fills = session.exec(select(Fill).options(*FILL_LIGHT).where(Fill.raw_email_id.like("manual:%"))).all()
    data = [
        {
            "id": str(f.id),
            "account_id": str(f.account_id),
            "ticker": f.ticker,
            "instrument_type": f.instrument_type,
            "side": f.side,
            "contracts": str(f.contracts),
            "price": str(f.price),
            "executed_at": f.executed_at.isoformat(),
            "raw_email_id": f.raw_email_id,
            "option_type": f.option_type,
            "strike": str(f.strike) if f.strike is not None else None,
            "expiration": f.expiration.isoformat() if f.expiration else None,
            "iv_at_fill": f.iv_at_fill,
            "delta_at_fill": f.delta_at_fill,
            "iv_rank_at_fill": f.iv_rank_at_fill,
            "underlying_price_at_fill": f.underlying_price_at_fill,
        }
        for f in fills
    ]
    backup_path = _manual_fills_backup_path()
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path.write_text(json.dumps(data, indent=2))
    log.info("Backed up %d manual fill(s) to %s", len(data), backup_path)


def restore_manual_fills_from_backup(session: Session) -> int:
    """Re-insert manual fills from backup file that are missing from the DB.

    Called on startup (covers deleted-DB scenario) and after resync-all as a
    safety net. Returns the number of fills restored.
    """
    backup_path = _manual_fills_backup_path()
    if not backup_path.exists():
        return 0
    try:
        data = json.loads(backup_path.read_text())
    except Exception:
        log.warning("Could not read manual fills backup at %s", backup_path)
        return 0

    existing_ids = set(
        session.exec(select(Fill.raw_email_id).where(Fill.raw_email_id.like("manual:%"))).all()
    )

    restored = 0
    for item in data:
        if item["raw_email_id"] in existing_ids:
            continue
        # Ensure the account still exists (re-seeded by lifespan hook on startup)
        account_id = uuid.UUID(item["account_id"])
        if not session.get(Account, account_id):
            log.warning("Skipping manual fill %s — account %s not found", item["raw_email_id"], account_id)
            continue
        session.add(Fill(
            id=uuid.UUID(item["id"]),
            account_id=account_id,
            ticker=item["ticker"],
            instrument_type=item["instrument_type"],
            side=item["side"],
            contracts=Decimal(item["contracts"]),
            price=Decimal(item["price"]),
            executed_at=_normalize_executed_at(datetime.fromisoformat(item["executed_at"])),
            raw_email_id=item["raw_email_id"],
            option_type=item.get("option_type"),
            strike=Decimal(item["strike"]) if item.get("strike") else None,
            expiration=date.fromisoformat(item["expiration"]) if item.get("expiration") else None,
            iv_at_fill=item.get("iv_at_fill"),
            delta_at_fill=item.get("delta_at_fill"),
            iv_rank_at_fill=item.get("iv_rank_at_fill"),
            underlying_price_at_fill=item.get("underlying_price_at_fill"),
        ))
        restored += 1

    if restored:
        session.flush()
        log.info("Restored %d manual fill(s) from backup", restored)
    return restored


def _normalize_executed_at(executed_at: datetime) -> datetime:
    if executed_at.tzinfo is None:
        return executed_at
    return executed_at.astimezone(ET).replace(tzinfo=None)


def _known_email_ids(session: Session) -> set[str]:
    known_ids: set[str] = {raw_id for raw_id in session.exec(select(Fill.raw_email_id)).all() if raw_id}
    known_ids |= set(session.exec(select(OptionRollOrder.raw_email_id)).all())
    # An email for an order already written from Robinhood's order history (a recurring buy) is recorded there, never
    # imported as a second fill (docs/robinhood-order-fills.md). Empty unless that switch has written something.
    return known_ids | written_email_ids(session)


def _parsed_values(parsed: ParsedFill) -> dict[str, object]:
    """What an execution email says about a fill, by Fill column; the account is looked up apart."""
    return {
        "ticker": parsed.ticker,
        "instrument_type": parsed.instrument_type,
        "side": parsed.side,
        "contracts": parsed.contracts,
        "price": parsed.price,
        "executed_at": _normalize_executed_at(parsed.executed_at),
        "option_type": parsed.option_type,
        "strike": parsed.strike,
        "expiration": parsed.expiration,
    }


def _save_parsed_fills(session: Session, parsed_fills: list[ParsedFill | ParsedRoll], known_ids: set[str]) -> int:
    """Add each email not in ``known_ids`` (updated in place). Commits nothing."""
    account_cache: dict[str, Account] = {}
    saved = 0

    for parsed_fill in parsed_fills:
        if parsed_fill.raw_email_id in known_ids:
            continue

        if isinstance(parsed_fill, ParsedRoll):
            session.add(OptionRollOrder(raw_email_id=parsed_fill.raw_email_id, ticker=parsed_fill.ticker,
                                        contracts=parsed_fill.contracts, net_per_contract=parsed_fill.net_per_contract,
                                        credit_mentioned=parsed_fill.credit_mentioned,
                                        executed_at=_normalize_executed_at(parsed_fill.executed_at)))
            known_ids.add(parsed_fill.raw_email_id)
            saved += 1  # the push path rebuilds only when something was saved
            continue

        if parsed_fill.account_last4 not in account_cache:
            account_cache[parsed_fill.account_last4] = _get_or_create_account(
                session,
                parsed_fill.account_last4,
                parsed_fill.account_type,
            )
        account = account_cache[parsed_fill.account_last4]

        if email_already_written(session, parsed_fill, account.last4):
            known_ids.add(parsed_fill.raw_email_id)
            continue

        session.add(Fill(id=uuid.uuid4(), account_id=account.id, raw_email_id=parsed_fill.raw_email_id,
                         **_parsed_values(parsed_fill)))
        known_ids.add(parsed_fill.raw_email_id)
        saved += 1
    return saved


def _start_enrichment(session: Session) -> dict[str, object]:
    """Start durable enrichment work in the background so the response returns immediately."""
    if not running_job(session, JOB_POLYGON_ENRICH):
        job = create_polygon_enrichment_job(session, range_value="all")
        if job.total:
            _start_job_thread(job.id)
            return {"enrich_started": True, "enrich_total": job.total, "enrich_job_id": str(job.id)}
    return {"enrich_started": False, "enrich_total": 0, "enrich_job_id": None}


def _import_fills_from_gmail(
    session: Session,
    *,
    start_enrichment: bool = True,
    message_ids: list[str] | None = None,
) -> dict[str, int]:
    """Search Gmail for new execution emails, or import only `message_ids`.

    The search starts a day before the newest fill. Both paths share the parser and the raw_email_id dedupe below.
    """
    from app.engine.gmail_poller import GmailPollingError, poll_fills_by_ids, poll_new_fills

    t0 = time.monotonic()
    log.info("BEGIN /fills/import")

    known_ids = _known_email_ids(session)
    log.info("Loaded %d known email IDs", len(known_ids))

    try:
        if message_ids is not None:
            log.info("Fetching %d Gmail message(s) from history", len(message_ids))
            parsed_fills = poll_fills_by_ids(message_ids, known_ids=known_ids)
        else:
            latest_fill = session.exec(select(Fill).options(*FILL_LIGHT).order_by(Fill.executed_at.desc())).first()
            since_date: str | None = None
            if latest_fill and latest_fill.executed_at:
                d = latest_fill.executed_at.date() - timedelta(days=1)
                since_date = d.strftime("%Y/%m/%d")
            log.info("Polling Gmail since_date=%s", since_date)
            log.info("Calling Gmail poller for /fills/import")
            parsed_fills = poll_new_fills(known_ids=known_ids, since_date=since_date)
    except GmailPollingError as exc:
        log.warning("FAIL /fills/import: %s", exc)
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    log.info("Gmail poll returned %d new fills in %.1fs", len(parsed_fills), time.monotonic() - t0)

    saved = _save_parsed_fills(session, parsed_fills, known_ids)
    session.commit()
    log.info("Import complete: saved=%d elapsed=%.1fs", saved, time.monotonic() - t0)

    enrichment = {"enrich_started": False, "enrich_total": 0, "enrich_job_id": None}
    if saved > 0 and start_enrichment:
        enrichment = _start_enrichment(session)

    log.info("END /fills/import")
    return {
        "saved": saved,
        "skipped": len(parsed_fills) - saved,
        **enrichment,
    }


def _fill_inputs(session: Session) -> list[FillInput]:
    return [
        FillInput(
            id=fill.id,
            account_id=fill.account_id,
            ticker=fill.ticker,
            instrument_type=fill.instrument_type,
            side=fill.side,
            contracts=fill.contracts,
            price=fill.price,
            executed_at=fill.executed_at,
            option_type=fill.option_type,
            strike=fill.strike,
            expiration=fill.expiration,
        )
        for fill in session.exec(select(Fill).options(*FILL_LIGHT).order_by(Fill.executed_at)).all()
    ]


def has_unmatched_fills(session: Session) -> bool:
    """A saved fill that a rebuild would put in a trade is in none yet: the import committed and the rebuild after it
    never ran. A two-leg roll the rebuild could now turn into fills counts too; it is tried on a session of its own and
    rolled back. A sale of something never bought is in no trade either way, so it does not count."""
    if unresolved_rolls(session):
        with Session(session.get_bind()) as trial:
            resolvable = resolve_rolls(trial)
            trial.rollback()
        if resolvable:
            return True
    waiting = set(session.exec(select(Fill.id).where(~exists().where(TradeFill.fill_id == Fill.id))).all())
    return bool(waiting) and any(link.fill_id in waiting for link in reconstruct(_fill_inputs(session)).trade_fills)


def _persist_rebuild(session: Session, anomalies_label: str) -> tuple[int, list[str]]:
    resolve_rolls(session)
    fill_inputs = _fill_inputs(session)
    if not fill_inputs:
        return 0, []
    result = reconstruct(fill_inputs)

    for trade in result.trades:
        session.add(Trade(
            id=trade.id,
            account_id=trade.account_id,
            ticker=trade.ticker,
            instrument_type=trade.instrument_type,
            option_type=trade.option_type,
            strike=trade.strike,
            expiration=trade.expiration,
            contracts=trade.contracts,
            avg_entry_premium=trade.avg_entry_premium,
            avg_exit_premium=trade.avg_exit_premium,
            total_premium_paid=trade.total_premium_paid,
            realized_pnl=trade.realized_pnl,
            pnl_pct=trade.pnl_pct,
            hold_duration_mins=trade.hold_duration_mins,
            entry_time_bucket=trade.entry_time_bucket,
            expired_worthless=trade.expired_worthless,
            opened_at=trade.opened_at,
            closed_at=trade.closed_at,
            status=trade.status,
        ))

    for trade_fill in result.trade_fills:
        session.add(TradeFill(
            trade_id=trade_fill.trade_id,
            fill_id=trade_fill.fill_id,
            role=trade_fill.role,
        ))

    if result.anomalies:
        log.warning("%s anomalies: %s", anomalies_label, result.anomalies)

    return len(result.trades), result.anomalies


def _current_trade_fingerprints(session: Session) -> dict[uuid.UUID, str]:
    """Fingerprint every current trade by its status + fills (one bulk read)."""
    from app.engine.trade_path import trade_inputs_fingerprint

    trades = {t.id: t for t in session.exec(select(Trade)).all()}
    if not trades:
        return {}
    trade_fills = session.exec(select(TradeFill)).all()
    fill_ids = [tf.fill_id for tf in trade_fills]
    fills = session.exec(select(Fill).options(*FILL_LIGHT).where(Fill.id.in_(fill_ids))).all() if fill_ids else []
    fill_by_id = {f.id: f for f in fills}
    fills_by_trade: dict[uuid.UUID, list[Fill]] = {}
    for tf in trade_fills:
        fill = fill_by_id.get(tf.fill_id)
        if fill is not None:
            fills_by_trade.setdefault(tf.trade_id, []).append(fill)
    return {
        trade_id: trade_inputs_fingerprint(trade, fills_by_trade.get(trade_id, []))
        for trade_id, trade in trades.items()
    }


def _rebuild_trades(
    session: Session,
    anomalies_label: str,
    *,
    preserve_path_metrics: bool = True,
) -> tuple[int, list[str]]:
    """Clear and rebuild derived trades, reusing still-valid path metrics.

    Path metrics are expensive (minute-bar reads per trade), so a normal rebuild
    should not throw them all away. Trade ids are stable across rebuilds, so a
    metrics row stays valid as long as its trade's inputs (status + fills) are
    unchanged. We snapshot existing rows, do the normal full clear + rebuild,
    then re-insert only the rows whose stored fingerprint still matches the
    rebuilt trade. Dirty or orphaned rows are simply not re-inserted, so the
    trade-path job recomputes exactly those.

    Snapshot-and-reinsert (rather than keeping rows in place) keeps this
    foreign-key safe: TradePathMetrics references Trade, so the rows cannot
    survive the Trade delete on Postgres.

    preserve_path_metrics=False drops every row, for a full recompute.
    """
    old_trades = session.exec(select(Trade)).all()
    saved_annotations = {t.id: (t.ai_review, t.roll_group_id, {
        column.name: getattr(t, column.name) for column in Trade.__table__.columns
    }) for t in old_trades}
    saved_tags = [(t.trade_id, t.tag_id) for t in session.exec(select(TradeTag)).all()]
    for trade in old_trades:
        session.expunge(trade)
    saved_metrics: list[dict] = []
    if preserve_path_metrics:
        columns = list(TradePathMetrics.__table__.columns.keys())
        rows = session.exec(select(TradePathMetrics)).all()
        saved_metrics = [{col: getattr(row, col) for col in columns} for row in rows]
        # Detach the old instances so re-inserting the same primary keys after
        # the bulk delete does not collide in the identity map.
        for row in rows:
            session.expunge(row)

    _clear_derived_trade_data(session)
    rebuilt, anomalies = _persist_rebuild(session, anomalies_label=anomalies_label)

    session.flush()
    current_trades = {t.id: t for t in session.exec(select(Trade)).all()}
    affected_days = set()
    for trade_id, (review, roll_group, old_values) in saved_annotations.items():
        trade = current_trades.get(trade_id)
        changed = trade is None or any(old_values[key] != getattr(trade, key) for key in (
            "ticker", "instrument_type", "option_type", "strike", "expiration", "account_id",
            "opened_at", "closed_at", "status", "contracts", "avg_entry_premium", "avg_exit_premium", "realized_pnl",
        ))
        if changed:
            for value in (old_values["opened_at"], old_values["closed_at"],
                          trade.opened_at if trade else None, trade.closed_at if trade else None):
                if value:
                    affected_days.add(value.date())
        if trade is None:
            continue
        trade.roll_group_id = roll_group
        if review and changed:
            try:
                parsed = json.loads(review)
                if isinstance(parsed, dict):
                    parsed["source_data_stale"] = True
                    review = json.dumps(parsed)
            except (ValueError, TypeError):
                pass  # Preserve an older free-form review verbatim.
        trade.ai_review = review
        session.add(trade)
    for trade_id, trade in current_trades.items():
        if trade_id not in saved_annotations:
            for value in (trade.opened_at, trade.closed_at):
                if value:
                    affected_days.add(value.date())
    if affected_days:
        for saved in session.exec(select(DailyReviewRecord).where(DailyReviewRecord.day.in_(affected_days))).all():
            try:
                review = json.loads(saved.review_json)
                if isinstance(review, dict):
                    review["source_data_stale"] = True
                    saved.review_json = json.dumps(review)
                    session.add(saved)
            except (ValueError, TypeError):
                pass
    for trade_id, tag_id in saved_tags:
        if trade_id in current_trades:
            session.add(TradeTag(trade_id=trade_id, tag_id=tag_id))

    if preserve_path_metrics and saved_metrics:
        session.flush()
        current = _current_trade_fingerprints(session)
        restored = 0
        for row in saved_metrics:
            trade_id = row.get("trade_id")
            fingerprint = row.get("inputs_fingerprint")
            if trade_id in current and fingerprint and fingerprint == current[trade_id]:
                session.add(TradePathMetrics(**row))
                restored += 1
        log.info(
            "%s: reused %d/%d trade path metric row(s) across rebuild",
            anomalies_label, restored, len(saved_metrics),
        )

    return rebuilt, anomalies


def _same_value(stored, parsed) -> bool:
    if isinstance(parsed, Decimal) and stored is not None:
        return Decimal(str(stored)).quantize(_STORED_PLACES) == parsed.quantize(_STORED_PLACES)
    return stored == parsed


def _delete_fills(session: Session, ids: list[uuid.UUID]) -> None:
    """Delete fills about to be written again, with what describes their old values. No trade may still link to them."""
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        session.exec(delete(FillMarketContext).where(FillMarketContext.fill_id.in_(batch)))
        # A Robinhood order paired with the old values is paired again on the next pass.
        session.exec(update(RobinhoodReconciliation).where(RobinhoodReconciliation.fill_id.in_(batch)).values(fill_id=None))
        session.exec(delete(Fill).where(Fill.id.in_(batch)))
    session.expire_all()


def resync_from_gmail(session: Session, anomalies_label: str) -> dict[str, object]:
    """Make the email fills what their emails say, then rebuild. The caller commits.

    Every email is read before anything changes, and one that cannot be read stops the resync, so a Gmail failure
    leaves the journal as it was. A fill that already matches its email is untouched: it keeps its id, and with it its
    market context and its trade's id, reviews and tags. One that differs is written afresh under the same id. One
    with no readable email (deleted from Gmail, or never imported from it) stays as it is and is counted in ``kept``.
    A roll's derived fills are derived again, under their old ids, only on a ticker where some fill changed.
    """
    from app.engine.gmail_poller import GmailPollingError, poll_new_fills

    try:
        parsed = poll_new_fills(known_ids=set(), strict=True)
    except GmailPollingError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    before = _known_email_ids(session)
    restore_manual_fills_from_backup(session)
    emails = {item.raw_email_id: item for item in parsed if isinstance(item, ParsedFill)}
    last4 = {account.id: account.last4 for account in session.exec(select(Account)).all()}
    kept, rewrite, changed = 0, {}, set()
    for fill in session.exec(select(Fill).options(*FILL_LIGHT)).all():
        email = emails.get(fill.raw_email_id)
        if email is None:
            kept += ":" not in fill.raw_email_id  # a prefix marks a fill no email made
            continue
        same_account = email.account_last4 in ("", last4.get(fill.account_id))  # an email with no digits says nothing
        if not same_account or not all(
                _same_value(getattr(fill, name), value) for name, value in _parsed_values(email).items()):
            rewrite[fill.id] = email, fill.account_id if same_account else None
            changed |= {fill.ticker, email.ticker}

    session.exec(delete(TradeFill))  # the rebuild below writes every trade link again
    _delete_fills(session, list(rewrite))
    for fill_id, (email, account_id) in rewrite.items():
        account_id = account_id or _get_or_create_account(session, email.account_last4, email.account_type).id
        session.add(Fill(id=fill_id, account_id=account_id, raw_email_id=email.raw_email_id, **_parsed_values(email)))
    saved = _save_parsed_fills(session, parsed, _known_email_ids(session))
    session.flush()

    for source in (Fill, OptionRollOrder):
        changed |= {ticker for raw_id, ticker in session.exec(select(source.raw_email_id, source.ticker)).all()
                    if raw_id not in before}
    rolls = {raw_id: fill_id for raw_id, fill_id in session.exec(select(Fill.raw_email_id, Fill.id).where(
        Fill.raw_email_id.like("roll:%"), Fill.ticker.in_(changed))).all()}
    _delete_fills(session, list(rolls.values()))
    resolve_rolls(session, rolls)
    rebuilt, anomalies = _rebuild_trades(session, anomalies_label=anomalies_label)
    log.warning("%s: %d added, %d corrected, %d with no email kept", anomalies_label, saved, len(rewrite), kept)
    return {"saved": saved, "corrected": len(rewrite), "kept": kept, "trades_rebuilt": rebuilt, "anomalies": anomalies}


class FillCreate(BaseModel):
    account_id: uuid.UUID
    ticker: str
    instrument_type: str
    side: str
    contracts: Decimal
    price: Decimal
    executed_at: datetime
    option_type: str | None = None
    strike: Decimal | None = None
    expiration: date | None = None
    raw_email_id: str | None = None


class FillCreateResponse(BaseModel):
    fill: Fill
    trades_rebuilt: int
    anomalies: list[str]


def _validated_fill_values(body: FillCreate, session: Session) -> dict[str, object]:
    account = session.get(Account, body.account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    ticker = body.ticker.strip().upper()
    if not ticker:
        raise HTTPException(status_code=400, detail="Ticker is required")
    if body.contracts <= 0:
        raise HTTPException(status_code=400, detail="Quantity must be greater than zero")
    if body.price <= 0:
        raise HTTPException(status_code=400, detail="Price must be greater than zero")

    if body.instrument_type not in {"stock", "option"}:
        raise HTTPException(status_code=400, detail="Instrument type must be stock or option")

    if body.instrument_type == "option":
        if body.side not in _OPTION_SIDES:
            raise HTTPException(status_code=400, detail="Option fills must use an options side")
        if body.option_type not in {"call", "put"}:
            raise HTTPException(status_code=400, detail="Option type must be call or put")
        if body.strike is None or body.strike <= 0:
            raise HTTPException(status_code=400, detail="Option strike must be greater than zero")
        if body.expiration is None:
            raise HTTPException(status_code=400, detail="Option expiration is required")
    else:
        if body.side not in _STOCK_SIDES:
            raise HTTPException(status_code=400, detail="Stock fills must use buy or sell")

    return {
        "account_id": account.id,
        "ticker": ticker,
        "instrument_type": body.instrument_type,
        "side": body.side,
        "contracts": body.contracts,
        "price": body.price,
        "executed_at": _normalize_executed_at(body.executed_at),
        "option_type": body.option_type if body.instrument_type == "option" else None,
        "strike": body.strike if body.instrument_type == "option" else None,
        "expiration": body.expiration if body.instrument_type == "option" else None,
    }


@router.get("", response_model=list[FillOut])
async def get_fills(
    limit: int = Query(default=2000, ge=1, le=20000),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
):
    rows = session.exec(
        select(Fill)
        .options(*FILL_LIGHT)
        .order_by(Fill.executed_at.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    return [FillOut.model_validate(r) for r in rows]


@router.post("", response_model=FillCreateResponse)
async def create_fill(body: FillCreate, session: Session = Depends(get_session)):
    fill_values = _validated_fill_values(body, session)
    raw_email_id = (body.raw_email_id or "").strip() or f"manual:{uuid.uuid4().hex}"
    existing = session.exec(select(Fill).where(Fill.raw_email_id == raw_email_id)).first()
    if existing:
        raise HTTPException(status_code=400, detail="A fill with that source ID already exists")

    fill = Fill(
        id=uuid.uuid4(),
        raw_email_id=raw_email_id,
        **fill_values,
    )
    session.add(fill)
    session.flush()

    trades_rebuilt, anomalies = _rebuild_trades(session, anomalies_label="/fills manual")

    session.commit()
    session.refresh(fill)
    backup_manual_fills(session)

    try:
        from app.engine.enricher import enrich_fills
        enrich_fills([fill], session)
    except Exception as exc:
        log.warning("Enrichment failed (non-fatal): %s", exc)

    return {
        "fill": fill,
        "trades_rebuilt": trades_rebuilt,
        "anomalies": anomalies,
    }


def _start_job_thread(job_id: uuid.UUID) -> None:
    submit_job(job_id)


@router.get("/enrich/status")
async def enrich_status(session: Session = Depends(get_session)):
    """Return the current enrichment job progress."""
    return job_status(latest_job(session, JOB_POLYGON_ENRICH))


@router.post("/enrich")
async def enrich_missing(range: str = "week", force: bool = False, session: Session = Depends(get_session)):
    """Start background enrichment for fills missing underlying price data. range: day|week|month|all"""
    if running_job(session, JOB_POLYGON_ENRICH):
        raise HTTPException(status_code=409, detail="Enrichment already running")

    job = create_polygon_enrichment_job(session, range_value=range, force=force)
    if not job.total:
        return {"started": False, "total_missing": 0}

    _start_job_thread(job.id)
    return {"started": True, "total_missing": job.total, "job_id": str(job.id)}


@router.post("/import")
def import_fills(session: Session = Depends(get_session)):
    """Poll Gmail for new fill emails and save any new fills to the DB."""
    return _import_fills_from_gmail(session)


class DestructiveConfirmation(BaseModel):
    """
    Names the database the caller believes they are destroying.

    Optional so the local SQLite dev loop is unchanged; required, and checked,
    the moment the target is a hosted database. See app/environment.py.
    """

    confirm: str | None = None


@router.post("/resync-all")
def resync_all(
    body: DestructiveConfirmation | None = None,
    session: Session = Depends(get_session),
):
    """Correct every email fill against Gmail, then rebuild (`resync_from_gmail`)."""
    environment = require_destructive_confirmation(
        body.confirm if body else None, "POST /fills/resync-all"
    )
    t0 = time.monotonic()
    log.warning("BEGIN /fills/resync-all on %s (%s)", environment.identity, environment.name)
    result = resync_from_gmail(session, anomalies_label="/fills/resync-all")
    session.commit()
    if result["saved"] or result["corrected"]:
        _start_enrichment(session)
    log.warning("END /fills/resync-all rebuilt=%d elapsed=%.1fs", result["trades_rebuilt"], time.monotonic() - t0)
    return {"status": "ok", **result}


@router.get("/robinhood/reconciliation")
def robinhood_reconciliation(days: int = Query(7, ge=1, le=30), session: Session = Depends(get_session)):
    """Owner only (docs/robinhood-order-fills.md): how Robinhood's order history pairs with the journal's fills."""
    from app.engine.robinhood_fills import view
    return view(session, days)


@router.get("/{fill_id}", response_model=FillOut)
async def get_fill(fill_id: uuid.UUID, session: Session = Depends(get_session)):
    fill = session.get(Fill, fill_id, options=list(FILL_LIGHT))
    if not fill:
        raise HTTPException(status_code=404, detail="Fill not found")
    return FillOut.model_validate(fill)


@router.put("/{fill_id}", response_model=FillCreateResponse)
async def update_fill(fill_id: uuid.UUID, body: FillCreate, session: Session = Depends(get_session)):
    fill = session.get(Fill, fill_id)
    if not fill:
        raise HTTPException(status_code=404, detail="Fill not found")

    fill_values = _validated_fill_values(body, session)
    for key, value in fill_values.items():
        setattr(fill, key, value)

    session.add(fill)
    session.flush()

    trades_rebuilt, anomalies = _rebuild_trades(session, anomalies_label="/fills update")

    session.commit()
    session.refresh(fill)
    if fill.raw_email_id.startswith("manual:"):
        backup_manual_fills(session)

    try:
        from app.engine.enricher import enrich_fills
        enrich_fills([fill], session)
    except Exception as exc:
        log.warning("Enrichment failed (non-fatal): %s", exc)

    return {
        "fill": fill,
        "trades_rebuilt": trades_rebuilt,
        "anomalies": anomalies,
    }
