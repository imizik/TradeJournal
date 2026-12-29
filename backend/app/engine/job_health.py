"""Did every background job actually produce something today? One Telegram ping when one didn't.

Why: the December 3, 2026 audit found jobs that had been failing silently for weeks while their tests passed and their
switches were on: the Friday week review never reached the phone (5 of 5 weeks, held by a shared budget), the desk's
ES/NQ futures line was always empty, the outside-list scan saved 71 of 71 checkpoints ``unavailable``, the 09:00
pre-market archive was refused every morning, the desk value line saved nothing (a missing grant) and the API drained
CPU. Nothing looked at the jobs' output, so nothing noticed. This module looks at the output.

Off unless ``JOB_HEALTH_ENABLED=true``. Inside the API process, twice a day (``SWEEPS``: 10:45 and 19:00 New York), it
runs every registered check (``CHECKS``) whose job is switched on and was due by then, plus the API's background loops
(a loop that ended is a dead job) and the server's CPU, memory and disk (sampled every five minutes between sweeps). Every
problem not already reported that New York day goes into **one** ping (``phone.send``, kind ``job_health``); a clean
sweep sends nothing. Sunday's evening sweep also sends a one-line weekly summary even when the week was clean, so a
silent checker is itself noticed. Sweeps missed while the API was down run on start-up if their slot is under four hours
old. Never through the notification policy's budgets: a health ping is never held (as ``deploy/alerts.py`` is not).

Each check reads only what its job already writes: an outbox row's ``delivery``, a dated JSON file, a store's passes, a
``job_run`` row. No provider call except the futures probe (two Yahoo quotes, the desk's own reader). A check whose
evidence cannot be read says so as its problem: unknown is reported, never read as fine.

**Every background job must be registered.** ``COVERAGE`` maps each API background starter in ``app/main.py``
(``_maybe_start_*``, ``_maybe_autostart_*``, the inline first-pullback watcher) and each timer in ``deploy/systemd`` to
the checks that prove it produced output, or to a reason it has none here. ``tests/test_job_health.py`` fails when a new
starter or timer is not in ``COVERAGE``, or a covered check does not exist.

``python -m app.engine.job_health`` runs today's due checks once and prints them (no ping, no state): the deploy check.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, date, datetime, time as dtime, timedelta
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import time
from typing import Callable

from sqlmodel import Session, col, func, select

from app.engine.chart_math import ET, session_windows

log = logging.getLogger(__name__)

KIND = "job_health"
ROOT = Path(__file__).resolve().parents[2] / "data" / "job_health"
SWEEPS = {"morning": dtime(10, 45), "evening": dtime(19, 0)}
LATE_LIMIT = 4 * 60 * 60  # a sweep missed while the API was down still runs this long after its slot
LOOP_SECONDS = 60
SAMPLE_SECONDS = 5 * 60
KEEP_DAYS = 14
MAX_LINES = 12  # a ping lists this many problems, then counts the rest

# Server resources, judged over the samples since the previous sweep.
CPU_BUSY_PCT = 85  # whole-server CPU busy, average
API_CPU_PCT = 50  # the API process alone, percent of one core, average (the Dec 3 drain ran it hot all day)
MEM_FREE_PCT = 10  # memory available, the lowest sample
DISK_USED_PCT = 85
MIN_SAMPLES = 6  # half an hour of samples before an average means anything

# A loop can stay alive while every pass fails (the depth recorder did for a month). The loops below keep their last
# pass's error (``last_error``, cleared by the next good pass). They are looked at with the resource samples, every
# SAMPLE_SECONDS; a loop found failing at every look for this long is reported. That is sampled evidence: good passes
# between two looks are not seen, and an API restart starts the count again.
FAILING_SECONDS = 15 * 60
PASS_ERRORS = ("position_companion", "telegram_replies", "research_queue", "proving_ground", "paper_runner", "shadow_book")
FILLS_STALE_SECONDS = 45 * 60  # the Robinhood fills poller reads every minute in market hours, every fifteen outside


def enabled() -> bool:
    return os.environ.get("JOB_HEALTH_ENABLED", "").strip().lower() == "true"


def _on(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() == "true"


# --------------------------------------------------------------------------- what a check sees


@dataclass
class Ctx:
    engine: object
    now: float
    calendar: object = None
    app: object = None
    data: Path = ROOT.parent  # backend/data, where the file-keeping jobs write

    @property
    def local(self) -> datetime:
        return datetime.fromtimestamp(self.now, ET)

    @property
    def day(self) -> date:
        return self.local.date()

    def trading(self, day: date | None = None) -> bool:
        day = day or self.day
        hours = self.calendar.hours(day) if self.calendar is not None else None
        return any(w[0] == "regular" for w in session_windows(day, hours))

    def week_end(self) -> bool:
        """Today is the week's last trading day (Friday, or the day before a Friday holiday)."""
        from app.engine.week_review_auto import last_trading_day
        return last_trading_day(self.calendar, self.day)

    def utc_since(self, hhmm: dtime, day: date | None = None) -> datetime:
        """A New York clock time on ``day`` as naive UTC, the database's convention."""
        day = day or self.day
        return datetime.combine(day, hhmm, ET).astimezone(UTC).replace(tzinfo=None)


@dataclass(frozen=True)
class Check:
    name: str
    label: str  # the job in plain words, the ping's line starts with it
    sweep: str  # "morning" | "evening": the first sweep by which the job's output must exist
    days: str  # "trading" | "every" | "week_end" | "weekday"
    active: Callable[[Ctx], bool]  # the job is switched on (a check of a job that is off never runs)
    verify: Callable[[Ctx], str | None]  # None when the output is there, else the problem in one sentence


