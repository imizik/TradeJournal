import json
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, not_, update
from sqlmodel import Session, delete, select

from app.database import engine, get_session
from app.engine.jobs import (
    JOB_ALPACA_ENRICH,
    JOB_GMAIL_LISTENER,
    JOB_GMAIL_WATCH_RENEW,
    JOB_POLYGON_ENRICH,
    JOB_TRADE_PATH,
    JOB_WEBULL_LISTENER,
    create_alpaca_enrichment_job,
    create_job,
    create_polygon_enrichment_job,
    create_trade_path_job,
    job_status,
    latest_job,
    run_job,
    running_job,
)
from app.engine.job_runtime import execute_job, in_sync_worker, submit_job
from app.engine.enricher import polygon_calls_per_minute
from app.engine.options_recorder import record as record_option_snapshots
from app.engine.rvol_history import store as store_rvol_history
from app.engine.reconstructor import expiry_cutoff
from app.models import Fill, JobRun, Trade
from app.environment import require_destructive_confirmation
from app.routers.fills import (
    DestructiveConfirmation,
    _clear_derived_trade_data,
    _import_fills_from_gmail,
    has_unmatched_fills,
    _persist_rebuild,
    _rebuild_trades,
)

router = APIRouter()

JOB_GMAIL_SYNC = "gmail_sync"
JOB_FILL_CHECK = "fill_import_check"
JOB_TRADE_REBUILD = "trade_rebuild"
JOB_FULL_PIPELINE = "full_pipeline"
JOB_GMAIL_PUSH = "gmail_push"
JOB_RESYNC_ALL = "resync_all"
JOB_OPTIONS_SNAPSHOT = "options_snapshot"
JOB_RVOL_HISTORY = "rvol_history"
JOB_MARKET_CONTEXT = "market_context"
JOB_OUTCOMES = "compute_outcomes"

JOB_CONFIG: list[dict[str, Any]] = [
    {"job_type": JOB_GMAIL_SYNC, "label": "Gmail email sync", "description": "Poll Robinhood execution emails and save new fills.", "advanced": False, "progress_unit": "step"},
    {"job_type": JOB_FILL_CHECK, "label": "Import/manual fills check", "description": "Verify imported and manual fills are present before rebuilding.", "advanced": False, "progress_unit": "step"},
    {"job_type": JOB_TRADE_REBUILD, "label": "Rebuild trades / FIFO matching", "description": "Recreate derived trades and trade-fill links from fill rows.", "advanced": False, "progress_unit": "step"},
    {"job_type": JOB_POLYGON_ENRICH, "label": "Enrich missing market data", "description": "Fill missing Polygon-derived prices, IV, Greeks, and indicators.", "advanced": False, "progress_unit": "fill", "api_provider": "Polygon"},
    {"job_type": JOB_ALPACA_ENRICH, "label": "Alpaca context enrichment", "description": "Fetch fill-level market context and cached bars.", "advanced": False, "progress_unit": "fill", "api_provider": "Alpaca", "rate_limit_per_minute": 60.0},
    {"job_type": JOB_TRADE_PATH, "label": "Path metrics calculation", "description": "Compute closed-trade MFE, MAE, and exit efficiency.", "advanced": False, "progress_unit": "trade", "api_provider": "Alpaca", "rate_limit_per_minute": 60.0},
    {"job_type": JOB_GMAIL_PUSH, "label": "Gmail push ingest", "description": "React to Gmail Pub/Sub notifications and run import/rebuild/enrichment.", "advanced": False, "progress_unit": "step"},
    {"job_type": JOB_OPTIONS_SNAPSHOT, "label": "Options positioning snapshot", "description": "Keep today's option open interest and volume for SPY, QQQ, SPX, open positions and watchlist names (16:15-20:00 New York).", "advanced": False, "progress_unit": "underlying", "api_provider": "Tradier", "rate_limit_per_minute": 30.0},
    {"job_type": JOB_MARKET_CONTEXT, "label": "Earnings and VIX for Jo", "description": "Read the next earnings date for each held, recently traded or watched name and a live VIX quote, for the pre-trade check.", "advanced": True, "progress_unit": "symbol", "api_provider": "Tradier", "rate_limit_per_minute": 10.0},
    {"job_type": JOB_OUTCOMES, "label": "Outcomes", "description": "Record what price and you did 1 hour, 1 day and 5 trading days after each ping, plan, Radar event, Jo research record and Shadow decision, from stored bars and fills (no price provider or model call).", "advanced": False, "progress_unit": "subject"},
    {"job_type": JOB_RVOL_HISTORY, "label": "Relative volume history", "description": "Store the 40 sessions before today for each chart watchlist name, so the charts' relative volume is ready at the open and older sessions have their own.", "advanced": False, "progress_unit": "symbol", "api_provider": "Alpaca", "rate_limit_per_minute": 30.0},
]

