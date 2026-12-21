"""The alert scorecard (docs/copilot-lab.md § The desk): for each position alert sent to the phone, what the owner
decided after it and what happened next, measured against selling at the alert.

An alert is a prompt to decide, not an exit rule (the 2026-10-24 exit study rejected each alert as a mechanical exit),
so its value can only show in the owner's decisions after it. Read-only; nothing here changes an alert or a threshold.

- Alerts: ``PositionAlert`` rows sent to the phone (or possibly sent) in the last ``WINDOW_DAYS``, newest first.
- Decision: the first ``decision`` day-journal entry for the alert's symbol logged after it, on the same New York day
  (the decision bar asks only that day) and before the same position's next alert ("holding" or "exiting", from the
  entry's first word); none means no decision was logged. The journal keeps the symbol, not the position, so two
  positions in one symbol alerting the same day would share a decision.
- Outcome, for the contracts the alert saw open (``PositionAlert.contracts``): selling them at the alert would have
  fetched the alert's bid times those contracts (its mark when no bid was quoted; ``basis`` says which). What they
  actually fetched uses FIFO after subtracting contracts already sold at detection, derived from entries and the
  observed holding. Simultaneous exits use source-key order. Rolled quantities are unmeasured. Include
  nothing for contracts that expired. ``vs_alert_usd`` is actual minus selling at the alert: positive means holding
  past the alert paid. A position with contracts still open is ``open``; a short position, an alert with no price, or
  a trade that cannot be found is ``not_measured``.
- Summary, per decision: the counts are per alert, the dollars (``vs_alert_usd``) per position, from its first measured
  alert with that decision. Several alerts on one position are measured on the same contracts, so their dollars are
  never added together (``week_cost`` reads a week the same way).

Units follow the journal: an option fill's ``price`` and the alert's ``bid``/``mark``/``avg_cost`` are dollars per
contract. Alert and journal times are naive UTC; fill and trade times are naive New York wall clock (domain rules).
"""
from datetime import UTC, datetime, timedelta
import uuid

from sqlalchemy import case, func
from sqlmodel import Session, select

from app.engine.chart_math import ET
from app.engine.exit_scoring import ExitWindow, observed_exits
from app.engine.position_alerts import anchor
from app.models import DayJournalEntry, Fill, PositionAlert, Trade, TradeFill

WINDOW_DAYS = 30
MAX_ROWS = 60
SENT = ("sent", "unknown")
KIND = {"giveback": "Give-back", "hold_hour": "Held an hour", "expiry_first": "Expires today", "expiry_final": "30 minutes left",
        "expiry_eve": "Expires next session", "wrong_way": "Wrong way at 30 min", "same_day_1pm": "Same-day option at 1 PM",
        "cut_cross": "Crossed cut line", "deep_red": "Deep red past the hour"}
NOT_SCORED = ("no_exit", "ratchet", "no_stop")  # prompts to set an exit or a stop, not to sell: selling at them is not their alternative
EPSILON = 1e-9


def _ny(moment: datetime) -> datetime:
    """A naive UTC time as the naive New York wall clock fills and trades use."""
    return moment.replace(tzinfo=UTC).astimezone(ET).replace(tzinfo=None)


def _epoch_utc(moment: datetime) -> int:
    return int(moment.replace(tzinfo=UTC).timestamp())


def _epoch_ny(moment: datetime) -> int:
    return int(moment.replace(tzinfo=ET).timestamp())


def _fills(db: Session, trade_id, role: str) -> list[Fill]:
    return list(db.exec(select(Fill).join(TradeFill, TradeFill.fill_id == Fill.id)
                        .where(TradeFill.trade_id == trade_id, TradeFill.role == role)).all())


def _trade(db: Session, alert: PositionAlert, found: dict) -> Trade | None:
    """The alert's position as a trade now. Trades are rebuilt with new ids, so the alert's own id is checked against the
    position's identity (its first entry fill) and, failing that, the account's trades in the symbol are searched."""
    key = (alert.account_id, alert.source_key)
    if key not in found:
        found[key] = position_trade(db, alert.account_id, (alert.contract or "").split(" ")[0], alert.source_key, alert.trade_id)
        if found[key] is None and alert.kind == "cut_cross":
            # An earlier buy arriving late can replace the trade id and first entry. The ping's own entry still belongs to it.
            found[key] = db.exec(select(Trade).join(TradeFill, TradeFill.trade_id == Trade.id).join(Fill, Fill.id == TradeFill.fill_id)
                                 .where(Trade.account_id == alert.account_id, TradeFill.role == "entry",
                                        Fill.raw_email_id == alert.source_key)).first()
    return found[key]


