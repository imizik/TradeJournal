"""The background-job health check (engine/job_health.py): each job's output looked for after its slot, one ping for
what is missing, never twice in a day, and every background job registered. No network."""

import asyncio
from datetime import date, datetime, time as dtime
import json
from pathlib import Path
from types import SimpleNamespace
import re

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app.engine import job_health
from app.engine.chart_math import ET
from app.engine.job_health import COVERAGE, BY_NAME, CHECKS, LOOPS, Ctx, JobHealth, Resources
from app.models import DeskAccountValue, DeskUseDay, EveningReview, JobRun, WeekReviewAuto

REPO = Path(__file__).resolve().parents[2]
WED, FRI, SAT, SUN = date(2026, 12, 2), date(2026, 12, 4), date(2026, 12, 5), date(2026, 12, 6)
THU_HOLIDAY_WEEK = (date(2026, 11, 26), date(2026, 11, 27))  # Thanksgiving week: Thursday closed


def at(day: date, hhmm: str) -> float:
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=ET).timestamp()


class Calendar:
    def __init__(self, closed=()):
        self.closed = set(closed)

    def hours(self, day):
        return {"status": "closed"} if day.weekday() >= 5 or day in self.closed else {"status": "open", "open": 570, "close": 960}


@pytest.fixture
def engine():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture(autouse=True)
def switches(monkeypatch):
    for check in ("PREMARKET_PREP_ENABLED", "PREMARKET_ARCHIVE_ENABLED", "RADAR_WHOLE_MARKET_ENABLED", "RADAR_ENABLED",
                  "SHADOW_BOOK_ENABLED", "MACRO_NEWS_ENABLED", "MACRO_DIGEST_PINGS", "COPILOT_ENABLED", "DAY_CALL_ENABLED",
                  "ROBINHOOD_READ_ENABLED", "DAY_REPLAY_ENABLED", "EVENING_REVIEW_PING_ENABLED", "WEEK_REVIEW_AUTO_ENABLED",
                  "SELF_CHECK_ENABLED", "JOB_HEALTH_ENABLED"):
        monkeypatch.delenv(check, raising=False)
    monkeypatch.setattr(job_health, "_timer_on", lambda timer: lambda ctx: False)
    # A full developer disk must not add an unrelated warning to a simulated sweep.
    monkeypatch.setattr(job_health, "shutil", SimpleNamespace(
        disk_usage=lambda path: SimpleNamespace(total=100, used=50, free=50)))


def test_disk_warning_at_the_configured_limit(monkeypatch):
    monkeypatch.setattr(job_health.shutil, "disk_usage", lambda path: SimpleNamespace(
        total=100, used=job_health.DISK_USED_PCT, free=100-job_health.DISK_USED_PCT))
    assert any(kind == "disk" for kind, _ in Resources(clock=Clock(1000.)).problems())


# --------------------------------------------------------------------------- every job is registered


def _main_jobs() -> set[str]:
    source = (REPO / "backend" / "app" / "main.py").read_text()
    starters = set(re.findall(r"def _maybe_(?:start|autostart)_(\w+)\(", source))
    tasks = re.search(r"background_tasks = \{(.*?)\n    \}", source, re.S)
    assert tasks, "app/main.py no longer lists its loops in app.state.background_tasks"
    return starters | set(re.findall(r'"(\w+)":', tasks.group(1)))


def _timers() -> set[str]:
    return {p.name for p in (REPO / "deploy" / "systemd").glob("*.timer")}


def test_every_background_job_and_timer_is_registered():
    missing = (_main_jobs() | _timers()) - set(COVERAGE)
    assert not missing, (
        f"New background job(s) {sorted(missing)}: add each to job_health.COVERAGE with the checks that prove it produced "
        "output (add a Check to CHECKS), or a reason it has none here.")


def test_every_started_loop_is_in_background_tasks_and_watched():
    source = (REPO / "backend" / "app" / "main.py").read_text()
    tasks = set(re.findall(r'"(\w+)":', re.search(r"background_tasks = \{(.*?)\n    \}", source, re.S).group(1)))
    starters = set(re.findall(r"def _maybe_start_(\w+)\(", source)) | {"first_pullback"}
    assert starters - {"job_health"} <= tasks, "a started loop missing from app.state.background_tasks is never watched"
    unwatched = {name for name in tasks if isinstance(COVERAGE[name], tuple) and LOOPS not in COVERAGE[name]}
    unwatched -= {"jo_morning"}  # deploy/alerts.py owns it
    assert not unwatched


def test_coverage_names_real_checks_and_every_check_is_used():
    used = {name for value in COVERAGE.values() if isinstance(value, tuple) for name in value}
    assert used - {LOOPS, job_health.PASSES} <= set(BY_NAME)
    watched = {name for name, value in COVERAGE.items() if isinstance(value, tuple) and job_health.PASSES in value}
    assert watched == set(job_health.PASS_ERRORS) | {"robinhood_fills"}
    assert set(BY_NAME) <= used
    for value in COVERAGE.values():
        assert value, "an empty coverage entry hides a job"
    assert len(BY_NAME) == len(CHECKS)
    assert all(c.sweep in job_health.SWEEPS and c.days in ("trading", "every", "week_end", "weekday") for c in CHECKS)