_EXTRA_JOB_CONFIG: dict[str, dict[str, Any]] = {
    JOB_FULL_PIPELINE: {
        "job_type": JOB_FULL_PIPELINE,
        "label": "Full sync pipeline",
        "description": "Import, rebuild, enrich, calculate path metrics and record outcomes.",
        "advanced": False,
        "progress_unit": "step",
    },
    JOB_RESYNC_ALL: {
        "job_type": JOB_RESYNC_ALL,
        "label": "Resync all",
        "description": "Re-import fills and rebuild derived trades.",
        "advanced": True,
        "progress_unit": "step",
    },
    JOB_GMAIL_WATCH_RENEW: {
        "job_type": JOB_GMAIL_WATCH_RENEW,
        "label": "Gmail watch renewal",
        "description": "Register or renew Gmail notifications (queued by the Gmail listener).",
        "advanced": True,
        "progress_unit": "step",
    },
    JOB_GMAIL_LISTENER: {
        "job_type": JOB_GMAIL_LISTENER,
        "label": "Gmail notification listener",
        "description": "Receive Gmail notifications from Pub/Sub and queue imports.",
        "advanced": True,
        "progress_unit": "item",
    },
}

_JOB_CONFIG_BY_TYPE = {config["job_type"]: config for config in JOB_CONFIG}
_JOB_CONFIG_BY_TYPE.update(_EXTRA_JOB_CONFIG)

def _now() -> datetime:
    return datetime.utcnow()