def position_trade(db: Session, account_id, symbol: str, source_key: str, trade_id) -> Trade | None:
    """The trade now holding the position whose first entry fill anchors as ``source_key`` (``trade_id`` first: it was
    that trade when the ping fired), or None when no trade of the account's options in ``symbol`` is that position."""
    trade = db.get(Trade, trade_id)
    entries = _fills(db, trade.id, "entry") if trade is not None else []
    if entries and anchor(entries) == source_key:
        return trade
    for candidate in db.exec(select(Trade).where(Trade.account_id == account_id, Trade.ticker == symbol,
                                                 Trade.instrument_type == "option")).all():
        entries = _fills(db, candidate.id, "entry")
        if entries and anchor(entries) == source_key:
            return candidate
    return None


DELIVERY_PRICE_MINUTES = 2  # a cross's detection quote still prices it when the phone got it this soon after


def priced_at_delivery(detected_at: datetime, delivered_at: datetime | None) -> bool:
    """The quote recorded at detection stands for the price when the ping arrived (the alert pass and delivery can
    straddle a minute boundary)."""
    return delivered_at is not None and abs(delivered_at - detected_at) <= timedelta(minutes=DELIVERY_PRICE_MINUTES)


TAP_PREFIX = "telegram-cut-"  # ``telegram_replies._cut``'s operation id, then the alert's id


def _choice(entry: DayJournalEntry) -> str | None:
    word = entry.text.strip().split(" ", 1)[0].strip(".,").lower()
    return word if word in ("holding", "exiting") else None


def _window(db: Session, alert, trade, sold_before=None) -> ExitWindow:
    if trade is None:
        return ExitWindow(0, [], "not_measured")
    rows = db.exec(select(TradeFill.role, Fill.side, Fill.executed_at, Fill.raw_email_id, Fill.id, Fill.contracts, Fill.price)
                   .join(Fill, Fill.id == TradeFill.fill_id).where(TradeFill.trade_id == trade.id)).all()
    if any(r.side == "sell_to_open" for r in rows):
        return ExitWindow(0, [], "short")
    fills = [{"role": r.role, "side": r.side, "executed_at": r.executed_at, "key": r.raw_email_id,
              "id": r.id, "contracts": float(r.contracts), "price": float(r.price)} for r in rows]
    delivered = getattr(alert, "delivered_at", None)
    return observed_exits(fills, _ny(alert.detected_at), alert.contracts, sold_before=sold_before,
                          delivered=_ny(delivered) if delivered else None)


def _outcome(db: Session, alert: PositionAlert, trade: Trade | None, sold_before: float | None = None, *,
             window: ExitWindow | None = None) -> dict:
    """Compare the same FIFO contracts on both sides. The observed holding excludes prior sales, including in the
    alert minute. Paper observations also reconcile their stored sold count. Derived roll closes consume their FIFO
    quantity but contribute to neither dollar amount. Only the measurable remainder is compared."""
    price, basis = (alert.bid, "bid") if alert.bid is not None else (alert.mark, "mark")
    if trade is None or price is None or not alert.contracts:
        return {"state": "not_measured", "why": "trade not found" if trade is None else "no price at the alert"}
    window = window or _window(db, alert, trade, sold_before)
    if window.state:
        why = {"already_closed": "position closed before delivery", "same_minute": "sale in the delivery minute",
               "short": "a short position", "not_measured": "fills disagree with the observed holding"}
        return {"state": "not_measured", "why": why[window.state]}
    rolled = window.rolled
    excluded = {"unmeasured_contracts": rolled} if rolled else {}
    if getattr(alert, "cross_source", None) and not priced_at_delivery(alert.detected_at, alert.delivered_at):
        return {"state": "not_measured", "why": "no price at delivery", **excluded}
    if window.held - rolled <= EPSILON:
        return {"state": "not_measured", "why": "rolled: the derived close is not a sale price", **excluded}
    at_alert = round(float(price) * (window.held - rolled), 2)
    left = window.left
    actual = round(window.proceeds, 2)
    ended = window.exits[-1][0]["executed_at"] if window.exits else None
    how = "sold"
    if left > EPSILON:
        if trade.status == "closed":
            return {"state": "not_measured", "why": "the closing sells do not match the alert", **excluded}
        if trade.status != "expired":
            return {"state": "open", "sell_at_alert_usd": at_alert, "basis": basis, "sold_so_far_usd": actual,
                    "contracts_left": round(left, 6), **excluded}
        how, ended = "sold_then_expired" if window.held - rolled - left > EPSILON else "expired", trade.closed_at
    return {"state": "closed", "how": how, "sell_at_alert_usd": at_alert, "basis": basis, "actual_usd": actual,
            "vs_alert_usd": round(actual - at_alert, 2), "ended_at": _epoch_ny(ended) if ended else None, **excluded}