# --------------------------------------------------------------------------- the checks


def ctx(engine, day, hhmm, tmp_path, closed=(), app=None):
    return Ctx(engine, at(day, hhmm), Calendar(closed), app, tmp_path)


def lab(monkeypatch, on=True):
    from types import SimpleNamespace
    from app.ai import copilot
    monkeypatch.setattr(copilot, "settings", lambda: SimpleNamespace(enabled=on, evidence="fixture"))


def test_week_review_held_by_the_budget_is_a_problem(engine, tmp_path, monkeypatch):
    """The Dec 3 bug: 5 of 5 Friday reviews held, nothing noticed."""
    monkeypatch.setenv("WEEK_REVIEW_AUTO_ENABLED", "true")
    lab(monkeypatch)
    c = ctx(engine, FRI, "19:00", tmp_path)
    assert job_health.run_checks(c, "evening") == [("week_review", "Week review (Fri 16:45): never ran today (no row).")]
    with Session(engine) as db:
        db.add(WeekReviewAuto(week_start=date(2026, 11, 30), delivery="held", last_error="over the prep budget"))
        db.commit()
    assert job_health.run_checks(c, "evening") == [
        ("week_review", "Week review (Fri 16:45): was held by the ping budget, so it never reached the phone (over the prep budget).")]
    with Session(engine) as db:
        row = db.exec(job_health.select(WeekReviewAuto)).one()
        row.delivery = "skipped"  # no closed trade that week: nothing to say is fine
        db.add(row)
        db.commit()
    assert job_health.run_checks(c, "evening") == []