# --------------------------------------------------------------------------- helpers the checks share


def _outbox(model, key_field: str, key: Callable[[Ctx], date], ok=("sent", "skipped")) -> Callable[[Ctx], str | None]:
    """A once-a-day (or week) outbox row: its ``delivery`` must be sent or skipped (nothing to say)."""

    def verify(ctx: Ctx) -> str | None:
        with Session(ctx.engine) as db:
            row = db.exec(select(model).where(getattr(model, key_field) == key(ctx))).first()
        if row is None:
            return "never ran today (no row)."
        if row.delivery in ok:
            return None
        why = f" ({_short(row.last_error)})" if getattr(row, "last_error", None) else ""
        return {"held": "was held by the ping budget, so it never reached the phone",
                "expired": "expired before it could be sent",
                "unknown": "send not confirmed (it may or may not have arrived)",
                "preparing": "is stuck preparing",
                "pending": "is still waiting to send",
                "sending": "is stuck sending"}.get(row.delivery, f"ended {row.delivery}") + why + "."
    return verify


def _short(text: str | None, limit: int = 90) -> str:
    line = (text or "").strip().splitlines()[0].rstrip(".") if (text or "").strip() else ""
    return line if len(line) <= limit else line[: limit - 1] + "…"


def _json(path: Path) -> dict | None:
    try:
        found = json.loads(path.read_text())
        return found if isinstance(found, dict) else None
    except (OSError, ValueError):
        return None


def _job_ran(job_type: str, since: dtime) -> Callable[[Ctx], str | None]:
    """A systemd timer that queues an API job: a run of ``job_type`` succeeded today after ``since`` New York."""

    def verify(ctx: Ctx) -> str | None:
        from app.models import JobRun
        with Session(ctx.engine) as db:
            runs = db.exec(select(JobRun).where(JobRun.job_type == job_type, JobRun.created_at >= ctx.utc_since(since))
                           .order_by(col(JobRun.created_at).desc())).all()
        if any(r.status == "succeeded" for r in runs):
            return None
        if not runs:
            return f"no run since {since:%H:%M} ET (the timer fired nothing, or it was skipped behind another job)."
        newest = runs[0]
        return f"no run succeeded since {since:%H:%M} ET; newest is {newest.status}" + (
            f": {_short(newest.error)}." if newest.error else ".")
    return verify


def _timer_on(timer: str) -> Callable[[Ctx], bool]:
    """The timer (or any unit) is installed and enabled on this machine; unreadable (no systemd, as in development) counts as off."""

    def active(_ctx: Ctx) -> bool:
        try:
            out = subprocess.run(["systemctl", "show", timer, "--property=UnitFileState,ActiveState"],
                                 capture_output=True, text=True, timeout=10, check=True).stdout
        except (OSError, subprocess.SubprocessError):
            return False
        fields = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        return fields.get("UnitFileState") == "enabled"
    return active


# --------------------------------------------------------------------------- the checks, one per expected output


def _premarket_archive(ctx: Ctx) -> str | None:
    root = ctx.data / "premarket_archive"
    name = f"{ctx.day.isoformat()}.json"
    if (root / name).exists() or (root / "delayed" / name).exists():
        return None
    return "no 09:00 archive saved today, so the morning brief has no market movers."


def _outside_scan(slots: tuple[str, ...]) -> Callable[[Ctx], str | None]:
    def verify(ctx: Ctx) -> str | None:
        bad = []
        hours = ctx.calendar.hours(ctx.day) if ctx.calendar is not None else None
        regular = next((w for w in session_windows(ctx.day, hours) if w[0] == "regular"), None)
        close = regular[2] if regular else 24 * 60
        for slot in slots:
            if int(slot[:2]) * 60 + int(slot[2:]) >= close:
                continue  # an early close: the scan writes no checkpoint at or after it
            record = _json(ctx.data / "radar_outside_list" / ctx.day.isoformat() / f"{slot}.json")
            if record is None:
                bad.append(f"{slot[:2]}:{slot[2:]} missing")
            elif record.get("status") != "ok":
                bad.append(f"{slot[:2]}:{slot[2:]} {record.get('status') or 'unreadable'}")
        return f"checkpoints {', '.join(bad)}." if bad else None
    return verify


def _radar_store(ctx: Ctx):
    """The running recorder's store inside the API; the store file read-only from the command line (no app)."""
    if ctx.app is None:
        from app.engine.radar_store import RadarStore
        path = os.environ.get("RADAR_STORE", "").strip()
        return RadarStore(path, read_only=True) if path and os.path.isabs(path) and Path(path).exists() else None
    runner = getattr(getattr(ctx.app, "state", None), "radar", None)
    return runner.store if runner is not None else None


def _radar_passes(ctx: Ctx) -> str | None:
    store = _radar_store(ctx)
    if store is None:
        return "Radar is switched on but did not start (no recorder in the API)."
    from app.engine import radar_rules
    passes = store.passes(ctx.day.isoformat())
    usable = sum(p["status"] in radar_rules.USABLE for p in passes)
    if not passes:
        return "recorded no pass today."
    if usable < len(passes) / 2:
        return f"only {usable} of {len(passes)} passes today were usable (quotes failing)."
    return None