def _ping_time():
    return case((PositionAlert.kind == "cut_cross",
                 func.coalesce(PositionAlert.delivered_at, PositionAlert.claimed_at, PositionAlert.detected_at)),
                else_=PositionAlert.detected_at)


def _told(alert: PositionAlert) -> datetime:
    if alert.kind == "cut_cross":
        return alert.delivered_at or alert.claimed_at or alert.detected_at
    return alert.detected_at


def _rows(db: Session, now: float, days: int) -> list[dict]:
    """Every scored alert of the window, oldest first (``scorecard``'s rows before they are cut)."""
    since = datetime.fromtimestamp(now, UTC).replace(tzinfo=None) - timedelta(days=days)
    when = _ping_time()
    alerts = list(db.exec(select(PositionAlert).where(when >= since, PositionAlert.delivery.in_(SENT), PositionAlert.kind.not_in(NOT_SCORED))
                          .order_by(when, PositionAlert.id)).all())
    later: dict[int, datetime] = {}
    for i, alert in enumerate(alerts):
        nxt = next((_told(other) for other in alerts[i + 1:]
                    if other.account_id == alert.account_id and other.source_key == alert.source_key), None)
        if nxt is not None:
            later[i] = nxt
    symbols = {(a.contract or "").split(" ")[0] for a in alerts}
    decisions = list(db.exec(select(DayJournalEntry).where(DayJournalEntry.kind == "decision", DayJournalEntry.symbol.in_(symbols),
                                                           DayJournalEntry.created_at >= since)
                             .order_by(DayJournalEntry.created_at)).all()) if symbols else []
    found: dict = {}
    rows = []
    for i, alert in enumerate(alerts):
        symbol = (alert.contract or "").split(" ")[0]
        until = later.get(i)
        told = _told(alert)
        day = _ny(told).date()
        decided = next((d for d in decisions if d.symbol == symbol and d.created_at >= told
                        and (not alert.cross_source or alert.delivered_at is not None)
                        and _ny(d.created_at).date() == day and (until is None or d.created_at < until) and _choice(d)), None)
        rows.append({
            "position": f"{alert.account_id}:{alert.source_key}",
            "at": _epoch_utc(told), "kind": alert.kind, "kind_label": KIND.get(alert.kind, "Position alert"),
            "contract": alert.contract, "symbol": symbol,
            "pnl_pct_at_alert": round(alert.gain_pct * 100, 1) if alert.gain_pct is not None else None,
            "decision": _choice(decided) if decided else None,
            "decided_at": _epoch_utc(decided.created_at) if decided else None,
            "outcome": _outcome(db, alert, _trade(db, alert, found)),
        })
    return rows


