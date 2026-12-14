import json
import logging
import time
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, select

from app.database import engine
from app.engine.api_wait import observe_api_waits
from app.models import FILL_LIGHT, Fill, FillMarketContext, JobRun, Trade

log = logging.getLogger(__name__)

JOB_POLYGON_ENRICH = "polygon_enrich"
JOB_ALPACA_ENRICH = "alpaca_enrich"
JOB_TRADE_PATH = "trade_path"
JOB_WEBULL_LISTENER = "webull_listener"
JOB_GMAIL_LISTENER = "gmail_listener"
JOB_GMAIL_WATCH_RENEW = "gmail_watch_renew"


def create_job(session: Session, job_type: str, params: dict[str, Any] | None = None, total: int = 0, *, current: str | None = None) -> JobRun:
    now = datetime.utcnow()
    job = JobRun(
        id=uuid.uuid4(),
        job_type=job_type,
        status="queued" if total else "succeeded",
        phase="queued" if total else "complete",
        params_json=json.dumps(params or {}),
        total=total,
        current=current,
        finished_at=now if not total else None,
        updated_at=now,
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def latest_job(session: Session, job_type: str) -> JobRun | None:
    return session.exec(
        select(JobRun)
        .where(JobRun.job_type == job_type)
        .order_by(JobRun.created_at.desc())
    ).first()


def job_status(job: JobRun | None) -> dict[str, Any]:
    if job is None:
        return {
            "running": False,
            "done": 0,
            "total": 0,
            "current": "",
            "enriched": 0,
            "phase": None,
            "wait_provider": None,
            "wait_reason": None,
            "wait_until": None,
            "error": None,
            "job_id": None,
            "status": None,
            "updated_at": None,
        }
    return {
        "running": job.status in {"queued", "running"},
        "done": job.done,
        "total": job.total,
        "current": job.current or "",
        "enriched": job.enriched,
        "phase": job.phase,
        "wait_provider": job.wait_provider,
        "wait_reason": job.wait_reason,
        "wait_until": job.wait_until,
        "error": job.error,
        "job_id": str(job.id),
        "status": job.status,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "updated_at": job.updated_at,
    }


def running_job(session: Session, job_type: str) -> JobRun | None:
    return session.exec(
        select(JobRun)
        .where(JobRun.job_type == job_type)
        .where(JobRun.status.in_(["queued", "running"]))
        .order_by(JobRun.created_at.desc())
    ).first()


def _params(job: JobRun) -> dict[str, Any]:
    try:
        return json.loads(job.params_json or "{}")
    except json.JSONDecodeError:
        return {}


def _cutoff(range_value: str | None) -> datetime | None:
    if range_value == "day":
        return datetime.utcnow() - timedelta(days=1)
    if range_value == "week":
        return datetime.utcnow() - timedelta(weeks=1)
    if range_value == "month":
        return datetime.utcnow() - timedelta(days=30)
    return None


def _is_sqlite_locked(exc: OperationalError) -> bool:
    return "database is locked" in str(exc).lower()


def _set_job(job_id: uuid.UUID, *, ignore_locked: bool = False, attempts: int = 5, **values: Any) -> None:
    for attempt in range(attempts):
        try:
            with Session(engine) as session:
                job = session.get(JobRun, job_id)
                if not job:
                    return
                for key, value in values.items():
                    setattr(job, key, value)
                job.updated_at = datetime.utcnow()
                session.add(job)
                session.commit()
            return
        except OperationalError as exc:
            if not _is_sqlite_locked(exc):
                raise
            if ignore_locked:
                log.debug("Skipped locked job progress update for %s", job_id)
                return
            if attempt == attempts - 1:
                raise
            time.sleep(0.25 * (attempt + 1))


def _start_job(job_id: uuid.UUID) -> JobRun:
    with Session(engine) as session:
        job = session.get(JobRun, job_id)
        if not job:
            raise ValueError(f"Job not found: {job_id}")
        job.status = "running"
        job.error = None
        job.phase = "starting"
        job.wait_provider = None
        job.wait_reason = None
        job.wait_until = None
        job.started_at = datetime.utcnow()
        job.updated_at = datetime.utcnow()
        session.add(job)
        session.commit()
        session.refresh(job)
        return job


def _finish_job(job_id: uuid.UUID, enriched: int, total: int) -> None:
    _set_job(
        job_id,
        status="succeeded",
        done=total,
        current=None,
        enriched=enriched,
        phase="complete",
        wait_provider=None,
        wait_reason=None,
        wait_until=None,
        finished_at=datetime.utcnow(),
    )


def _fail_job(job_id: uuid.UUID, exc: Exception) -> None:
    log.exception("Job %s failed", job_id)
    _set_job(
        job_id,
        status="failed",
        phase="failed",
        wait_provider=None,
        wait_reason=None,
        wait_until=None,
        error=str(exc),
        finished_at=datetime.utcnow(),
    )


# "Missing" means a field the trade page shows is still empty, not merely that
# a row exists. Same-day enrichment (the 17:00 Sync Everything) has no final
# minute bars or same-day hourly bar, and columns added later start empty on
# old rows; the scheduled pipeline reselects these until the data arrives.
# Gaps known to be permanent (fills past the Polygon history window, an option
# price with no implied volatility) are left out so they are not retried forever.

def _polygon_fill_ids(session: Session, range_value: str, force: bool) -> list[uuid.UUID]:
    from app.engine.enricher import gap_repair_floor, price_floor

    query = select(Fill.id)
    if not force:
        # Every retry, the price included, stops at the history floor: Polygon answers 403 for older bars, so a 2020
        # fill with no price was asked again twice a day forever (Dec 14, 2026). ``force`` still asks.
        query = query.where(or_(
            and_(Fill.underlying_price_at_fill == None, Fill.executed_at >= price_floor()),  # noqa: E711
            and_(Fill.executed_at >= gap_repair_floor(),
                 or_(Fill.ema_9h_at_fill == None, Fill.rsi_14_at_fill == None)),  # noqa: E711
        ))
    cutoff = _cutoff(range_value)
    if cutoff is not None:
        query = query.where(Fill.executed_at >= cutoff)
    return list(session.exec(query).all())


FINAL_AFTER = timedelta(days=2)  # a fill's minute and daily bars are final well within this


def _alpaca_fill_ids(session: Session, range_value: str, force: bool) -> list[uuid.UUID]:
    from app.engine.metric_versions import CONTEXT_VERSION
    query = select(Fill.id)
    if not force:
        complete_context_fill_ids = set(
            session.exec(
                select(FillMarketContext.fill_id)
                .where(FillMarketContext.calculation_version == CONTEXT_VERSION)
                .where(FillMarketContext.entry_rsi_14 != None)  # noqa: E711
                .where(FillMarketContext.entry_ema_9 != None)  # noqa: E711
                .where(FillMarketContext.entry_ema_20 != None)  # noqa: E711
                .where(FillMarketContext.entry_underlying_price != None)  # noqa: E711
                .where(FillMarketContext.entry_vwap != None)  # noqa: E711
            ).all()
        )
        # A current-version row computed once the fill's bars were final (FINAL_AFTER past it) and still incomplete is
        # what the feed has: asking again returns the same gaps. 124 fills on 67 old days were re-fetched twice a day
        # until Dec 14, 2026. A CONTEXT_VERSION bump or ``force`` asks again.
        settled_gap_fill_ids = {
            fill_id for fill_id, fetched_at, executed_at in session.exec(
                select(FillMarketContext.fill_id, FillMarketContext.fetched_at, Fill.executed_at)
                .join(Fill, Fill.id == FillMarketContext.fill_id)
                .where(FillMarketContext.calculation_version == CONTEXT_VERSION)
            ).all()
            if fetched_at is not None and executed_at is not None and fetched_at >= executed_at + FINAL_AFTER
        }
        query = query.where(Fill.id.notin_(complete_context_fill_ids | settled_gap_fill_ids))
    cutoff = _cutoff(range_value)
    if cutoff is not None:
        query = query.where(Fill.executed_at >= cutoff)
    return list(session.exec(query).all())


def _trade_path_ids(session: Session, range_value: str, force: bool) -> list[uuid.UUID]:
    from app.engine.trade_path import trades_needing_path_metrics

    query = select(Trade).where(Trade.status.in_(["closed", "expired"]))
    cutoff = _cutoff(range_value)
    if cutoff is not None:
        query = query.where(Trade.opened_at >= cutoff)
    trades = list(session.exec(query).all())
    if force:
        return [trade.id for trade in trades]
    return trades_needing_path_metrics(session, trades)


def create_polygon_enrichment_job(session: Session, range_value: str = "week", force: bool = False, *, reuse_active: bool = False) -> JobRun:
    fill_ids = _polygon_fill_ids(session, range_value, force)
    if reuse_active:
        active = session.exec(
            select(JobRun).where(JobRun.job_type == JOB_POLYGON_ENRICH, JobRun.status.in_(["queued", "running"]))
            .order_by(JobRun.created_at.desc())
        ).all()
        covered = {value for job in active for value in _params(job).get("fill_ids", [])}
        fill_ids = [fill_id for fill_id in fill_ids if str(fill_id) not in covered]
        if not fill_ids and active:
            return active[0]
        # A later push can bring new fills while an earlier Polygon job runs.
        # Queue only those uncovered fills; the Polygon lane serializes them.
    return create_job(
        session,
        JOB_POLYGON_ENRICH,
        {"range": range_value, "force": force, "fill_ids": [str(fill_id) for fill_id in fill_ids]},
        total=len(fill_ids),
    )


def create_alpaca_enrichment_job(session: Session, range_value: str = "week", force: bool = False) -> JobRun:
    fill_ids = _alpaca_fill_ids(session, range_value, force)
    return create_job(
        session,
        JOB_ALPACA_ENRICH,
        {"range": range_value, "force": force, "fill_ids": [str(fill_id) for fill_id in fill_ids]},
        total=len(fill_ids),
    )


def create_trade_path_job(session: Session, range_value: str = "week", force: bool = False) -> JobRun:
    trade_ids = _trade_path_ids(session, range_value, force)
    return create_job(
        session,
        JOB_TRADE_PATH,
        {"range": range_value, "force": force, "trade_ids": [str(trade_id) for trade_id in trade_ids]},
        total=len(trade_ids),
    )


def run_job(job_id: uuid.UUID) -> int:
    from app.engine.job_runtime import execute_job
    return execute_job(job_id, db_engine=engine)


def _run_job(job_id: uuid.UUID) -> int:
    """Handler invoked only after the runtime claims the execution lock."""
    job = _start_job(job_id)
    try:
        if job.job_type == JOB_POLYGON_ENRICH:
            enriched = run_polygon_enrichment_job(job)
        elif job.job_type == JOB_ALPACA_ENRICH:
            enriched = run_alpaca_enrichment_job(job)
        elif job.job_type == JOB_TRADE_PATH:
            enriched = run_trade_path_job(job)
        elif job.job_type == JOB_WEBULL_LISTENER:
            # The listener manages its own lifecycle (status, started_at,
            # finished_at) via engine.webull_listener. Skip the generic
            # _finish_job() call so we don't overwrite its terminal state.
            from app.engine.webull_listener import run_listener
            return run_listener(job.id)
        else:
            raise ValueError(f"Unsupported job type: {job.job_type}")
        _finish_job(job.id, enriched, job.total)
        return enriched
    except Exception as exc:
        _fail_job(job.id, exc)
        raise


def create_webull_listener_job(
    session: Session,
    *,
    accounts: list[str] | None = None,
) -> JobRun:
    """
    Create a JobRun row for the Webull listener. total=0 (open-ended).

    Args:
      accounts: Webull broker account ids to subscribe to. At least one is
        required for the live streaming subscriber; tests that inject a
        polling pull_fn can omit it.
    """
    params: dict[str, Any] = {}
    if accounts:
        params["accounts"] = list(accounts)
    job = JobRun(
        id=uuid.uuid4(),
        job_type=JOB_WEBULL_LISTENER,
        status="queued",
        params_json=json.dumps(params),
        total=0,
        updated_at=datetime.utcnow(),
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def _throttled_progress(job_id: uuid.UUID, min_interval: float = 2.0):
    """Progress callback that drops job_run writes arriving faster than
    ``min_interval`` seconds. Each write is a full round trip on hosted
    Postgres; per-item updates were designed for local SQLite where a
    commit costs microseconds."""
    last = 0.0

    def on_progress(done: int, label: str) -> None:
        nonlocal last
        now = time.monotonic()
        if now - last < min_interval:
            return
        last = now
        normalized = label.lower()
        if normalized.startswith(("indicators:", "fetching history", "computing indicators")):
            phase = "preparing"
        elif normalized.startswith("loading bars"):
            phase = "fetching"
        else:
            phase = "processing"
        _set_job(
            job_id,
            ignore_locked=True,
            done=done,
            current=label,
            phase=phase,
            wait_provider=None,
            wait_reason=None,
            wait_until=None,
        )

    return on_progress


def _api_wait_observer(job_id: uuid.UUID):
    def observe(provider: str, reason: str | None, seconds: float) -> None:
        if reason is None:
            _set_job(
                job_id,
                ignore_locked=True,
                phase="processing",
                wait_provider=None,
                wait_reason=None,
                wait_until=None,
            )
            return
        _set_job(
            job_id,
            ignore_locked=True,
            phase="waiting_api",
            wait_provider=provider,
            wait_reason=reason,
            wait_until=datetime.utcnow() + timedelta(seconds=seconds),
        )

    return observe


def run_polygon_enrichment_job(job: JobRun) -> int:
    from app.engine.enricher import enrich_fills

    params = _params(job)
    fill_ids = [uuid.UUID(value) for value in params.get("fill_ids", [])]
    if not fill_ids:
        return 0

    # expire_on_commit=False: the enrichment loops keep working from objects
    # loaded up front; default expiry would re-SELECT them from the DB after
    # every batch commit (a network round trip each on hosted Postgres).
    with Session(engine, expire_on_commit=False) as session:
        fills = session.exec(select(Fill).options(*FILL_LIGHT).where(Fill.id.in_(fill_ids))).all()
        _set_job(job.id, total=len(fills))
        with observe_api_waits(_api_wait_observer(job.id)):
            return enrich_fills(
                list(fills), session, on_progress=_throttled_progress(job.id), keep_existing=not params.get("force", False)
            )


def run_alpaca_enrichment_job(job: JobRun) -> int:
    from app.engine.alpaca_enricher import enrich_fills_alpaca

    params = _params(job)
    fill_ids = [uuid.UUID(value) for value in params.get("fill_ids", [])]
    if not fill_ids:
        return 0

    with Session(engine, expire_on_commit=False) as session:
        fills = session.exec(select(Fill).options(*FILL_LIGHT).where(Fill.id.in_(fill_ids))).all()
        _set_job(job.id, total=len(fills))
        # The job's fill_ids are already filtered to missing/incomplete rows.
        # Process that explicit set even when the row has a partial context.
        with observe_api_waits(_api_wait_observer(job.id)):
            return enrich_fills_alpaca(list(fills), session, on_progress=_throttled_progress(job.id), force=True)


def run_trade_path_job(job: JobRun) -> int:
    from app.engine.trade_path import compute_path_metrics_for_trades

    params = _params(job)
    trade_ids = [uuid.UUID(value) for value in params.get("trade_ids", [])]
    force = bool(params.get("force", False))
    if not trade_ids:
        return 0

    with Session(engine, expire_on_commit=False) as session:
        trades = session.exec(select(Trade).where(Trade.id.in_(trade_ids))).all()
        _set_job(job.id, total=len(trades))
        with observe_api_waits(_api_wait_observer(job.id)):
            # trade_ids already holds only the trades needing work, including
            # existing rows with gaps; without force those rows would be skipped.
            return compute_path_metrics_for_trades(
                list(trades), session, on_progress=_throttled_progress(job.id), force=True, keep_existing=not force
            )