def _shadow_book(ctx: Ctx) -> str | None:
    store = _radar_store(ctx)
    if store is None:
        return None  # Radar's own check reports a recorder that did not start
    from app.models import ShadowBookDecision
    events = store.events(ctx.day.isoformat())
    with Session(ctx.engine) as db:
        rows = db.exec(select(ShadowBookDecision).where(ShadowBookDecision.session_date == ctx.day)).all()
    if events and not rows:
        return f"Radar flagged {len(events)} events today and the shadow trader judged none."
    stuck = [r for r in rows if r.status == "deciding" and r.claimed_at < datetime.utcnow() - timedelta(hours=1)]
    if stuck:
        return f"{len(stuck)} decisions claimed and never answered."
    errors = [r for r in rows if r.status == "error"]
    if errors and not any(r.status in ("plan", "skip") for r in rows):
        return f"all {len(errors)} of today's turns errored ({_short(errors[-1].reason, 60) or 'no reason kept'})."
    return None


def _macro_slot(slot: str) -> Callable[[Ctx], str | None]:
    def verify(ctx: Ctx) -> str | None:
        from app.engine import chatter, macro_news
        record = (chatter.load(macro_news.DIGEST_STATE, ctx.data / "chatter").get("slots") or {}).get(f"{ctx.day.isoformat()}:{slot}")
        if record is None:
            return "never ran (no slot record)."
        state, error = record.get("state"), record.get("error") or ""
        if state == "sent" or (state == "skipped" and error.startswith("No new story")):
            return None
        return f"ended {state}" + (f": {_short(error)}" if error else "") + "."
    return verify


def _macro_news(ctx: Ctx) -> str | None:
    from app.engine import chatter, macro_news
    ok_at = chatter.load(macro_news.STATE, ctx.data / "chatter").get("ok_at")
    if not ok_at:
        return "headlines have never been read."
    hours = (ctx.now - ok_at) / 3600
    return f"headlines last read {hours:.0f} h ago." if hours > 2 else None


def _self_check(ctx: Ctx) -> str | None:
    entry = _json(ctx.data / "self_check" / f"{ctx.day.isoformat()}.json")
    if entry is None:
        return "the open self-check did not run today."
    ping = str(entry.get("ping") or "")
    from app.engine.self_check import QUIET
    return None if ping in ("sent", QUIET) else f"ran, but its line did not reach the phone ({_short(ping) or 'no send'})."


def _day_call(ctx: Ctx) -> str | None:
    entry = _json(ctx.data / "day_call" / f"{ctx.day.isoformat()}.json")
    if not entry or not entry.get("calls"):
        return "made no call today."
    return None


def _day_call_scored(ctx: Ctx) -> str | None:
    entry = _json(ctx.data / "day_call" / f"{ctx.day.isoformat()}.json")
    if not entry or not entry.get("calls"):
        return "made no call today."
    return None if entry.get("score") else "today's calls were not scored at the close."


def _futures(ctx: Ctx) -> str | None:
    from app.engine import futures_line
    found = {row.get("symbol") for row in futures_line.rows(ctx.now).get("rows") or []}
    missing = [name for name, _ in futures_line.SYMBOLS if name not in found]
    return f"no {'/'.join(missing)} quote read, so the desk's pre-market line is blank." if missing else None


def _desk_value(ctx: Ctx) -> str | None:
    from app.models import DeskAccountValue, DeskUseDay
    with Session(ctx.engine) as db:
        used = db.exec(select(func.count()).select_from(DeskUseDay).where(DeskUseDay.day == ctx.day)).one()
        if not used:
            return None  # the line is drawn from desk reads; no desk open, nothing to store
        saved = db.exec(select(func.count()).select_from(DeskAccountValue)
                        .where(DeskAccountValue.day == ctx.day.isoformat())).one()
    return None if saved else "the desk was open today but no account value was saved."


def _options_snapshot(ctx: Ctx) -> str | None:
    from app.models import OptionSnapshotDay
    with Session(ctx.engine) as db:
        rows = db.exec(select(OptionSnapshotDay).where(OptionSnapshotDay.session_date == ctx.day)).all()
    if not rows:
        return "no snapshot recorded for today's session."
    # A partial with some expirations is the 16:20 pass that the 19:20 pass completes; one with none read nothing.
    bad = [r.underlying for r in rows if r.status == "unavailable" or (r.status != "recorded" and not r.recorded)]
    return f"nothing recorded for {', '.join(bad[:5])}." if bad else None


def _gmail_recent(ctx: Ctx) -> str | None:
    from app.models import JobRun
    # The timer checks every five minutes 09:00-16:55 on weekdays and hourly otherwise; off-hours one skipped slot is fine.
    busy = ctx.day.weekday() < 5 and dtime(9, 30) <= ctx.local.time() < dtime(17, 0)
    minutes = 30 if busy else 130
    since = datetime.fromtimestamp(ctx.now, UTC).replace(tzinfo=None) - timedelta(minutes=minutes)
    with Session(ctx.engine) as db:
        newest = db.exec(select(JobRun).where(JobRun.job_type == "gmail_sync").order_by(col(JobRun.created_at).desc())).first()
    if newest is None or newest.created_at < since:
        return f"no fill-email check in the last {minutes} minutes."
    return None


# The depth recorder's public heartbeat (scripts/moomoo_depth_recorder.write_heartbeat). Its state directory is private
# to its own user, so this file in the unit's RuntimeDirectory is all the API can see of it.
DEPTH_UNIT = "tradejournal-depth-recorder.service"
DEPTH_HEARTBEAT = Path("/run/tradejournal-depth-status/heartbeat.json")
DEPTH_STALE_SECONDS = 15 * 60  # the recorder flushes every five seconds while it records