def scorecard(db: Session, now: float, days: int = WINDOW_DAYS) -> dict:
    rows = _rows(db, now, days)
    summary = {}
    for choice in ("holding", "exiting", None):
        mine = [r for r in rows if r["decision"] == choice]
        closed = [r["outcome"]["vs_alert_usd"] for r in mine if r["outcome"]["state"] == "closed"]
        # The counts are per alert; the dollars count each position once, from its first measured alert here. A position
        # often gets several alerts (give-back, one-hour, expires-today, 30 minutes left) and each is measured on the
        # same contracts, so adding them all up said the same loss two to four times.
        once: dict = {}
        for r in mine:  # oldest first
            if r["outcome"]["state"] == "closed":
                once.setdefault(r["position"], r["outcome"]["vs_alert_usd"])
        summary["none" if choice is None else choice] = {
            "alerts": len(mine), "closed": len(closed), "better": sum(1 for v in closed if v > 0),
            "worse": sum(1 for v in closed if v < 0), "even": sum(1 for v in closed if v == 0),
            "open": sum(1 for r in mine if r["outcome"]["state"] == "open"),
            "not_measured": sum(1 for r in mine if r["outcome"]["state"] == "not_measured"),
            "vs_alert_usd": round(sum(once.values()), 2),
        }
    for r in rows:
        del r["position"]
    rows.reverse()
    return {"window_days": days, "alerts": len(rows), "summary": summary, "rows": rows[:MAX_ROWS], "truncated": len(rows) > MAX_ROWS}


def habit(db: Session, now: float, kind: str, days: int = WINDOW_DAYS) -> dict:
    """What not acting on ``kind`` alerts did over the window, for the ping card's line: the alerts of that kind with no
    Exiting logged after them (held, or no decision), and for the closed ones what they fetched against selling at the
    alert (``vs_alert_usd``: negative means selling at the ping would have made that much more)."""
    held = [r for r in _rows(db, now, days) if r["kind"] == kind and r["decision"] != "exiting"]
    closed = [r["outcome"]["vs_alert_usd"] for r in held if r["outcome"]["state"] == "closed"]
    return {"kind": kind, "kind_label": KIND.get(kind, "Position alert"), "window_days": days, "held": len(held),
            "closed": len(closed), "better": sum(1 for v in closed if v > 0), "worse": sum(1 for v in closed if v < 0),
            "vs_alert_usd": round(sum(closed), 2)}


def week_cost(db: Session, start_utc: datetime, end_utc: datetime) -> dict:
    """What holding past the pings did, for the Sunday digest: the positions that got a sent position alert in the window
    (naive UTC), each measured once from its first alert there (several alerts on one position would count the same
    contracts again), as ``_outcome`` measures it. ``vs_alert_usd`` sums the closed ones: negative means selling at the
    first ping would have fetched that much more than what he did. Open and unmeasured positions are counted apart.
    Rolled contracts are reported separately, and a week without a measured close has no dollar result."""
    alerts = db.exec(select(PositionAlert).where(PositionAlert.detected_at >= start_utc, PositionAlert.detected_at < end_utc,
                                                 PositionAlert.delivery.in_(SENT), PositionAlert.kind.not_in(NOT_SCORED))
                     .order_by(PositionAlert.detected_at)).all()
    first: dict = {}
    for alert in alerts:
        first.setdefault((alert.account_id, alert.source_key), alert)
    found: dict = {}
    closed = []
    still_open = unmeasured_contracts = not_measured = 0
    for alert in first.values():
        outcome = _outcome(db, alert, _trade(db, alert, found))
        unmeasured_contracts += outcome.get("unmeasured_contracts", 0)
        if outcome["state"] == "closed":
            closed.append(outcome["vs_alert_usd"])
        elif outcome["state"] == "open":
            still_open += 1
        else:
            not_measured += 1
    return {"positions": len(first), "closed": len(closed), "open": still_open,
            **({"unmeasured_contracts": unmeasured_contracts} if unmeasured_contracts else {}),
            **({"not_measured": not_measured} if not_measured else {}),
            "better": sum(1 for v in closed if v > 0), "worse": sum(1 for v in closed if v < 0),
            "vs_alert_usd": round(sum(closed), 2) if closed else None}


def cost_line(cost: dict) -> str | None:
    """The digest's one line for ``week_cost``; None when no pinged position has closed."""
    if not cost["closed"]:
        return None
    n = cost["closed"]
    total = cost["vs_alert_usd"]
    head = f"Pings: {n} pinged position{'' if n == 1 else 's'} closed. "
    if total < 0:
        head += f"Selling at the first ping would have made ${-total:,.0f} more"
    elif total > 0:
        head += f"Holding past the pings made ${total:,.0f} more than selling at the first one"
    else:
        head += "Selling at the first ping would have come out the same"
    head += f" (selling then was better on {cost['worse']}, worse on {cost['better']})."
    if cost["open"]:
        head += f" {cost['open']} still open."
    return head