def _count(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _utc_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    aware = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    return aware.isoformat().replace("+00:00", "Z")


def _set_job(job_id: uuid.UUID, **values: Any) -> None:
    with Session(engine) as session:
        job = session.get(JobRun, job_id)
        if not job:
            return
        for key, value in values.items():
            setattr(job, key, value)
        job.updated_at = _now()
        session.add(job)
        session.commit()


# Job types that the Sync Center treats as "blocking syncs". Excludes
# long-running listeners (e.g. webull_listener) which are persistent
# background workers, not finite sync jobs — they should NOT block the
# user from running sync/enrichment work, and they should NOT be shown
# in the "Sync running: ..." banner.
_LISTENER_JOB_TYPES = {JOB_WEBULL_LISTENER, JOB_GMAIL_LISTENER}


def _active_job(session: Session) -> JobRun | None:
    return session.exec(
        select(JobRun)
        .where(JobRun.status.in_(["queued", "running"]))
        .where(JobRun.job_type.notin_(_LISTENER_JOB_TYPES))
        .order_by(JobRun.updated_at.desc())
    ).first()


def _run_simple_job(job_id: uuid.UUID, fn: Callable[[Session, uuid.UUID], tuple[int, str]]) -> None:
    _set_job(job_id, status="running", phase="processing", started_at=_now(), error=None)
    try:
        with Session(engine) as session:
            processed, message = fn(session, job_id)
        _set_job(
            job_id,
            status="succeeded",
            done=1,
            total=1,
            enriched=processed,
            current=message,
            phase="complete",
            finished_at=_now(),
        )
    except Exception as exc:
        _set_job(job_id, status="failed", phase="failed", error=str(exc), current=str(exc), finished_at=_now())


def _job_to_row(session: Session, config: dict[str, Any]) -> dict[str, Any]:
    job = latest_job(session, config["job_type"])
    status = job_status(job)
    # Polygon's pace is discovered at runtime (enricher._AdaptiveRateLimiter),
    # so it is read here per request, not stored in JOB_CONFIG at import. None
    # means unpaced, and the UI hides the pacing line.
    rate_limit = (
        {"rate_limit_per_minute": polygon_calls_per_minute()}
        if config.get("api_provider") == "Polygon"
        else {}
    )
    return {
        **config,
        **rate_limit,
        "status": status["status"] or "idle",
        "running": status["running"],
        "done": status["done"],
        "total": status["total"],
        "items_processed": status["enriched"],
        "errors_count": 1 if status["error"] else 0,
        "message": status["current"] or status["error"] or None,
        "error_summary": status["error"],
        "phase": status.get("phase"),
        "wait_provider": status.get("wait_provider"),
        "wait_reason": status.get("wait_reason"),
        "wait_until": _utc_iso(status.get("wait_until")),
        "job_id": status["job_id"],
        "created_at": _utc_iso(job.created_at) if job else None,
        "started_at": _utc_iso(status.get("started_at")),
        "finished_at": _utc_iso(status.get("finished_at")),
        "updated_at": _utc_iso(status.get("updated_at")),
        "last_run_at": _utc_iso(status.get("finished_at") or status.get("started_at") or (job.created_at if job else None)),
    }


def _create_run(session: Session, job_type: str, message: str, *, params: dict | None = None, total: int = 1) -> JobRun:
    # Persist a complete request in one commit: a worker can claim it immediately.
    return create_job(
        session, job_type, {"source": "sync_center", "message": message, **(params or {})},
        total=total, current=message,
    )


def _run_gmail_sync(session: Session, _job_id: uuid.UUID) -> tuple[int, str]:
    result = _import_fills_from_gmail(session, start_enrichment=False)
    processed = int(result["saved"]) + int(result["skipped"])
    return processed, f"Imported {_count(result['saved'], 'new fill')}, skipped {result['skipped']}."


def _run_fill_check(session: Session, _job_id: uuid.UUID) -> tuple[int, str]:
    total = session.exec(select(func.count(Fill.id))).one()
    manual = session.exec(select(func.count(Fill.id)).where(Fill.raw_email_id.like("manual:%"))).one()
    imported = max(0, total - manual)
    return total, f"{_count(total, 'fill')}: {imported} imported, {manual} manual."


def _run_trade_rebuild(session: Session, _job_id: uuid.UUID) -> tuple[int, str]:
    rebuilt, anomalies = _rebuild_trades(session, anomalies_label="/sync/rebuild")
    session.commit()
    suffix = f" {len(anomalies)} anomaly/anomalies logged." if anomalies else ""
    return rebuilt, f"Rebuilt {_count(rebuilt, 'trade')}.{suffix}"


def _run_options_snapshot(session: Session, job_id: uuid.UUID) -> tuple[int, str]:
    # The recorder commits each expiration as it goes, so a restart resumes.
    return record_option_snapshots(session, progress=lambda done, total, text: _set_job(job_id, done=done, total=total, current=text))


def _run_market_context(session: Session, job_id: uuid.UUID) -> tuple[int, str]:
    from app.engine.market_context import refresh
    return refresh(session)


def _run_outcomes(session: Session, _job_id: uuid.UUID) -> tuple[int, str]:
    from app.engine import outcomes
    return outcomes.run(session)


def _run_rvol_history(session: Session, job_id: uuid.UUID) -> tuple[int, str]:
    # Each session is published to disk as it arrives, so a restart resumes.
    return store_rvol_history(session, progress=lambda done, total, text: _set_job(job_id, done=done, total=total, current=text))


def _run_existing_enrichment(job_type: str, range_value: str, force: bool) -> JobRun:
    with Session(engine) as session:
        existing = running_job(session, job_type)
        if existing and not (in_sync_worker() and job_type == JOB_POLYGON_ENRICH):
            raise HTTPException(status_code=409, detail="That job is already running")
        if job_type == JOB_POLYGON_ENRICH:
            job = create_polygon_enrichment_job(session, range_value=range_value, force=force, reuse_active=in_sync_worker())
        elif job_type == JOB_ALPACA_ENRICH:
            job = create_alpaca_enrichment_job(session, range_value=range_value, force=force)
        elif job_type == JOB_TRADE_PATH:
            job = create_trade_path_job(session, range_value=range_value, force=force)
        else:
            raise HTTPException(status_code=400, detail="Unsupported enrichment job")
    if job.total:
        if in_sync_worker() and job_type != JOB_POLYGON_ENRICH:
            run_job(job.id)
        else:
            submit_job(job.id)
    return job


def _wait_for_job(job_id: uuid.UUID) -> JobRun:
    while True:
        with Session(engine) as session:
            job = session.get(JobRun, job_id)
            if not job:
                raise RuntimeError(f"Job disappeared: {job_id}")
            if job.status == "failed":
                raise RuntimeError(job.error or f"{job.job_type} failed")
            if job.status == "succeeded":
                return job
        time.sleep(1)


PIPELINE_STEPS = 7


def _expired_still_open(session: Session | None = None) -> bool:
    """An option trade still open after its expiration (``reconstructor.expiry_cutoff``): the journal shows it as
    held, with no loss, until a rebuild writes it off."""
    if session is None:
        with Session(engine) as own:
            return _expired_still_open(own)
    return session.exec(select(Trade.id).where(Trade.status == "open", Trade.instrument_type == "option",
                                               Trade.expiration < expiry_cutoff()).limit(1)).first() is not None


def _rebuild_due(session: Session | None = None) -> bool:
    """The trades no longer match the fills: an expired option still open, or a saved fill no rebuild has matched."""
    if session is None:
        with Session(engine) as own:
            return _rebuild_due(own)
    return _expired_still_open(session) or has_unmatched_fills(session)


def queue_expiry_rebuild(session: Session) -> JobRun | None:
    """Queue one trade rebuild when an open option is past its expiration, so it is written off soon after its last
    session settles instead of at the next fill or scheduled sync, or when a saved fill is in no trade because the
    rebuild after its import never ran (a restart between the two, or an import on its own). Nothing is queued while another sync or enrichment
    job is queued or running (that includes a rebuild this already asked for); the caller asks again later."""
    if _active_job(session) or not _rebuild_due(session):
        return None
    job = _create_run(session, JOB_TRADE_REBUILD, "Queued to write off expired options or match new fills")
    submit_job(job.id)
    return job


def _run_pipeline(pipeline_id: uuid.UUID) -> None:
    try:
        _set_job(pipeline_id, status="running", phase="starting", started_at=_now(), current="Starting full sync pipeline")

        import_result: dict[str, int] = {}

        def _gmail_step(session: Session, _job_id: uuid.UUID) -> tuple[int, str]:
            result = _import_fills_from_gmail(session, start_enrichment=False)
            import_result["saved"] = int(result["saved"])
            import_result["skipped"] = int(result["skipped"])
            done = import_result["saved"] + import_result["skipped"]
            return done, f"Imported {_count(result['saved'], 'new fill')}, skipped {result['skipped']}."

        processed = 0

        def _run_step(index: int, job_type: str, fn: Callable[[Session, uuid.UUID], tuple[int, str]]) -> None:
            nonlocal processed
            step_config = _JOB_CONFIG_BY_TYPE.get(job_type, {})
            _set_job(
                pipeline_id,
                done=index - 1,
                total=PIPELINE_STEPS,
                phase="pipeline_step",
                current=f"Running {step_config.get('label', job_type)}",
            )
            with Session(engine) as session:
                child = _create_run(session, job_type, f"Pipeline step {index}")
            execute_job(child.id, runner=lambda: _run_simple_job(child.id, fn))
            with Session(engine) as session:
                row = session.get(JobRun, child.id)
                if row and row.status == "failed":
                    raise RuntimeError(row.error or f"{job_type} failed")
                processed += row.enriched if row else 0

        _run_step(1, JOB_GMAIL_SYNC, _gmail_step)
        _run_step(2, JOB_FILL_CHECK, _run_fill_check)
        if import_result.get("saved", 0) > 0 or _rebuild_due():
            _run_step(3, JOB_TRADE_REBUILD, _run_trade_rebuild)
        # No new or unmatched fills and no option past its expiration → derived trades already
        # match the fill history, so the full clear+rebuild is skipped. An expired
        # option is only written off by a rebuild, and a quiet day (a weekend most
        # of all) brings no new fill to start one. Fill edits rebuild inline in their
        # own endpoint, and the Sync Center still offers rebuild as a manual job.
        # Enrichment steps below always run: they self-select missing work
        # (e.g. yesterday's fills whose bars only became available today) and
        # no-op instantly when there is nothing to do.

        _set_job(pipeline_id, done=3, total=PIPELINE_STEPS, phase="pipeline_step", current="Running market enrichment")
        # Polygon's free tier is rate-limited to ~5 req/min, so a full enrich can
        # take many minutes. Launch it but do NOT block the pipeline on it — it
        # runs in the Polygon execution lane and the UI polls /fills/enrich/status. Path
        # metrics use Alpaca's underlying price as the primary source (Polygon is
        # only a fallback), so we still wait for Alpaca before computing them.
        _run_existing_enrichment(JOB_POLYGON_ENRICH, "all", False)
        alpaca = _run_existing_enrichment(JOB_ALPACA_ENRICH, "all", False)
        if alpaca.total:
            _wait_for_job(alpaca.id)

        _set_job(pipeline_id, done=5, total=PIPELINE_STEPS, phase="pipeline_step", current="Calculating path metrics")
        path = _run_existing_enrichment(JOB_TRADE_PATH, "all", False)
        if path.total:
            _wait_for_job(path.id)

        # Last, once the fills and their enrichment are in: stored bars and the journal only, no provider call. Its
        # own run row records a failure; the sync above still succeeded (Gmail health reads this pipeline's success).
        try:
            _run_step(7, JOB_OUTCOMES, _run_outcomes)
        except RuntimeError:
            pass

        # Daily review is intentionally NOT part of "Sync Everything". It is only
        # generated on explicit request: from the daily page, or by running the
        # "Daily review generation" job by itself in the Sync Center.
        _set_job(
            pipeline_id,
            status="succeeded",
            done=PIPELINE_STEPS,
            total=PIPELINE_STEPS,
            enriched=processed,
            phase="complete",
            current="Full sync pipeline completed",
            finished_at=_now(),
        )
    except Exception as exc:
        _set_job(pipeline_id, status="failed", phase="failed", error=str(exc), current=str(exc), finished_at=_now())


def _run_gmail_watch_renew(_session: Session, _job_id: uuid.UUID) -> tuple[int, str]:
    from app.engine.gmail_poller import register_gmail_watch

    state = register_gmail_watch()
    expires = state.get("expiration")
    until = datetime.fromtimestamp(int(expires) / 1000, tz=timezone.utc).isoformat() if expires else "unknown"
    return 1, f"Gmail watch registered for {state.get('label_ids')} until {until}."


def _import_gmail_changes(session: Session) -> dict[str, int]:
    """Import what changed since the stored Gmail history cursor.

    A notification only says the mailbox changed. Gmail search can lag it and
    Gmail drops notifications above one per second, so the history cursor --
    not the notification -- decides what to read, and it advances only after
    the fills commit. Without a usable cursor this is the ordinary search.
    """
    from app.engine.gmail_poller import pending_history_message_ids, save_history_cursor

    message_ids, next_cursor = pending_history_message_ids()
    if message_ids is None:
        result = _import_fills_from_gmail(session, start_enrichment=False)
    elif message_ids:
        result = _import_fills_from_gmail(session, start_enrichment=False, message_ids=message_ids)
    else:
        result = {"saved": 0, "skipped": 0}
    save_history_cursor(next_cursor)
    return result


def _defer_enrichment_to_waiting_push(session: Session) -> bool:
    """Hand enrichment to an already-queued push so its import runs first."""
    waiting = session.exec(
        select(JobRun)
        .where(JobRun.job_type == JOB_GMAIL_PUSH, JobRun.status == "queued")
        .order_by(JobRun.created_at)
        .limit(1)
    ).first()
    if waiting is None:
        return False
    params = json.loads(waiting.params_json or "{}")
    params["enrich_pending"] = True
    handed_over = session.execute(
        update(JobRun).where(JobRun.id == waiting.id, JobRun.status == "queued").values(params_json=json.dumps(params))
    )
    session.commit()
    return handed_over.rowcount == 1


def _run_gmail_push_pipeline(job_id: uuid.UUID) -> None:
    try:
        _set_job(job_id, status="running", phase="pipeline_step", started_at=_now(), done=0, total=5, current="Importing Gmail fills")
        with Session(engine) as session:
            job = session.get(JobRun, job_id)
            enrich_pending = bool(json.loads(job.params_json or "{}").get("enrich_pending")) if job else False
            import_result = _import_gmail_changes(session)

        saved = int(import_result["saved"])
        skipped = int(import_result["skipped"])
        processed = saved + skipped
        rebuilt, anomalies = 0, []
        if saved <= 0 and not enrich_pending:
            _set_job(
                job_id,
                status="succeeded",
                done=5,
                total=5,
                enriched=processed,
                phase="complete",
                current=f"Gmail push processed; no new fills saved ({skipped} skipped).",
                finished_at=_now(),
            )
            return

        if saved > 0:
            _set_job(job_id, done=1, phase="pipeline_step", current=f"Rebuilding trades after {_count(saved, 'new fill')}")
            with Session(engine) as session:
                rebuilt, anomalies = _rebuild_trades(session, anomalies_label="/sync/gmail-push")
                session.commit()
            processed += rebuilt

        with Session(engine) as session:
            deferred = _defer_enrichment_to_waiting_push(session)
        if deferred:
            # Another execution email is already waiting. Import it first; the
            # queued run enriches both, so a burst of fills is not held behind
            # provider-paced enrichment.
            message = f"Gmail push imported {_count(saved, 'fill')} and rebuilt {_count(rebuilt, 'trade')}; enrichment deferred to the next queued push."
            _set_job(job_id, status="succeeded", done=5, total=5, enriched=processed, phase="complete", current=message, finished_at=_now())
            return

        _set_job(job_id, done=2, phase="pipeline_step", current="Running market enrichment")
        # Polygon runs in the background (rate-limited, slow); don't block the
        # push pipeline on it. Its progress is visible via /fills/enrich/status.
        _run_existing_enrichment(JOB_POLYGON_ENRICH, "all", False)
        alpaca = _run_existing_enrichment(JOB_ALPACA_ENRICH, "all", False)
        if alpaca.total:
            processed += _wait_for_job(alpaca.id).enriched

        _set_job(job_id, done=4, phase="pipeline_step", current="Calculating trade path metrics")
        path = _run_existing_enrichment(JOB_TRADE_PATH, "all", False)
        if path.total:
            processed += _wait_for_job(path.id).enriched

        message = f"Gmail push imported {_count(saved, 'fill')}, rebuilt {_count(rebuilt, 'trade')}, and refreshed enrichment."
        if anomalies:
            message += f" {len(anomalies)} anomaly/anomalies logged."
        _set_job(
            job_id,
            status="succeeded",
            done=5,
            total=5,
            enriched=processed,
            phase="complete",
            current=message,
            finished_at=_now(),
        )
    except Exception as exc:
        _set_job(job_id, status="failed", phase="failed", error=str(exc), current=str(exc), finished_at=_now())


_PUSH_QUEUE_LOCK = threading.Lock()


def queue_gmail_push_pipeline(
    session: Session,
    *,
    history_id: str | None = None,
    email_address: str | None = None,
    trigger: str = "http_push",
) -> tuple[JobRun, bool]:
    """Request a Gmail push import; returns (job, created).

    At most one push waits at a time. A notification that arrives while one
    is queued joins it; one that arrives while a push is *running* queues a
    follow-up, because the running import may already have read the cursor.
    """
    with _PUSH_QUEUE_LOCK:
        waiting = session.exec(
            select(JobRun.id)
            .where(JobRun.job_type == JOB_GMAIL_PUSH, JobRun.status == "queued")
            .order_by(JobRun.created_at)
            .limit(1)
        ).first()
        if waiting is not None:
            # Conditional touch: if a worker claimed it in between, fall through.
            touched = session.execute(
                update(JobRun).where(JobRun.id == waiting, JobRun.status == "queued").values(updated_at=_now())
            )
            session.commit()
            if touched.rowcount == 1:
                return session.get(JobRun, waiting), False
        job = create_job(
            session,
            JOB_GMAIL_PUSH,
            {"history_id": history_id, "email_address": email_address, "trigger": trigger},
            total=5,
            current=f"Queued from Gmail notification ({trigger})",
        )
    submit_job(job.id)
    return job, True


@router.get("/summary")
async def sync_summary(session: Session = Depends(get_session)):
    active = _active_job(session)
    latest_failures = [
        latest
        for config in JOB_CONFIG
        if (latest := latest_job(session, config["job_type"])) is not None and latest.status == "failed"
    ]
    latest_success = session.exec(
        select(JobRun)
        .where(JobRun.status == "succeeded")
        .order_by(JobRun.finished_at.desc())
    ).first()
    return {
        "running": active is not None,
        "active_job": _job_to_row(
            session,
            _JOB_CONFIG_BY_TYPE.get(
                active.job_type,
                {"job_type": active.job_type, "label": active.job_type, "description": "", "advanced": False, "progress_unit": "item"},
            ),
        ) if active else None,
        "last_success_at": _utc_iso(latest_success.finished_at) if latest_success else None,
        "errors_count": len(latest_failures),
    }


@router.get("/jobs")
async def list_sync_jobs(session: Session = Depends(get_session)):
    return [_job_to_row(session, config) for config in JOB_CONFIG]


@router.get("/runs")
async def list_sync_runs(limit: int = 50, session: Session = Depends(get_session)):
    runs = session.exec(select(JobRun).order_by(JobRun.created_at.desc()).limit(limit)).all()
    labels = {config["job_type"]: config["label"] for config in JOB_CONFIG}
    labels[JOB_FULL_PIPELINE] = "Full sync pipeline"
    labels[JOB_GMAIL_PUSH] = "Gmail push ingest"
    labels[JOB_RESYNC_ALL] = "Resync all"
    labels[JOB_GMAIL_WATCH_RENEW] = "Gmail watch renewal"
    labels[JOB_GMAIL_LISTENER] = "Gmail notification listener"
    return [
        {
            "id": str(run.id),
            "job_type": run.job_type,
            "label": labels.get(run.job_type, run.job_type),
            "status": run.status,
            "created_at": _utc_iso(run.created_at),
            "started_at": _utc_iso(run.started_at),
            "finished_at": _utc_iso(run.finished_at),
            "duration_seconds": (
                (run.finished_at - run.started_at).total_seconds()
                if run.started_at and run.finished_at
                else None
            ),
            "items_processed": run.enriched,
            "errors_count": 1 if run.error else 0,
            "error_summary": run.error,
            "message": run.current,
        }
        for run in runs
    ]


@router.post("/pipeline/run")
async def run_sync_pipeline(session: Session = Depends(get_session)):
    if _active_job(session):
        raise HTTPException(status_code=409, detail="A sync or enrichment job is already running")
    job = _create_run(session, JOB_FULL_PIPELINE, "Queued full sync pipeline", total=PIPELINE_STEPS)
    submit_job(job.id)
    return {"pipeline_run_id": str(job.id)}


@router.post("/jobs/{job_type}/run")
async def run_sync_job(job_type: str, range: str = "week", force: bool = False, session: Session = Depends(get_session)):
    if job_type in {JOB_POLYGON_ENRICH, JOB_ALPACA_ENRICH, JOB_TRADE_PATH}:
        job = _run_existing_enrichment(job_type, range, force)
        return {"run_id": str(job.id), "started": bool(job.total), "total": job.total}

    if _active_job(session):
        raise HTTPException(status_code=409, detail="A sync or enrichment job is already running")

    runners: dict[str, Callable[[Session, uuid.UUID], tuple[int, str]]] = {
        JOB_GMAIL_SYNC: _run_gmail_sync,
        JOB_FILL_CHECK: _run_fill_check,
        JOB_TRADE_REBUILD: _run_trade_rebuild,
        JOB_OPTIONS_SNAPSHOT: _run_options_snapshot,
        JOB_RVOL_HISTORY: _run_rvol_history,
        JOB_MARKET_CONTEXT: _run_market_context,
        JOB_OUTCOMES: _run_outcomes,
    }
    runner = runners.get(job_type)
    if not runner:
        raise HTTPException(status_code=404, detail="Unknown sync job")

    job = _create_run(session, job_type, "Queued from Sync Center")
    submit_job(job.id)
    return {"run_id": str(job.id), "started": True, "total": job.total}


@router.post("/advanced/rebuild-all")
async def advanced_rebuild_all(session: Session = Depends(get_session)):
    if _active_job(session):
        raise HTTPException(status_code=409, detail="A sync or enrichment job is already running")
    job = _create_run(session, JOB_TRADE_REBUILD, "Queued advanced rebuild")
    submit_job(job.id)
    return {"run_id": str(job.id)}


@router.post("/advanced/resync-all")
async def advanced_resync_all(
    body: DestructiveConfirmation | None = None,
    session: Session = Depends(get_session),
):
    # Checked before the job row is created, so a refused request leaves no
    # trace of work that never started.
    environment = require_destructive_confirmation(
        body.confirm if body else None, "POST /sync/advanced/resync-all"
    )
    if _active_job(session):
        raise HTTPException(status_code=409, detail="A sync or enrichment job is already running")
    job = _create_run(
        session,
        JOB_RESYNC_ALL,
        f"Queued destructive resync on {environment.identity} ({environment.name})",
        params={"confirmed_database": environment.identity},
    )
    submit_job(job.id)
    return {"run_id": str(job.id)}


def _run_resync_all(session: Session, job_id: uuid.UUID) -> tuple[int, str]:
    job = session.get(JobRun, job_id)
    confirmation = json.loads(job.params_json).get("confirmed_database")
    if not confirmation:
        raise RuntimeError("Resync has no recorded database confirmation; submit a new request.")
    require_destructive_confirmation(confirmation, "background resync-all")
    _clear_derived_trade_data(session)
    # Manual fills and fills written from Robinhood's order history stay: no email will re-import them.
    session.exec(delete(Fill).where(not_(Fill.raw_email_id.like("manual:%")), not_(Fill.raw_email_id.like("robinhood:%"))))
    session.commit()
    result = _import_fills_from_gmail(session, start_enrichment=False, whole_history=True)
    _clear_derived_trade_data(session)  # a rebuild may have run on the kept fills while Gmail was read
    rebuilt, anomalies = _persist_rebuild(session, anomalies_label="/sync/resync-all")
    session.commit()
    message = f"Resynced {_count(result['saved'], 'fill')}, rebuilt {_count(rebuilt, 'trade')}."
    if anomalies:
        message += f" {len(anomalies)} anomaly/anomalies logged."
    return result["saved"], message


def execute_sync_job(job: JobRun) -> None:
    """Dispatch persisted work only after job_runtime has claimed ownership."""
    if job.job_type == JOB_FULL_PIPELINE:
        _run_pipeline(job.id)
    elif job.job_type == JOB_GMAIL_PUSH:
        _run_gmail_push_pipeline(job.id)
    else:
        runners = {
            JOB_GMAIL_SYNC: _run_gmail_sync,
            JOB_FILL_CHECK: _run_fill_check,
            JOB_TRADE_REBUILD: _run_trade_rebuild,
            JOB_RESYNC_ALL: _run_resync_all,
            JOB_GMAIL_WATCH_RENEW: _run_gmail_watch_renew,
            JOB_OPTIONS_SNAPSHOT: _run_options_snapshot,
            JOB_RVOL_HISTORY: _run_rvol_history,
            JOB_MARKET_CONTEXT: _run_market_context,
            JOB_OUTCOMES: _run_outcomes,
        }
        runner = runners.get(job.job_type)
        if runner is None:
            raise ValueError(f"Unsupported sync job: {job.job_type}")
        _run_simple_job(job.id, runner)