def _unit_age(unit: str) -> float | None:
    """Seconds since the unit last became active, or None when systemd cannot say (not Linux, not active)."""
    try:
        out = subprocess.run(["systemctl", "show", unit, "--property=ActiveState,SubState,NRestarts,ActiveEnterTimestampMonotonic"],
                             capture_output=True, text=True, timeout=10, check=True).stdout
        fields = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        entered = int(fields.get("ActiveEnterTimestampMonotonic") or 0)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if fields.get("ActiveState") in ("activating", "reloading"):
        # On its way up (a release starts the API first): too young to judge. A unit that systemd keeps restarting is
        # also "activating" between tries; that one is not starting, it is failing, and is judged as usual.
        looping = fields.get("SubState") == "auto-restart" or (fields.get("NRestarts") or "0") != "0"
        return None if looping else 0.0
    if fields.get("ActiveState") != "active" or entered <= 0:
        return None
    return max(0.0, time.clock_gettime(time.CLOCK_MONOTONIC) - entered / 1e6)


def _depth_recorder(ctx: Ctx) -> str | None:
    """December 10, 2026: moomoo had refused the recorder for a month; the service stayed "active", reconnecting every
    five minutes, and the nightly upload "succeeded" with nothing to move, so nothing reported it.

    Output is owed during the regular session only (the recorder runs 04:00 to 20:00, but thin hours can be silent):
    lines must have reached a day file within DEPTH_STALE_SECONDS of now, or of the close for a sweep after it (the
    19:00 sweep, an early close, a sweep caught up after a restart). A recorder that started under that long ago is
    not judged yet: a deploy restarts it, and one alert a day must not be spent on a start-up (the next sweep judges
    it). The evening sweep cannot tell a recorder that wrote only after the close; the morning sweep is that check."""
    hours = ctx.calendar.hours(ctx.day) if ctx.calendar is not None else None
    regular = next((w for w in session_windows(ctx.day, hours) if w[0] == "regular"), None)
    if regular is None:
        return None
    midnight = datetime.combine(ctx.day, dtime(0), ET).timestamp()
    opened, closed = midnight + regular[1] * 60, midnight + regular[2] * 60
    if ctx.now < opened + DEPTH_STALE_SECONDS:
        return None  # nothing owed yet
    age = _unit_age(DEPTH_UNIT)
    if age is not None and age < DEPTH_STALE_SECONDS:
        return None
    beat = _json(DEPTH_HEARTBEAT)
    if beat is None:
        return "is switched on but publishes no heartbeat (it is stopped, or runs a build from before this check)."
    state = _short(str(beat.get("state") or "unknown"), 60)
    updated, wrote = beat.get("updated_ms"), beat.get("last_write_ms")
    if not isinstance(updated, (int, float)) or ctx.now - updated / 1000 > DEPTH_STALE_SECONDS:
        return f"its heartbeat is stale (state: {state})."
    if not isinstance(wrote, (int, float)):
        if state.startswith("idle") and age is not None and ctx.now - age >= closed:
            return None  # restarted after the close (a late deploy), now idle: today's writes are not in its memory
        return f"has written nothing since it started (state: {state})."
    if wrote / 1000 < min(ctx.now, closed) - DEPTH_STALE_SECONDS:
        return f"has written nothing since {datetime.fromtimestamp(wrote / 1000, ET):%b %-d %H:%M} ET (state: {state})."
    return None


def _week_start(ctx: Ctx) -> date:
    return ctx.day - timedelta(days=ctx.day.weekday())


def _today(ctx: Ctx) -> date:
    return ctx.day


def _model(name: str):
    def get():
        from app import models
        return getattr(models, name)
    return get


def _outbox_lazy(model_name: str, key_field: str, key, starts: tuple[str, str] | None = None) -> Callable[[Ctx], str | None]:
    """``starts``: (module, function) giving the producer's configured minute of the day; before it (plus an hour
    for the turn and its send) the row is not owed yet, so a later configured slot is never a false alarm."""

    def verify(ctx: Ctx) -> str | None:
        if starts is not None:
            import importlib
            minute = getattr(importlib.import_module(f"app.engine.{starts[0]}"), starts[1])()
            if ctx.local.hour * 60 + ctx.local.minute < minute + 60:
                return None
        return _outbox(_model(model_name)(), key_field, key)(ctx)
    return verify


def _env(*names: str) -> Callable[[Ctx], bool]:
    return lambda _ctx: all(_on(n) for n in names)


def _lab(name: str) -> Callable[[Ctx], bool]:
    """The job's switch and Copilot Lab: these senders stay dormant (no row at all) while the Lab is off."""

    def active(_ctx: Ctx) -> bool:
        if not _on(name):
            return False
        from app.ai import copilot
        return copilot.settings().enabled
    return active


def _copilot_live(_ctx: Ctx) -> bool:
    return _on("COPILOT_ENABLED")


def _self_check_on(_ctx: Ctx) -> bool:
    """The producer's own gates (app/main.py _maybe_start_self_check): its switch and the copilot on live evidence."""
    from app.ai import copilot
    from app.engine import self_check
    if not self_check.enabled():
        return False
    found = copilot.settings()
    return found.enabled and found.evidence == "live"