ACT_MINUTES = 15  # a sell of the pinged contract this soon after the ping counts as acting on it


def _tap_id(operation_id: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(operation_id[len(TAP_PREFIX):])
    except ValueError:
        return None


def _answers(decision: DayJournalEntry, alert: PositionAlert, symbol: str, tapped: dict) -> bool:
    """A decision answers this alert: a phone tap on an alert of the same position (``telegram_replies._cut`` names the
    alert; ``tapped`` maps its operation id to that alert's account and source key), or an untied decision on the same
    ticker. A tap on another position never counts here, even on the same ticker in another account."""
    if decision.operation_id.startswith(TAP_PREFIX):
        return tapped.get(decision.operation_id) == (alert.account_id, alert.source_key)
    return decision.symbol == symbol


def week_by_kind(db: Session, start_utc: datetime, end_utc: datetime) -> list[dict]:
    """The weekly ping scorecard: per ping type, the positions it pinged in the window (naive UTC), how many he acted on
    and what ignoring the rest did. Each position is counted once per type, from that type's first ping in the window.
    Both action and cost use the FIFO contracts still held at the ping. A sale of unknown order in its delivery
    minute is unscored. Derived rolls contribute no dollars on either side, and their quantity is reported.

    Acted: a closing fill of the position within ``ACT_MINUTES`` of the ping reaching the phone (``delivered_at``, else
    when it was detected; fills carry minutes only), or an Exiting decision logged after it that New York day: a phone
    tap answers only the alert it was tapped on (``_answers``). Ignored: neither. For the ignored ones that have closed,
    ``ignored_vs_alert_usd`` is what they fetched against selling at the ping (``_outcome``): negative means ignoring
    the ping cost that much. ``rows`` names each pinged position (the daily review lists them): ``position`` (account and source key), ``contract``, ``at`` (the
    ping, epoch), ``state`` (``acted``; ``ignored`` once closed; else ``open``, ``same_minute``, ``already_closed`` or ``unreconciled``: the fills disagree with the holding the ping saw) and ``usd``, what
    ignoring it cost against selling at the ping (positive: it cost that much; None unless ignored and closed). The no-exit-order ping asks for an exit order, not a sale, so it is left out (``NOT_SCORED``).
    Types with no ping in the window are left out; the rest come in ``KIND`` order."""
    when = _ping_time()
    alerts = db.exec(select(PositionAlert).where(when >= start_utc, when < end_utc,
                                                 PositionAlert.delivery.in_(SENT), PositionAlert.kind.not_in(NOT_SCORED))
                     .order_by(when, PositionAlert.id)).all()
    first: dict = {}
    for alert in alerts:
        first.setdefault((alert.kind, alert.account_id, alert.source_key), alert)
    symbols = {(a.contract or "").split(" ")[0] for a in first.values()}
    exiting = [d for d in db.exec(select(DayJournalEntry).where(DayJournalEntry.kind == "decision", DayJournalEntry.symbol.in_(symbols),
                                                                 DayJournalEntry.created_at >= start_utc)).all()
               if _choice(d) == "exiting"] if symbols else []
    tapped: dict = {}
    if ids := [_tap_id(d.operation_id) for d in exiting if d.operation_id.startswith(TAP_PREFIX)]:
        rows = db.exec(select(PositionAlert.id, PositionAlert.account_id, PositionAlert.source_key)
                       .where(PositionAlert.id.in_([i for i in ids if i is not None]))).all()
        tapped = {f"{TAP_PREFIX}{r.id}": (r.account_id, r.source_key) for r in rows}
    found: dict = {}
    tally: dict[str, dict] = {}
    for (kind, _, _), alert in first.items():
        row = tally.setdefault(kind, {"kind": kind, "kind_label": KIND.get(kind, "Position alert"), "pings": 0, "acted": 0, "ignored": 0,
                                      "ignored_closed": 0, "ignored_open": 0, "ignored_better": 0, "ignored_worse": 0,
                                      "ignored_vs_alert_usd": 0.0, "rows": []})
        row["pings"] += 1
        trade = _trade(db, alert, found)
        symbol = (alert.contract or "").split(" ")[0]
        told = alert.delivered_at or _told(alert)
        day = _ny(told if kind == "cut_cross" else alert.detected_at).date()
        event = {"position": f"{alert.account_id}:{alert.source_key}", "contract": alert.contract,
                 "at": _epoch_utc(alert.crossed_at or alert.detected_at)}
        if kind == "cut_cross":
            event["delivered_at"] = _epoch_utc(alert.delivered_at) if alert.delivered_at else None
            if alert.cross_source and (alert.delivered_at is None or
                                       trade and trade.closed_at and trade.closed_at < _ny(told).replace(second=0, microsecond=0)):
                row["unscored"] = row.get("unscored", 0) + 1
                row["rows"].append({**event, "state": "unconfirmed" if alert.delivered_at is None else "already_closed", "usd": None})
                continue
        decided = any(_answers(d, alert, symbol, tapped) and d.created_at >= (told if kind == "cut_cross" else min(told, alert.detected_at))
                      and _ny(d.created_at).date() == day for d in exiting)
        window = _window(db, alert, trade)
        if window.state in ("same_minute", "already_closed"):
            row["unscored"] = row.get("unscored", 0) + 1
            row[window.state] = row.get(window.state, 0) + 1
            row["rows"].append({**event, "state": window.state, "usd": None})
            continue
        if window.state == "not_measured" and trade is not None and not decided:
            # The fills on file disagree with the holding the ping saw: unscored, and named apart from an ignored ping
            # whose cost could not be priced.
            row["unscored"] = row.get("unscored", 0) + 1
            row["rows"].append({**event, "state": "unreconciled", "usd": None})
            continue
        sold = window.acted(_ny(told), ACT_MINUTES)
        if rolled := window.rolled:
            row["unmeasured_contracts"] = row.get("unmeasured_contracts", 0) + rolled
            event["unmeasured_contracts"] = rolled
        if decided or sold:
            row["acted"] += 1
            row["rows"].append({**event, "state": "acted", "usd": None})
            continue
        if alert.cross_source and end_utc <= told + timedelta(minutes=ACT_MINUTES):
            row["unscored"] = row.get("unscored", 0) + 1
            row["rows"].append({**event, "state": "awaiting", "usd": None})
            continue
        row["ignored"] += 1
        outcome = _outcome(db, alert, trade, window=window)
        row["rows"].append({**event, "state": "ignored" if outcome["state"] == "closed" else outcome["state"],
                            "usd": round(-outcome["vs_alert_usd"], 2) if outcome["state"] == "closed" else None})
        if outcome["state"] == "closed":
            row["ignored_closed"] += 1
            row["ignored_vs_alert_usd"] += outcome["vs_alert_usd"]
            row["ignored_better"] += outcome["vs_alert_usd"] > 0
            row["ignored_worse"] += outcome["vs_alert_usd"] < 0
        elif outcome["state"] == "open":
            row["ignored_open"] += 1
    order = list(KIND)
    out = sorted(tally.values(), key=lambda r: order.index(r["kind"]) if r["kind"] in order else len(order))
    for row in out:
        row["ignored_vs_alert_usd"] = round(row["ignored_vs_alert_usd"], 2)
    return out


def kind_lines(rows: list[dict]) -> list[str]:
    """The Sunday digest's lines for ``week_by_kind``, one per ping type:
    "Give-back: acted on 1 of 3. Ignoring 2 cost $180 (1 still open)." """
    lines = []
    for r in rows:
        line = f"{r['kind_label']}: acted on {r['acted']} of {r['pings']}."
        if r["ignored_closed"]:
            n, total = r["ignored_closed"], r["ignored_vs_alert_usd"]
            what = f"cost ${-total:,.0f}" if total < 0 else f"paid ${total:,.0f}" if total > 0 else "came out even"
            line += f" Ignoring {n} {what}"
            line += f" ({r['ignored_open']} still open)." if r["ignored_open"] else "."
        elif r["ignored_open"]:
            line += f" {r['ignored_open']} ignored, still open."
        lines.append(line)
    return lines