def test_week_review_runs_on_the_last_trading_day_only(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("WEEK_REVIEW_AUTO_ENABLED", "true")
    lab(monkeypatch)
    assert job_health.run_checks(ctx(engine, WED, "19:00", tmp_path), "evening") == []
    wed, fri = THU_HOLIDAY_WEEK[0] - (THU_HOLIDAY_WEEK[0] - date(2026, 11, 25)), THU_HOLIDAY_WEEK[1]
    thanksgiving = {THU_HOLIDAY_WEEK[0]}
    assert ctx(engine, fri, "19:00", tmp_path, closed=thanksgiving).week_end()
    assert not ctx(engine, wed, "19:00", tmp_path, closed=thanksgiving).week_end()
    assert ctx(engine, wed, "19:00", tmp_path, closed=thanksgiving | {fri}).week_end()


def test_trading_day_checks_skip_weekends_and_holidays(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("EVENING_REVIEW_PING_ENABLED", "true")
    assert job_health.run_checks(ctx(engine, SAT, "19:00", tmp_path), "evening") == []
    assert job_health.run_checks(ctx(engine, WED, "19:00", tmp_path, closed={WED}), "evening") == []
    assert [n for n, _ in job_health.run_checks(ctx(engine, WED, "19:00", tmp_path), "evening")] == ["evening_review"]
    with Session(engine) as db:
        db.add(EveningReview(day=WED, delivery="sent"))
        db.commit()
    assert job_health.run_checks(ctx(engine, WED, "19:00", tmp_path), "evening") == []


def test_a_switched_off_job_is_not_checked(engine, tmp_path):
    assert job_health.run_checks(ctx(engine, WED, "19:00", tmp_path), "evening") == []


def test_morning_sweep_does_not_judge_evening_outputs(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("EVENING_REVIEW_PING_ENABLED", "true")
    assert job_health.run_checks(ctx(engine, WED, "10:45", tmp_path), "morning") == []


def test_outside_scan_unavailable_checkpoints(engine, tmp_path, monkeypatch):
    """The Dec 3 bug: 71 of 71 checkpoints saved unavailable."""
    monkeypatch.setenv("RADAR_WHOLE_MARKET_ENABLED", "true")
    folder = tmp_path / "radar_outside_list" / WED.isoformat()
    folder.mkdir(parents=True)
    (folder / "0945.json").write_text(json.dumps({"status": "unavailable", "rows": []}))
    (folder / "1030.json").write_text(json.dumps({"status": "ok", "rows": []}))
    assert job_health.run_checks(ctx(engine, WED, "10:45", tmp_path), "morning") == [
        ("outside_scan_am", "Radar outside-list scan: checkpoints 09:45 unavailable.")]
    (folder / "0945.json").write_text(json.dumps({"status": "ok", "rows": []}))
    assert job_health.run_checks(ctx(engine, WED, "10:45", tmp_path), "morning") == []


def test_premarket_archive_accepts_the_delayed_record(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("PREMARKET_ARCHIVE_ENABLED", "true")
    assert [n for n, _ in job_health.run_checks(ctx(engine, WED, "10:45", tmp_path), "morning")] == ["premarket_archive"]
    (tmp_path / "premarket_archive" / "delayed").mkdir(parents=True)
    (tmp_path / "premarket_archive" / "delayed" / f"{WED}.json").write_text("{}")
    assert job_health.run_checks(ctx(engine, WED, "10:45", tmp_path), "morning") == []


def test_macro_digest_slot_states(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("MACRO_NEWS_ENABLED", "true")
    monkeypatch.setenv("MACRO_DIGEST_PINGS", "true")
    chatter = tmp_path / "chatter"
    chatter.mkdir()
    (chatter / "macro.json").write_text(json.dumps({"ok_at": at(WED, "10:30")}))

    def slots(**states):
        (chatter / "macro_digest.json").write_text(json.dumps({"slots": {f"{WED}:{k}": v for k, v in states.items()}}))
        return job_health.run_checks(ctx(engine, WED, "10:45", tmp_path), "morning")

    assert slots() == [("macro_digest_am", "Macro digest (08:15): never ran (no slot record).")]
    assert slots(am={"state": "sent"}) == []
    assert slots(am={"state": "skipped", "error": "No new story since the last digest, so nothing was sent."}) == []
    assert slots(am={"state": "skipped", "error": "The headlines were not read in the last 45 minutes, so nothing was sent."}) == [
        ("macro_digest_am", "Macro digest (08:15): ended skipped: The headlines were not read in the last 45 minutes, so nothing was sent.")]
    (chatter / "macro.json").write_text(json.dumps({"ok_at": at(WED, "06:00")}))
    assert [n for n, _ in slots(am={"state": "sent"})] == ["macro_news"]


def test_desk_value_line_saved_nothing_while_the_desk_was_open(engine, tmp_path, monkeypatch):
    """The Dec 3 bug: a missing grant, so every reading's insert failed quietly."""
    monkeypatch.setenv("ROBINHOOD_READ_ENABLED", "true")
    assert job_health.run_checks(ctx(engine, WED, "19:00", tmp_path), "evening") == []  # desk not opened: nothing owed
    with Session(engine) as db:
        db.add(DeskUseDay(day=WED, size="desk", piece="book", opens=1))
        db.commit()
    assert [n for n, _ in job_health.run_checks(ctx(engine, WED, "19:00", tmp_path), "evening")] == ["desk_value"]
    with Session(engine) as db:
        db.add(DeskAccountValue(day=WED.isoformat(), at=int(at(WED, "10:00")), masked="••8267", label="Roth", total_value=1.0))
        db.commit()
    assert job_health.run_checks(ctx(engine, WED, "19:00", tmp_path), "evening") == []


def test_futures_line_empty_is_a_problem(engine, tmp_path, monkeypatch):
    """The Dec 3 bug: the ES/NQ line was always empty."""
    monkeypatch.setenv("COPILOT_ENABLED", "true")
    monkeypatch.setenv("SELF_CHECK_ENABLED", "false")
    from app.engine import futures_line
    monkeypatch.setattr(futures_line, "rows", lambda now=None: {"rows": [{"symbol": "NQ"}]})
    assert job_health.run_checks(ctx(engine, WED, "10:45", tmp_path), "morning") == [
        ("futures_line", "Desk ES/NQ futures line: no ES quote read, so the desk's pre-market line is blank.")]
    monkeypatch.setattr(futures_line, "rows", lambda now=None: {"rows": [{"symbol": "ES"}, {"symbol": "NQ"}]})
    assert job_health.run_checks(ctx(engine, WED, "10:45", tmp_path), "morning") == []


def test_a_check_that_cannot_read_its_evidence_reports_it(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("COPILOT_ENABLED", "true")
    monkeypatch.setenv("SELF_CHECK_ENABLED", "false")
    from app.engine import futures_line

    def broken(now=None):
        raise RuntimeError("yfinance moved")

    monkeypatch.setattr(futures_line, "rows", broken)
    assert job_health.run_checks(ctx(engine, WED, "10:45", tmp_path), "morning") == [
        ("futures_line", "Desk ES/NQ futures line: could not be checked (RuntimeError).")]


def test_timer_job_must_have_succeeded_since_its_slot(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(job_health, "CHECKS", tuple(
        job_health.Check(c.name, c.label, c.sweep, c.days, (lambda ctx: True), c.verify) for c in CHECKS if c.name == "sync_pipeline"))
    c = ctx(engine, WED, "19:00", tmp_path)
    assert job_health.run_checks(c, "evening") == [
        ("sync_pipeline", "Sync Everything (17:00): no run since 17:00 ET (the timer fired nothing, or it was skipped behind another job).")]
    with Session(engine) as db:
        db.add(JobRun(job_type="full_pipeline", status="failed", error="Robinhood signed out\nmore", created_at=c.utc_since(dtime(17, 1))))
        db.commit()
    assert job_health.run_checks(c, "evening") == [
        ("sync_pipeline", "Sync Everything (17:00): no run succeeded since 17:00 ET; newest is failed: Robinhood signed out.")]
    with Session(engine) as db:
        db.add(JobRun(job_type="full_pipeline", status="succeeded", created_at=c.utc_since(dtime(17, 20))))
        db.commit()
    assert job_health.run_checks(c, "evening") == []


def test_fill_email_check_is_held_to_its_five_minute_pace_only_in_market_hours(engine, tmp_path):
    verify = BY_NAME["gmail_sync"].verify

    def ran(day, hhmm):
        with Session(engine) as db:
            db.add(JobRun(job_type="gmail_sync", status="succeeded", created_at=ctx(engine, day, "10:45", tmp_path).utc_since(hhmm)))
            db.commit()

    assert "30 minutes" in verify(ctx(engine, WED, "10:45", tmp_path))  # never ran
    ran(WED, dtime(9, 35))
    assert "30 minutes" in verify(ctx(engine, WED, "10:45", tmp_path))
    ran(WED, dtime(10, 40))
    assert verify(ctx(engine, WED, "10:45", tmp_path)) is None
    ran(SUN, dtime(8, 35))
    assert verify(ctx(engine, SUN, "10:45", tmp_path)) is None  # hourly on a weekend, one slot skipped
    assert "130 minutes" in verify(ctx(engine, SUN, "10:46", tmp_path))


# --------------------------------------------------------------------------- sweeps and the one ping


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


def health(engine, tmp_path, clock, sent, tasks=None, calendar=None):
    return JobHealth(engine, calendar or Calendar(), clock=clock, root=tmp_path / "job_health", data=tmp_path,
                     send=lambda title, body: sent.append((title, body)), tasks=lambda: tasks or {})


def test_one_ping_per_sweep_and_never_twice_a_day(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("EVENING_REVIEW_PING_ENABLED", "true")
    monkeypatch.setenv("DAY_REPLAY_ENABLED", "true")
    sent, clock = [], Clock(at(WED, "18:59"))
    job = health(engine, tmp_path, clock, sent)
    assert job.tick() is None and sent == []  # before the slot
    clock.now = at(WED, "19:00")
    result = job.tick()
    assert result["new"] == 2 and len(sent) == 1
    title, body = sent[0]
    assert title == "⚠️ 2 background jobs need a look"
    assert body.splitlines() == ["• Watch your day (16:20): never ran today (no row).",
                                 "• Evening review (16:30): never ran today (no row)."]
    clock.now = at(WED, "19:01")
    assert job.tick() is None and len(sent) == 1  # the sweep is done for today
    # A restart the same evening: the state file remembers the sweep and what was said.
    job2 = health(engine, tmp_path, clock, sent)
    assert job2.tick() is None
    assert job2.sweep("evening")["new"] == 0 and len(sent) == 1
    # The next day the same problems are news again.
    clock.now = at(date(2026, 12, 3), "19:00")
    assert job2.tick()["new"] == 2 and len(sent) == 2


def test_a_clean_sweep_is_silent_and_a_missed_one_runs_late_up_to_four_hours(engine, tmp_path):
    sent, clock = [], Clock(at(WED, "13:00"))
    job = health(engine, tmp_path, clock, sent)
    assert job.tick()["sweep"] == "morning" and sent == []
    clock.now = at(date(2026, 12, 3), "14:46")  # 4 h 1 min after 10:45: too late, skipped
    assert job.tick() is None


class DeadTask:
    def done(self):
        return True

    def cancelled(self):
        return False

    def exception(self):
        return ValueError("boom")


def test_failed_ping_is_tried_again_next_sweep(engine, tmp_path):
    clock = Clock(at(WED, "10:45"))

    def fail(title, body):
        raise OSError("telegram down")

    job = JobHealth(engine, Calendar(), clock=clock, root=tmp_path / "job_health", data=tmp_path, send=fail,
                    tasks=lambda: {"radar": DeadTask()})
    assert job.tick()["ping"] == "failed: OSError"
    sent = []
    job._send = lambda title, body: sent.append(body)
    clock.now = at(WED, "19:00")
    assert job.tick()["ping"] == "sent"
    assert sent == ["• Radar loop stopped (ValueError: boom); restart the API."]


def test_a_stopped_loop_is_reported(engine, tmp_path):
    async def boom():
        raise ValueError("store path vanished")

    async def forever():
        await asyncio.sleep(3600)

    async def run():
        dead, alive = asyncio.create_task(boom()), asyncio.create_task(forever())
        await asyncio.sleep(0)
        sent = []
        job = health(engine, tmp_path, Clock(at(WED, "10:45")), sent, tasks={"shadow_book": dead, "radar": alive, "chatter": None})
        found = job.loops()
        alive.cancel()
        return found

    assert asyncio.run(run()) == [("loop:shadow_book", "Shadow book loop stopped (ValueError: store path vanished); restart the API.")]


def test_sunday_evening_sends_the_weekly_summary(engine, tmp_path):
    sent, clock = [], Clock(at(SUN, "19:00"))
    job = health(engine, tmp_path, clock, sent)
    job._save({"sweeps": {f"{WED}:morning": {}, f"{WED}:evening": {}}, "reported": {WED.isoformat(): ["evening_review"]}})
    result = job.tick()
    assert result["weekly"] == "sent"
    assert sent == [("Background jobs: 1 problem this week", "3 checks since Monday. Reported: evening review.")]


def test_resources_flag_a_hot_api_and_low_memory(monkeypatch):
    r = Resources(clock=lambda: 0)
    r.samples = [{"at": i, "busy": 30, "api": 95, "mem_free": 40 if i else 6} for i in range(8)]
    monkeypatch.setattr(job_health.shutil, "disk_usage", lambda path: type("U", (), {"total": 100, "used": 50, "free": 50})())
    names = [n for n, _ in r.problems()]
    assert names == ["api_cpu", "memory"]
    assert r.samples == []  # each sweep judges only the samples since the last one
    r.samples = [{"at": 1, "busy": 99, "api": 99, "mem_free": 50}] * 3  # too few to judge an average
    assert r.problems() == []


def test_resources_sample_reads_proc():
    clock = Clock(1000.0)
    r = Resources(clock=clock)
    r.sample()
    clock.now = 1300.0
    r.sample()
    if Path("/proc/stat").exists():
        assert len(r.samples) == 1 and r.samples[0]["mem_free"] > 0 and "api" in r.samples[0]


def test_shadow_trader_judged_nothing_while_radar_flagged_events(engine, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app.models import ShadowBookDecision
    monkeypatch.setenv("RADAR_ENABLED", "true")
    monkeypatch.setenv("SHADOW_BOOK_ENABLED", "true")
    store = SimpleNamespace(passes=lambda day: [{"status": "ok"}], events=lambda day: [{"event_id": "e1"}, {"event_id": "e2"}])
    app = SimpleNamespace(state=SimpleNamespace(radar=SimpleNamespace(store=store)))
    c = Ctx(engine, at(WED, "19:00"), Calendar(), app, tmp_path)
    assert job_health.run_checks(c, "evening") == [
        ("shadow_book", "Shadow trader: Radar flagged 2 events today and the shadow trader judged none.")]
    with Session(engine) as db:
        db.add(ShadowBookDecision(radar_event_id="e1", session_date=WED, event_json="{}", status="error", reason="API 529."))
        db.add(ShadowBookDecision(radar_event_id="e2", session_date=WED, event_json="{}", status="filtered"))
        db.commit()
    assert job_health.run_checks(c, "evening") == [
        ("shadow_book", "Shadow trader: all 1 of today's turns errored (API 529).")]


def test_prep_and_week_review_are_dormant_while_the_lab_is_off(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("WEEK_REVIEW_AUTO_ENABLED", "true")
    monkeypatch.setenv("PREMARKET_PREP_ENABLED", "true")
    lab(monkeypatch, on=False)
    assert job_health.run_checks(ctx(engine, FRI, "19:00", tmp_path), "evening") == []
    lab(monkeypatch, on=True)
    assert [n for n, _ in job_health.run_checks(ctx(engine, FRI, "19:00", tmp_path), "evening")] == ["premarket_prep", "week_review"]


def test_outside_scan_skips_checkpoints_after_an_early_close(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("RADAR_WHOLE_MARKET_ENABLED", "true")

    class EarlyClose(Calendar):
        def hours(self, day):
            return {"status": "open", "open": 570, "close": 780}  # 13:00

    folder = tmp_path / "radar_outside_list" / WED.isoformat()
    folder.mkdir(parents=True)
    (folder / "1200.json").write_text(json.dumps({"status": "ok", "rows": []}))
    c = Ctx(engine, at(WED, "19:00"), EarlyClose(), None, tmp_path)
    assert [n for n, _ in job_health.run_checks(c, "evening") if n == "outside_scan_pm"] == []


def test_only_problems_named_in_the_ping_count_as_reported(engine, tmp_path):
    sent = []
    tasks = {f"loop{i:02d}": DeadTask() for i in range(job_health.MAX_LINES + 1)}
    clock = Clock(at(WED, "10:45"))
    job = health(engine, tmp_path, clock, sent, tasks=tasks)
    job.tick()
    assert sent[0][1].endswith("…and 1 more.")
    clock.now = at(WED, "19:00")
    job.tick()
    assert len(sent) == 2 and sent[1][1].splitlines() == [f"• Loop{job_health.MAX_LINES:02d} loop stopped (ValueError: boom); restart the API."]


def test_a_failed_resource_ping_is_kept_for_the_next_sweep(engine, tmp_path):
    clock = Clock(at(WED, "10:45"))

    def fail(title, body):
        raise OSError("telegram down")

    job = JobHealth(engine, Calendar(), clock=clock, root=tmp_path / "job_health", data=tmp_path, send=fail, tasks=dict)
    job.resources.samples = [{"at": i, "busy": 10, "api": 90, "mem_free": 50} for i in range(8)]
    assert job.tick()["ping"] == "failed: OSError"
    sent = []
    job._send = lambda title, body: sent.append(body)
    clock.now = at(WED, "19:00")  # the CPU has calmed down by now: no fresh samples
    job.tick()
    assert len(sent) == 1 and "API process: 90% of a CPU core" in sent[0]


def test_overflow_resource_lines_are_kept_after_a_full_ping(engine, tmp_path):
    sent = []
    tasks = {f"loop{i:02d}": DeadTask() for i in range(job_health.MAX_LINES)}
    clock = Clock(at(WED, "10:45"))
    job = health(engine, tmp_path, clock, sent, tasks=tasks)
    job.resources.samples = [{"at": i, "busy": 10, "api": 90, "mem_free": 50} for i in range(8)]
    job.tick()
    assert "API process" not in sent[0][1]
    clock.now = at(WED, "19:00")
    job.tick()
    assert len(sent) == 2 and "API process: 90% of a CPU core" in sent[1][1]


def test_command_line_reads_the_radar_store_file(engine, tmp_path, monkeypatch):
    from app.engine.radar_store import RadarStore
    path = tmp_path / "radar.sqlite3"
    store = RadarStore(path)
    store.append_pass({"session_date": WED.isoformat(), "started_at": "x", "finished_at": "x", "universe_version": "v",
                       "status": "ok", "symbols_requested": 1, "symbols_returned": 1, "unmatched": [], "requests_used": 1,
                       "error": None, "skip_reason": None})
    monkeypatch.setenv("RADAR_ENABLED", "true")
    monkeypatch.setenv("RADAR_STORE", str(path))
    assert job_health.run_checks(Ctx(engine, at(WED, "10:45"), Calendar(), None, tmp_path), "morning") == []


def test_options_snapshot_that_read_nothing_is_a_problem(engine, tmp_path, monkeypatch):
    from app.models import OptionSnapshotDay
    monkeypatch.setattr(job_health, "CHECKS", tuple(
        job_health.Check(c.name, c.label, c.sweep, c.days, (lambda ctx: True), c.verify) for c in CHECKS if c.name == "options_snapshot"))
    c = ctx(engine, WED, "19:00", tmp_path)
    with Session(engine) as db:
        db.add(OptionSnapshotDay(session_date=WED, underlying="SPY", status="partial", expirations=8, recorded=0))
        db.add(OptionSnapshotDay(session_date=WED, underlying="QQQ", status="partial", expirations=8, recorded=6))
        db.commit()
    assert job_health.run_checks(c, "evening") == [("options_snapshot", "Options snapshot (16:20): nothing recorded for SPY.")]


def test_self_check_is_expected_only_on_live_evidence(engine, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app.ai import copilot
    from app.engine import futures_line
    monkeypatch.setattr(futures_line, "rows", lambda now=None: {"rows": [{"symbol": "ES"}, {"symbol": "NQ"}]})
    monkeypatch.setenv("COPILOT_ENABLED", "true")
    monkeypatch.setattr(copilot, "settings", lambda: SimpleNamespace(enabled=True, evidence="fixture"))
    assert job_health.run_checks(ctx(engine, WED, "10:45", tmp_path), "morning") == []
    monkeypatch.setattr(copilot, "settings", lambda: SimpleNamespace(enabled=True, evidence="live"))
    assert [n for n, _ in job_health.run_checks(ctx(engine, WED, "10:45", tmp_path), "morning")] == ["self_check"]
    # A green run sends no ping since Dec 14, 2026 (self_check.QUIET): that counts as delivered.
    c = ctx(engine, WED, "10:45", tmp_path)
    (c.data / "self_check").mkdir(parents=True, exist_ok=True)
    from app.engine import self_check
    (c.data / "self_check" / f"{WED.isoformat()}.json").write_text(json.dumps({"day": WED.isoformat(), "ping": self_check.QUIET}))
    assert job_health.run_checks(c, "morning") == []


def test_a_later_configured_slot_is_not_owed_yet(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("EVENING_REVIEW_PING_ENABLED", "true")
    monkeypatch.setenv("EVENING_REVIEW_PING_AT", "18:30")
    assert job_health.run_checks(ctx(engine, WED, "19:00", tmp_path), "evening") == []
    monkeypatch.setenv("EVENING_REVIEW_PING_AT", "17:00")
    assert [n for n, _ in job_health.run_checks(ctx(engine, WED, "19:00", tmp_path), "evening")] == ["evening_review"]


def _beat(path, now, state="recording", updated_ago=5, wrote_ago=5):
    path.write_text(json.dumps({"state": state, "updated_ms": int((now - updated_ago) * 1000),
                                "last_write_ms": None if wrote_ago is None else int((now - wrote_ago) * 1000)}))


@pytest.fixture
def depth(tmp_path, monkeypatch):
    """Only the depth check, its unit enabled and long since started, its heartbeat in a temporary file."""
    monkeypatch.setattr(job_health, "_timer_on", lambda unit: lambda ctx: unit == job_health.DEPTH_UNIT)
    monkeypatch.setattr(job_health, "_unit_age", lambda unit: 6 * 3600.0)
    monkeypatch.setattr(job_health, "CHECKS", tuple(c for c in CHECKS if c.name == "depth_recorder"))
    beat = tmp_path / "heartbeat.json"
    monkeypatch.setattr(job_health, "DEPTH_HEARTBEAT", beat)
    return beat


LABEL = "Level 2 depth recorder: "


def _depth_problems(c, sweep="morning"):
    return [line for _, line in job_health.run_checks(c, sweep)]


def test_depth_recorder_that_runs_but_writes_nothing_is_a_problem(engine, tmp_path, depth):
    """The Dec 10 bug: a month of refused connections, the service "active", every upload "succeeded" with nothing."""
    c = ctx(engine, WED, "10:45", tmp_path)
    assert _depth_problems(c) == [LABEL + "is switched on but publishes no heartbeat (it is stopped, or runs a build from before this check)."]
    _beat(depth, c.now)
    assert _depth_problems(c) == []
    _beat(depth, c.now, state="reconnecting in 300s", wrote_ago=None)
    assert _depth_problems(c) == [LABEL + "has written nothing since it started (state: reconnecting in 300s)."]
    _beat(depth, c.now, state="paused: disk space low", wrote_ago=3 * 3600)  # still receiving, writing nothing
    assert _depth_problems(c) == [LABEL + "has written nothing since Dec 2 07:45 ET (state: paused: disk space low)."]
    _beat(depth, c.now, updated_ago=3600)
    assert _depth_problems(c) == [LABEL + "its heartbeat is stale (state: recording)."]
    depth.write_text("not json")
    assert _depth_problems(c)[0].startswith(LABEL + "is switched on but publishes no heartbeat")
    assert _depth_problems(ctx(engine, SAT, "10:45", tmp_path)) == []  # no session, nothing owed


def test_depth_recorder_is_judged_against_the_session_not_the_clock(engine, tmp_path, depth, monkeypatch):
    evening = ctx(engine, WED, "19:00", tmp_path)
    _beat(depth, evening.now, wrote_ago=3 * 3600 + 60)  # wrote until 15:59, quiet after the close: fine at 19:00
    assert _depth_problems(evening, "evening") == []
    late = ctx(engine, WED, "21:10", tmp_path)  # the 19:00 sweep caught up after a restart, the recorder idle since 20:00
    _beat(depth, late.now, state="idle until 2026-12-03T04:00:00-05:00", wrote_ago=70 * 60)
    assert _depth_problems(late, "evening") == []
    _beat(depth, evening.now, wrote_ago=6 * 3600)  # stopped writing at 13:00, three hours before the close
    assert _depth_problems(evening, "evening") == [LABEL + "has written nothing since Dec 2 13:00 ET (state: recording)."]

    class Half(Calendar):
        def hours(self, day):
            return {"status": "open", "open": 570, "close": 780}  # a 13:00 close
    early = Ctx(engine, at(FRI, "19:00"), Half(), None, tmp_path)
    _beat(depth, early.now, wrote_ago=6 * 3600 + 120)  # wrote until 12:58
    assert _depth_problems(early, "evening") == []
    _beat(depth, late.now, state="idle until 2026-12-03T04:00:00-05:00", wrote_ago=None)
    monkeypatch.setattr(job_health, "_unit_age", lambda unit: 40 * 60.0)  # restarted at 20:30, after the close
    assert _depth_problems(late, "evening") == []
    monkeypatch.setattr(job_health, "_unit_age", lambda unit: 6 * 3600.0)  # up since 15:10 and never wrote: a real miss
    assert _depth_problems(late, "evening")[0].startswith(LABEL + "has written nothing since it started")
    before = ctx(engine, WED, "09:40", tmp_path)  # a sweep caught up before the open has owed nothing yet
    _beat(depth, before.now, wrote_ago=None)
    assert _depth_problems(before) == []


def test_depth_recorder_just_started_is_not_judged_yet(engine, tmp_path, depth, monkeypatch):
    c = ctx(engine, WED, "10:45", tmp_path)
    monkeypatch.setattr(job_health, "_unit_age", lambda unit: 120.0)  # a deploy restarted it two minutes ago
    assert _depth_problems(c) == []  # no file yet, or connecting: not an alert, and today's one alert is not spent
    monkeypatch.setattr(job_health, "_unit_age", lambda unit: 0.0)  # still activating
    assert _depth_problems(c) == []
    monkeypatch.setattr(job_health, "_unit_age", lambda unit: 16 * 60.0)
    assert _depth_problems(c)[0].startswith(LABEL + "is switched on but publishes no heartbeat")
    monkeypatch.setattr(job_health, "_unit_age", lambda unit: None)  # systemd cannot say: judged as usual
    assert _depth_problems(c)[0].startswith(LABEL + "is switched on but publishes no heartbeat")


def test_depth_recorder_check_is_off_while_the_unit_is_not_enabled(engine, tmp_path, depth, monkeypatch):
    monkeypatch.setattr(job_health, "_timer_on", lambda unit: lambda ctx: False)
    assert _depth_problems(ctx(engine, WED, "10:45", tmp_path)) == []


def test_fills_poller_states_that_mean_no_fills_are_being_read(monkeypatch):
    from app.engine import robinhood_fills
    now = at(WED, "11:00")
    problem = job_health._fills_problem
    assert problem({"state": "ok", "at": now - 60, "complete": True}, now) is None
    assert problem({"state": "off"}, now) is None
    assert problem({"state": "read failed (timeout)", "at": now}, now) == "read failed (timeout)"
    assert problem({"state": "not run", "at": None}, now) == "no pass has completed"
    assert problem({"state": "ok", "at": now - 46 * 60, "complete": True}, now) == "no pass since 10:14 ET"
    assert problem({"state": "ok", "at": now - 60, "complete": False}, now) is None  # the page limit, not a failure
    monkeypatch.setattr(robinhood_fills, "feed_on", lambda: True)
    assert problem({"state": "feed off or signed out", "at": now}, now) == "signed out of Robinhood"
    monkeypatch.setattr(robinhood_fills, "feed_on", lambda: False)
    assert problem({"state": "feed off or signed out", "at": now}, now) is None  # the feed is switched off on purpose


def test_a_loop_that_is_alive_but_keeps_failing_is_reported_after_fifteen_minutes(engine, tmp_path):
    from types import SimpleNamespace
    clock = {"t": at(WED, "09:00")}
    companion = SimpleNamespace(last_error=None)
    fills = {"state": "ok", "at": clock["t"]}
    app = SimpleNamespace(state=SimpleNamespace(position_companion=companion, paper_runner=SimpleNamespace(last_error=None),
                                                robinhood_fills=SimpleNamespace(status=lambda: dict(fills)), background_tasks={}))
    health = JobHealth(engine, Calendar(), app=app, clock=lambda: clock["t"], root=tmp_path / "h", data=tmp_path, send=lambda *a: None)
    assert health.failing(clock["t"]) == []
    companion.last_error = "Position companion pass failed"
    health.note_failing(clock["t"])
    clock["t"] += 10 * 60
    assert health.failing(clock["t"]) == []  # one failed pass, or ten minutes of them, is not yet a dead job
    clock["t"] += 5 * 60
    assert health.failing(clock["t"]) == [("failing:position_companion",
                                           "Position companion loop is running but was failing at every check since 09:00 ET (Position companion pass failed).")]
    companion.last_error = None  # a good pass clears it, and a later failure starts the clock again
    assert health.failing(clock["t"]) == []
    companion.last_error = "Position companion pass failed"
    assert health.failing(clock["t"] + 60) == []
    companion.last_error = None
    fills.update(state="read failed (timeout)")
    health.note_failing(clock["t"])
    assert health.failing(clock["t"] + 16 * 60) == [("failing:robinhood_fills",
                                                     "Robinhood fills loop is running but was failing at every check since 09:15 ET (read failed (timeout)).")]
    fills.update(state="ok", at=clock["t"], complete=True)  # the poller hung: an old good pass and nothing since
    health.note_failing(clock["t"] + 46 * 60)
    assert [name for name, _ in health.failing(clock["t"] + 62 * 60)] == ["failing:robinhood_fills"]
    fills.update(state="off")
    assert health.failing(clock["t"] + 62 * 60) == []


def test_a_loop_whose_task_ended_is_the_loop_check_s_finding_not_a_failing_pass(engine, tmp_path):
    from types import SimpleNamespace
    now = at(WED, "09:00")
    ended = SimpleNamespace(done=lambda: True, cancelled=lambda: False, exception=lambda: RuntimeError("boom"))
    app = SimpleNamespace(state=SimpleNamespace(position_companion=SimpleNamespace(last_error="Position companion pass failed"),
                                                background_tasks={"position_companion": ended}))
    health = JobHealth(engine, Calendar(), app=app, clock=lambda: now, root=tmp_path / "h", data=tmp_path, send=lambda *a: None)
    health.note_failing(now)
    assert health.failing(now + 20 * 60) == []
    assert [name for name, _ in health.loops()] == ["loop:position_companion"]


def test_unit_age_reads_a_starting_unit_as_young_but_not_one_systemd_keeps_restarting(monkeypatch):
    from types import SimpleNamespace
    shown = {}
    monkeypatch.setattr(job_health.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="\n".join(f"{k}={v}" for k, v in shown.items())))
    monkeypatch.setattr(job_health.time, "clock_gettime", lambda clock: 1000.0)
    shown.update(ActiveState="active", SubState="running", NRestarts="0", ActiveEnterTimestampMonotonic=str(400 * 10**6))
    assert job_health._unit_age("x.service") == 600.0
    shown.update(ActiveState="activating", SubState="start-pre", ActiveEnterTimestampMonotonic="0")
    assert job_health._unit_age("x.service") == 0.0  # a first start, on its way up
    shown.update(SubState="auto-restart")
    assert job_health._unit_age("x.service") is None  # a restart loop is not a start-up
    shown.update(SubState="start-pre", NRestarts="7")
    assert job_health._unit_age("x.service") is None
    shown.update(ActiveState="failed", SubState="failed", NRestarts="0")
    assert job_health._unit_age("x.service") is None