CHECKS: tuple[Check, ...] = (
    Check("premarket_prep", "Morning prep (09:00)", "morning", "trading", _lab("PREMARKET_PREP_ENABLED"),
          _outbox_lazy("PremarketPrep", "day", _today, ("premarket_prep", "prep_minute"))),
    Check("premarket_archive", "Pre-market archive (09:00)", "morning", "trading", _env("PREMARKET_ARCHIVE_ENABLED"),
          _premarket_archive),
    Check("outside_scan_am", "Radar outside-list scan", "morning", "trading", _env("RADAR_WHOLE_MARKET_ENABLED"),
          _outside_scan(("0945", "1030"))),
    Check("outside_scan_pm", "Radar outside-list scan", "evening", "trading", _env("RADAR_WHOLE_MARKET_ENABLED"),
          _outside_scan(("1200", "1400"))),
    Check("radar_passes", "Radar quote recorder", "morning", "trading", _env("RADAR_ENABLED"), _radar_passes),
    Check("shadow_book", "Shadow trader", "evening", "trading", _env("RADAR_ENABLED", "SHADOW_BOOK_ENABLED"), _shadow_book),
    Check("macro_news", "Macro headlines", "morning", "weekday", _env("MACRO_NEWS_ENABLED"), _macro_news),
    Check("macro_digest_am", "Macro digest (08:15)", "morning", "trading", _env("MACRO_NEWS_ENABLED", "MACRO_DIGEST_PINGS"),
          _macro_slot("am")),
    Check("macro_digest_pm", "Macro wrap (16:45)", "evening", "trading", _env("MACRO_NEWS_ENABLED", "MACRO_DIGEST_PINGS"),
          _macro_slot("pm")),
    Check("self_check", "Open self-check (09:31)", "morning", "trading", _self_check_on, _self_check),
    Check("day_call", "Day call", "morning", "trading", _env("DAY_CALL_ENABLED"), _day_call),
    Check("day_call_score", "Day call score", "evening", "trading", _env("DAY_CALL_ENABLED"), _day_call_scored),
    Check("futures_line", "Desk ES/NQ futures line", "morning", "trading", _copilot_live, _futures),
    Check("desk_value", "Desk account value line", "evening", "trading", _env("ROBINHOOD_READ_ENABLED"), _desk_value),
    Check("day_replay", "Watch your day (16:20)", "evening", "trading", _env("DAY_REPLAY_ENABLED"),
          _outbox_lazy("DayReplay", "day", _today)),
    Check("evening_review", "Evening review (16:30)", "evening", "trading", _env("EVENING_REVIEW_PING_ENABLED"),
          _outbox_lazy("EveningReview", "day", _today, ("evening_review", "at_minute"))),
    Check("week_review", "Week review (Fri 16:45)", "evening", "week_end", _lab("WEEK_REVIEW_AUTO_ENABLED"),
          _outbox_lazy("WeekReviewAuto", "week_start", _week_start, ("week_review_auto", "review_minute"))),
    Check("sync_pipeline", "Sync Everything (17:00)", "evening", "every", _timer_on("tradejournal-sync-pipeline.timer"),
          _job_ran("full_pipeline", dtime(17, 0))),
    Check("options_snapshot", "Options snapshot (16:20)", "evening", "trading",
          _timer_on("tradejournal-options-snapshot.timer"), _options_snapshot),
    Check("rvol_history", "Relative volume history (08:40)", "morning", "trading",
          _timer_on("tradejournal-rvol-history.timer"), _job_ran("rvol_history", dtime(8, 40))),
    Check("market_context", "Earnings and VIX refresh", "morning", "trading", _timer_on("tradejournal-market-context.timer"),
          _job_ran("market_context", dtime(6, 0))),
    Check("gmail_sync", "Fill-email check", "morning", "every", _timer_on("tradejournal-gmail-sync.timer"),
          _gmail_recent),
    Check("depth_recorder", "Level 2 depth recorder", "morning", "trading",
          lambda ctx: _timer_on(DEPTH_UNIT)(ctx), _depth_recorder),
)
BY_NAME = {c.name: c for c in CHECKS}

# Every background job, mapped to the checks that prove it produced output, or why it has none here. ``loops`` is the
# sweep's own check that the job's asyncio loop is still running (``JobHealth.loops``). Enforced by
# tests/test_job_health.py against app/main.py and deploy/systemd/*.timer.
LOOPS = "loops"
PASSES = "passes"  # ``JobHealth.failing``: the loop is alive but its passes have been failing (PASS_ERRORS, the fills poller)
COVERAGE: dict[str, tuple[str, ...] | str] = {
    # app/main.py starters
    "level_alerts": ("premarket_prep", "day_replay", "evening_review", "week_review", "day_call", "day_call_score", LOOPS),
    "telegram_replies": (LOOPS, PASSES),
    # Loop-only below this line means the job owes nothing on a given day (it speaks only when something happens, or
    # sends nothing when there is nothing to say) and keeps no record of a pass that found nothing.
    "market_watch": (LOOPS,),
    "premarket_archive": ("premarket_archive", LOOPS),
    "radar_outside_scan": ("outside_scan_am", "outside_scan_pm", LOOPS),
    "radar": ("radar_passes", LOOPS),
    "proving_ground": (LOOPS, PASSES),
    "jo_morning": "deploy/alerts.py watches the morning brief (JO_MORNING_ALERTS)",
    "thesis_watch": (LOOPS,),
    "research_queue": (LOOPS, PASSES),
    "shadow_book": ("shadow_book", LOOPS, PASSES),
    "position_companion": (LOOPS, PASSES),
    "chatter": ("macro_news", "macro_digest_am", "macro_digest_pm", LOOPS),
    "robinhood_fills": (LOOPS, PASSES),
    "paper_runner": (LOOPS, PASSES),
    "self_check": ("self_check", LOOPS),
    "copilot_self_test": (LOOPS,),  # its own ping says when a day's questions all failed
    "note_digest": (LOOPS,),
    "leak_bill": (LOOPS,),
    "voice_journal": (LOOPS,),
    "morning_glance": (LOOPS,),
    "first_pullback": (LOOPS,),
    "job_health": "the checker itself; its Sunday summary shows it runs",
    "webull_listener": "dormant; deploy/alerts.py watches job runs",
    "gmail_watch": "deploy/alerts.py watches GET /gmail/health",
    "gmail_listener": "deploy/alerts.py watches GET /gmail/health",
    "contract_decisions": "owner-requested timers only; each checkpoint reports missing or stale quotes in Contract Lab",
    # the desk's on-demand reads (no loop of their own)
    "futures_line": ("futures_line",),
    "desk_value_line": ("desk_value",),
    # deploy/systemd timers
    "tradejournal-sync-pipeline.timer": ("sync_pipeline",),
    "tradejournal-options-snapshot.timer": ("options_snapshot",),
    "tradejournal-rvol-history.timer": ("rvol_history",),
    "tradejournal-market-context.timer": ("market_context",),
    "tradejournal-gmail-sync.timer": ("gmail_sync",),
    "tradejournal-alerts.timer": "the server watchdog itself (ntfy, dead-man's switch)",
    "tradejournal-autodeploy.timer": "deploys report their own result",
    "tradejournal-backup.timer": "deploy/alerts.py alerts on a failed backup service",
    "tradejournal-offsite-backup.timer": "deploy/alerts.py alerts on a failed offsite service",
    "tradejournal-company-research.timer": "opt-in research run; its page shows each run",
    "tradejournal-plan-reviews.timer": "deploy/alerts.py alerts on a failed nightly review",
    # An upload with nothing to move succeeds: whether there were days to upload is the recorder's check below.
    "tradejournal-depth-upload.timer": "deploy/alerts.py alerts on a failed depth upload",
    # deploy/systemd services that run all day (no timer, no API loop)
    "tradejournal-depth-recorder.service": ("depth_recorder",),
    "tradejournal-practice.timer": "opt-in, disabled (PRACTICE_SCHEDULE_ENABLED)",
    "tradejournal-scalp-shortlist-live.timer": "a dated trial that ended Dec 2, 2026",
    "tradejournal-scalp-shortlist-recap.timer": "a dated trial that ended Dec 2, 2026",
    "tradejournal-scalp-shortlist-warmup.timer": "a dated trial that ended Dec 2, 2026",
}


def due(check: Check, ctx: Ctx, sweep: str) -> bool:
    """The check belongs to this sweep (or an earlier one today that it missed) and its day kind matches."""
    if list(SWEEPS).index(check.sweep) > list(SWEEPS).index(sweep):
        return False
    if check.days == "trading":
        return ctx.trading()
    if check.days == "week_end":
        return ctx.week_end()
    if check.days == "weekday":
        return ctx.day.weekday() < 5
    return True


def run_checks(ctx: Ctx, sweep: str) -> list[tuple[str, str]]:
    """(check name, problem line) for each due, switched-on check that found its output missing."""
    problems = []
    for check in CHECKS:
        try:
            if not check.active(ctx) or not due(check, ctx, sweep):
                continue
            found = check.verify(ctx)
        except Exception as exc:  # noqa: BLE001 - a check that cannot read its evidence is a finding, not a pass
            log.warning("job health: %s could not be checked", check.name, exc_info=True)
            found = f"could not be checked ({type(exc).__name__})."
        if found:
            problems.append((check.name, f"{check.label}: {found}"))
    return problems


# --------------------------------------------------------------------------- server resources


def _cpu_times() -> tuple[int, int] | None:
    try:
        fields = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:]]
    except (OSError, ValueError, IndexError):
        return None
    idle = fields[3] + (fields[4] if len(fields) > 4 else 0)
    return sum(fields), idle


def _own_cpu() -> float | None:
    try:
        parts = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()
        return (int(parts[11]) + int(parts[12])) / os.sysconf("SC_CLK_TCK")  # utime + stime, seconds
    except (OSError, ValueError, IndexError):
        return None


def _mem_free_pct() -> float | None:
    try:
        info = {k: int(v.split()[0]) for k, v in (line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())}
        return 100 * info["MemAvailable"] / info["MemTotal"]
    except (OSError, ValueError, KeyError, ZeroDivisionError):
        return None


class Resources:
    """Five-minute samples of whole-server CPU, the API's own CPU and free memory, since the last sweep."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.samples: list[dict] = []
        self._last: tuple[float, tuple[int, int] | None, float | None] | None = None

    def sample(self) -> None:
        now, cpu, own = self.clock(), _cpu_times(), _own_cpu()
        if self._last is not None:
            then, last_cpu, last_own = self._last
            entry: dict = {"at": now, "mem_free": _mem_free_pct()}
            if cpu and last_cpu and cpu[0] > last_cpu[0]:
                total, idle = cpu[0] - last_cpu[0], cpu[1] - last_cpu[1]
                entry["busy"] = 100 * (total - idle) / total
            if own is not None and last_own is not None and now > then:
                entry["api"] = 100 * (own - last_own) / (now - then)
            self.samples.append(entry)
        self._last = (now, cpu, own)

    def problems(self, disk_path: str = "/") -> list[tuple[str, str]]:
        found = []
        samples, self.samples = self.samples, []

        def avg(key):
            values = [s[key] for s in samples if s.get(key) is not None]
            return sum(values) / len(values) if len(values) >= MIN_SAMPLES else None

        busy, api = avg("busy"), avg("api")
        if busy is not None and busy >= CPU_BUSY_PCT:
            found.append(("cpu", f"Server CPU: {busy:.0f}% busy on average since the last check."))
        if api is not None and api >= API_CPU_PCT:
            found.append(("api_cpu", f"API process: {api:.0f}% of a CPU core on average since the last check (a job is spinning)."))
        free = [s["mem_free"] for s in samples if s.get("mem_free") is not None]
        if free and min(free) < MEM_FREE_PCT:
            found.append(("memory", f"Server memory: down to {min(free):.0f}% available."))
        try:
            usage = shutil.disk_usage(disk_path)
            used = 100 * usage.used / usage.total
            if used >= DISK_USED_PCT:
                found.append(("disk", f"Server disk: {used:.0f}% full ({usage.free / 1024**3:.1f} GB free)."))
        except OSError:
            pass
        return found


# --------------------------------------------------------------------------- the runner


def _fills_problem(seen: dict, now: float) -> str | None:
    """What is wrong with the Robinhood fills poller's newest pass (``robinhood_fills.Poller.status``), or None. The
    poller keeps its last status when a pass raises, so a pass that never completes shows as ``not run`` or as an old
    ``ok``; ``feed off or signed out`` is a problem only while the read feed is switched on (then it is signed out)."""
    what, at = str(seen.get("state") or ""), seen.get("at")
    if what == "off":
        return None
    if what.startswith("read failed"):
        return _short(what, 60)
    if what == "feed off or signed out":
        from app.engine import robinhood_fills
        return "signed out of Robinhood" if robinhood_fills.feed_on() else None
    if what == "not run":
        return "no pass has completed"
    if what == "ok":
        if isinstance(at, (int, float)) and now - at > FILLS_STALE_SECONDS:
            return f"no pass since {datetime.fromtimestamp(at, ET):%H:%M} ET"
        return None  # ``complete`` False is also the ordinary page limit on a long history, not a failure
    return _short(what, 60)


def message(problems: list[tuple[str, str]]) -> tuple[str, str]:
    n = len(problems)
    title = f"⚠️ {n} background job{'s' * (n != 1)} need{'s' * (n == 1)} a look"
    lines = [f"• {line}" for _, line in problems[:MAX_LINES]]
    if n > MAX_LINES:
        lines.append(f"…and {n - MAX_LINES} more.")
    return title, "\n".join(lines)


class JobHealth:
    def __init__(self, engine, calendar=None, *, app=None, clock=time.time, root: Path = ROOT, data: Path = ROOT.parent,
                 send=None, tasks: Callable[[], dict] | None = None):
        self.engine, self.calendar, self.app, self.clock, self.root, self.data = engine, calendar, app, clock, root, data
        self._send = send
        self._tasks = tasks or (lambda: dict(getattr(getattr(app, "state", None), "background_tasks", None) or {}))
        self.resources = Resources(clock)
        self._sampled = 0.0
        self._failing: dict[str, tuple[float, str]] = {}  # loop -> (first seen failing, its error), while it keeps failing

    # state: which sweeps ran and what was reported, per New York day
    def _state(self) -> dict:
        return _json(self.root / "state.json") or {}

    def _save(self, state: dict) -> None:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            oldest = (datetime.fromtimestamp(self.clock(), ET).date() - timedelta(days=KEEP_DAYS)).isoformat()
            for key in ("sweeps", "reported"):
                state[key] = {k: v for k, v in (state.get(key) or {}).items() if k[:10] >= oldest}
            tmp = self.root / "state.tmp"
            tmp.write_text(json.dumps(state, sort_keys=True))
            tmp.replace(self.root / "state.json")
        except OSError:
            log.warning("job health state could not be saved", exc_info=True)

    def loops(self) -> list[tuple[str, str]]:
        """A background loop whose task ended (an exception escaped, or it returned) is a job that stopped."""
        found = []
        for name, task in self._tasks().items():
            if task is None or not task.done():
                continue
            why = "it returned"
            if task.cancelled():
                why = "it was cancelled"
            elif task.exception() is not None:
                why = f"{type(task.exception()).__name__}: {_short(str(task.exception()), 60)}"
            found.append((f"loop:{name}", f"{name.replace('_', ' ').capitalize()} loop stopped ({why}); restart the API."))
        return found

    def _pass_errors(self, now: float) -> dict[str, str]:
        """Each watched loop whose newest pass failed, with its error; read from the running objects, no call. A loop
        whose task ended is ``loops``' finding, not this one's."""
        state = getattr(self.app, "state", None)
        ended = {name for name, task in self._tasks().items() if task is not None and task.done()}
        found = {}
        for name in PASS_ERRORS:
            error = getattr(getattr(state, name, None), "last_error", None)
            if error and name not in ended:
                found[name] = _short(str(error), 60)
        poller = getattr(state, "robinhood_fills", None)
        if poller is not None and "robinhood_fills" not in ended:
            problem = _fills_problem(poller.status(), now)
            if problem:
                found["robinhood_fills"] = problem
        return found

    def note_failing(self, now: float) -> None:
        """Remember when each failing loop was first seen failing; a loop seen with a good pass since is forgotten."""
        errors = self._pass_errors(now)
        self._failing = {name: (self._failing.get(name, (now, ""))[0], error) for name, error in errors.items()}

    def failing(self, now: float) -> list[tuple[str, str]]:
        """A loop that is running but was failing at every look for FAILING_SECONDS: alive is not the same as working."""
        self.note_failing(now)
        return [(f"failing:{name}", f"{name.replace('_', ' ').capitalize()} loop is running but was failing at every "
                 f"check since {datetime.fromtimestamp(since, ET):%H:%M} ET ({error}).")
                for name, (since, error) in sorted(self._failing.items()) if now - since >= FAILING_SECONDS]

    def due_sweep(self, state: dict) -> str | None:
        local = datetime.fromtimestamp(self.clock(), ET)
        for sweep, at in reversed(list(SWEEPS.items())):
            slot = datetime.combine(local.date(), at, ET)
            if slot <= local and (local - slot).total_seconds() <= LATE_LIMIT:
                return None if f"{local.date().isoformat()}:{sweep}" in (state.get("sweeps") or {}) else sweep
        return None

    def sweep(self, sweep: str) -> dict:
        """Run one sweep: every due check, the loops and the resources; one ping for what is new today."""
        now = self.clock()
        ctx = Ctx(self.engine, now, self.calendar, self.app, self.data)
        problems = run_checks(ctx, sweep) + self.loops() + self.failing(now) + self.resources.problems()
        day = ctx.day.isoformat()
        state = self._state()
        reported = set((state.get("reported") or {}).get(day) or [])
        # A ping that failed keeps its lines for the next sweep, even if the evidence (resource samples) is gone by then.
        seen = {name for name, _ in problems}
        problems += [(name, line) for name, line in state.pop("pending", []) if name not in seen]
        new = [(name, line) for name, line in problems if name not in reported]
        result = {"sweep": sweep, "at": now, "problems": [line for _, line in problems], "new": len(new), "ping": None}
        if new:
            title, body = message(new)
            result["ping"] = self.ping(title, body, loud=True)
            if result["ping"] == "sent":  # only the lines the ping named; the rest stay news for the next sweep
                state.setdefault("reported", {})[day] = sorted(reported | {name for name, _ in new[:MAX_LINES]})
                if new[MAX_LINES:]:
                    state["pending"] = [list(p) for p in new[MAX_LINES:]]  # resource lines may not recur: keep them
            else:
                state["pending"] = [list(p) for p in new]
        if sweep == "evening" and ctx.local.weekday() == 6:
            result["weekly"] = self.ping(*self.weekly(state, ctx.day), loud=False)
        state.setdefault("sweeps", {})[f"{day}:{sweep}"] = {"at": now, "problems": len(problems), "new": len(new),
                                                             "ping": result["ping"]}
        self._save(state)
        log.info("Job health %s sweep: %d problems, %d new, ping %s", sweep, len(problems), len(new), result["ping"])
        return result

    def weekly(self, state: dict, sunday: date) -> tuple[str, str]:
        monday = sunday - timedelta(days=6)
        sweeps = [v for k, v in (state.get("sweeps") or {}).items() if monday.isoformat() <= k[:10] <= sunday.isoformat()]
        names = sorted({n for d, ns in (state.get("reported") or {}).items()
                        if monday.isoformat() <= d <= sunday.isoformat() for n in ns})
        ran = len(sweeps) + 1  # tonight's
        if not names:
            return "✅ Background jobs: a clean week", f"{ran} checks of every job's output since Monday, nothing missing."
        return (f"Background jobs: {len(names)} problem{'s' * (len(names) != 1)} this week",
                f"{ran} checks since Monday. Reported: {', '.join(n.replace('_', ' ') for n in names[:10])}.")

    def ping(self, title: str, body: str, *, loud: bool) -> str:
        from app.engine import phone
        try:
            if self._send is not None:
                self._send(title, body)
            elif not phone.configured():
                return "off: phone pings are not set up"
            else:
                phone.send(title, body, kind=KIND, priority=4 if loud else 2, sound=loud, tags=("warning",) if loud else ("white_check_mark",))
            return "sent"
        except Exception as exc:  # noqa: BLE001 - recorded; the problem is reported again at the next sweep
            log.warning("job health ping failed (%s)", type(exc).__name__)
            return f"failed: {type(exc).__name__}"

    def tick(self) -> dict | None:
        now = self.clock()
        if now - self._sampled >= SAMPLE_SECONDS:
            self.resources.sample()
            self.note_failing(now)
            self._sampled = now
        sweep = self.due_sweep(self._state())
        return self.sweep(sweep) if sweep else None

    async def loop(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.tick)
            except Exception:  # noqa: BLE001 - the checker must outlive any one bad pass
                log.exception("Job health pass failed")
            await asyncio.sleep(LOOP_SECONDS)


def main() -> None:
    """Run today's due checks now and print them: no ping, no state (the deploy check)."""
    from app.database import engine
    from app.engine.chart_calendar import chart_calendar
    now = time.time()
    local = datetime.fromtimestamp(now, ET)
    sweep = "evening" if local.time() >= SWEEPS["evening"] else "morning"
    ctx = Ctx(engine, now, chart_calendar)
    ran = [c.name for c in CHECKS if c.active(ctx) and due(c, ctx, sweep)]
    print(f"{local:%Y-%m-%d %H:%M} ET, {sweep} checks switched on and due: {', '.join(ran) or 'none'}")
    if local.time() < SWEEPS["morning"]:
        print("(before 10:45 ET: today's morning outputs may not exist yet)")
    for _, line in run_checks(ctx, sweep):
        print(f"PROBLEM {line}")
    print("done")


if __name__ == "__main__":
    main()
