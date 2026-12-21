"""The desk's data health (GET /copilot/desk/health): one row per source behind the desk, read from what each source
already keeps. Closed hours say closed, not stale; unknown is never green; a hidden ticker's TradingView alert stays
silent; no Robinhood read is started. Owner-only, refused while the lab is off, served inside the minute request."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlmodel import Session

from app.engine import chatter, desk_health, desk_minute, desk_sparks, desk_ticks, robinhood_book, robinhood_fills, self_check
from app.models import DayJournalEntry
from app.routers import copilot_desk
from tests.test_copilot_desk import desk  # noqa: F401  (the desk app over the shared fixtures)
from tests.test_copilot_desk_feed import tv_alert
from tests.test_copilot_plans import T0, engine, quotes  # noqa: F401  (fixtures)
from tests.test_today import clock, marks  # noqa: F401  (fixtures)

NOW = (T0 + timedelta(minutes=289)).replace(tzinfo=UTC).timestamp()  # 14:49 New York, Wednesday Oct 21 (the clock fixture's)
OPEN = (T0 - timedelta(minutes=30)).replace(tzinfo=UTC).timestamp()  # 9:30


@pytest.fixture(autouse=True)
def no_kept_self_check(tmp_path, monkeypatch):
    """The open self-check's kept runs in a folder of the test's own: none unless a test writes one."""
    monkeypatch.setattr(self_check, "ROOT", tmp_path / "self_check")


@pytest.fixture
def regular(monkeypatch):
    """The regular session (9:30–16:00), whatever the calendar would say; ``phase["now"]`` moves it."""
    phase = {"now": "regular"}
    monkeypatch.setattr(desk_sparks, "_session", lambda now: (None, phase["now"], None,
                                                               (int(OPEN), int(OPEN + 390 * 60)) if phase["now"] != "weekend" else None))
    desk_ticks.clear()
    yield phase
    desk_ticks.clear()


def read(client):
    response = client.get("/copilot/desk/health")
    assert response.status_code == 200, response.text
    return response.json()


def by_id(body):
    return {row["id"]: row for row in body["sources"]}


def test_refused_while_the_lab_is_off(desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(copilot_desk.copilot, "settings", lambda: SimpleNamespace(enabled=False))
    assert desk.get("/copilot/desk/health").status_code == 503


def test_every_source_has_a_row_and_nothing_switched_on_is_never_green(desk, regular, monkeypatch):  # noqa: F811
    monkeypatch.setattr(desk_health, "gmail", lambda db, now: desk_health._row("gmail", "Fill emails", "off", "Real-time off", None, ""))
    body = read(desk)
    rows = by_id(body)
    assert list(rows) == ["robinhood", "prices", "chatter", "tradingview", "gmail", "pings", "radar", "budget", "self_check"]
    assert rows["self_check"]["state"] == "quiet"  # no run yet: never green
    assert rows["robinhood"]["state"] == "off"
    assert rows["prices"]["state"] == "unknown"  # in the session with no price read yet: unknown, not live
    assert rows["prices"]["line"] == "Waiting for the first price read"
    assert rows["radar"]["state"] == "off" and rows["budget"]["state"] == "off"
    assert all(r["state"] != "live" for r in body["sources"])
    assert body["overall"] == "unknown"


def test_phone_pings_are_down_when_app_notifications_have_no_phone_left(engine, monkeypatch):  # noqa: F811
    from app.engine import phone, web_push
    monkeypatch.setattr(phone, "transport", lambda: "web_push")
    with Session(engine) as db:
        row = desk_health.pings(db)
        assert (row["state"], row["line"]) == ("down", "No phone is signed up for pings") and "turn notifications on" in row["fix"]["text"]
        web_push._save(db, [{"endpoint": "https://push.example/1", "label": "iPhone", "categories": ["guards"]}])
        assert (desk_health.pings(db)["state"], desk_health.pings(db)["line"]) == ("live", "Live · iPhone")
        web_push.set_categories(db, "https://push.example/1", ["reviews"])  # his choice, not a fault
        assert desk_health.pings(db)["state"] == "off"
        monkeypatch.setattr(phone, "transport", lambda: "telegram")
        assert desk_health.pings(db)["state"] == "live"
        monkeypatch.setattr(phone, "transport", lambda: None)
        monkeypatch.delenv("POSITION_ALERTS_ENABLED", raising=False)
        assert desk_health.pings(db)["state"] == "off"
        monkeypatch.setenv("POSITION_ALERTS_ENABLED", "true")  # guards on with no way to send
        assert (desk_health.pings(db)["state"], desk_health.pings(db)["line"]) == ("down", "Phone pings are not set up on the server")


def test_closed_hours_say_closed_not_stale(desk, regular, monkeypatch):  # noqa: F811
    regular["now"] = "weekend"
    monkeypatch.setenv("CHATTER_WSB_SOURCE", "apewisdom")
    monkeypatch.delenv("TJ_DOT_TRIAL_ENABLED", raising=False)
    monkeypatch.setattr(chatter, "load", lambda name, root=None: {"ok_at": NOW - 3 * 86400, "error_at": None})
    monkeypatch.setattr(desk_ticks, "health", lambda: {"good": NOW - 3 * 86400, "failed": None, "asked": None, "reading": False})
    rows = by_id(read(desk))
    assert rows["prices"]["state"] == "closed"
    assert rows["chatter"]["state"] == "closed"
    assert rows["chatter"]["line"].startswith("Reads on market days")


def test_prices_live_then_stale_then_failing(desk, regular, monkeypatch):  # noqa: F811
    seen = {"good": NOW - 4, "failed": None, "asked": NOW - 2, "reading": False}
    monkeypatch.setattr(desk_ticks, "health", lambda: dict(seen))
    assert by_id(read(desk))["prices"]["state"] == "live"
    seen["good"] = NOW - 5 * 60
    row = by_id(read(desk))["prices"]
    assert row["state"] == "stale" and row["line"] == "Last price 14:44"
    seen["failed"] = NOW - 2
    row = by_id(read(desk))["prices"]
    assert row["state"] == "down" and row["line"] == "Quotes failing · last price 14:44"


def test_a_desk_just_opened_is_not_behind_before_its_first_price_read(regular, monkeypatch):
    # Yesterday's last price, and no desk has asked yet (it opened this second) or its read is under way: not stale.
    seen = {"good": NOW - 86400, "failed": None, "asked": None, "reading": False}
    monkeypatch.setattr(desk_ticks, "health", lambda: dict(seen))
    row = desk_health.prices(NOW, "regular")
    assert row["state"] == "unknown" and row["line"] == "Waiting for the first price read"
    seen.update(asked=NOW - 1, reading=True)
    assert desk_health.prices(NOW, "regular")["state"] == "unknown"
    seen.update(reading=False)  # asked, read done, still nothing new: now it is behind
    assert desk_health.prices(NOW, "regular")["state"] == "stale"


def test_desk_ticks_health_reports_reads_asks_and_flight():
    desk_ticks.clear()
    try:
        assert desk_ticks.health() == {"good": None, "failed": None, "asked": None, "reading": False}
        with desk_ticks._lock:
            desk_ticks._kept.update({"NVDA": (100.0, {"last": 1}), "MU": (130.0, None)})
            desk_ticks._issue = (120.0, "timeout")
            desk_ticks._wanted.update({"NVDA": 125.0, "MU": 131.0})
        assert desk_ticks.health() == {"good": 130.0, "failed": 120.0, "asked": 131.0, "reading": False}
    finally:
        desk_ticks.clear()


def test_the_router_reads_the_feed_without_starting_a_read(monkeypatch):
    calls = []

    class Feed:
        def snapshot(self, kick=True):
            calls.append(kick)
            return {"state": "signed_out"}, None

        def last_read_at(self):
            return NOW - 9 * 60

        def reading(self):
            return False

        def refresh(self, force=False):
            pytest.fail("the health read started a Robinhood read")

    monkeypatch.setattr(robinhood_book, "feed", Feed())
    monkeypatch.setattr(robinhood_fills, "mode", lambda: "shadow")
    monkeypatch.setattr(robinhood_fills.poller, "status", lambda: {"at": None, "state": "not run"})
    facts = copilot_desk._robinhood_health(NOW)
    assert calls == [False]
    assert facts["state"] == "signed_out" and facts["last_at"] == NOW - 9 * 60 and facts["reading"] is False
    assert facts["refresh_window"] == robinhood_book.STALE_REFRESHES * robinhood_book.ttl(NOW)
    assert facts["orders"] == {"mode": "shadow", "status": {"at": None, "state": "not run"}}


def rh(state="ok", last=NOW - 30, orders=None):
    return {"state": state, "last_at": last, "refresh_window": 180, "orders": orders or {"mode": "off", "status": {}}}


def test_robinhood_signed_out_says_its_last_read_and_the_sign_in_steps():
    row = desk_health.robinhood(NOW, rh("signed_out", NOW - 9 * 60))
    assert row["state"] == "down"
    assert row["line"] == "Last read 14:40, signed out"
    assert row["fix"]["kind"] == "text" and "sign-in" in row["fix"]["text"]
    assert "Positions" in row["affects"]
    assert desk_health.robinhood(NOW, rh("expired", None))["line"] == "No read yet, sign-in expired"
    assert desk_health.robinhood(NOW, rh("off", None))["state"] == "off"
    assert desk_health.robinhood(NOW, rh("loading", None))["state"] == "unknown"


def test_robinhood_live_stale_and_orders_behind():
    assert desk_health.robinhood(NOW, rh())["state"] == "live"
    assert desk_health.robinhood(NOW, rh(last=NOW - 10 * 60))["state"] == "stale"  # past three market-hours refreshes
    # The desk just opened (or came back) and its own read is under way: not knowing yet, never amber.
    row = desk_health.robinhood(NOW, rh(last=NOW - 10 * 60) | {"reading": True})
    assert row["state"] == "unknown" and row["line"] == "Reading now · last read 14:39"
    failed = {"mode": "shadow", "status": {"at": int(NOW - 60), "state": "read failed (timeout)"}}
    row = desk_health.robinhood(NOW, rh(orders=failed))
    assert row["state"] == "down" and row["line"] == "Positions live · orders: last read failed 14:48"
    behind = {"mode": "shadow", "status": {"at": int(NOW - 20 * 60), "state": "ok"}}
    row = desk_health.robinhood(NOW, rh(orders=behind))
    assert row["state"] == "stale" and row["line"] == "Positions live · orders last read 14:29"


def test_robinhood_feed_last_read_at_is_the_kept_snapshot():
    feed = robinhood_book.Feed(settings_fn=lambda: SimpleNamespace(enabled=False))
    assert feed.last_read_at() is None
    feed._snapshot = {"at": 123.0}
    assert feed.last_read_at() == 123.0


def test_chatter_live_stale_and_the_first_read_of_the_day(regular, monkeypatch):
    monkeypatch.setenv("CHATTER_WSB_SOURCE", "apewisdom")
    monkeypatch.delenv("TJ_DOT_TRIAL_ENABLED", raising=False)
    state = {"ok_at": NOW - 10 * 60, "error_at": None}
    monkeypatch.setattr(chatter, "load", lambda name, root=None: dict(state))
    regular_window = (int(OPEN), int(OPEN + 390 * 60))
    assert desk_health.chatter_row(NOW, regular_window)["state"] == "live"
    state["ok_at"] = NOW - 2 * 3600
    assert desk_health.chatter_row(NOW, regular_window)["state"] == "stale"
    state["error_at"] = NOW - 60
    assert desk_health.chatter_row(NOW, regular_window)["state"] == "down"
    # 6:05 on a market day, last read last night: its first read is due, not stale.
    early = datetime(2026, 10, 21, 10, 5, tzinfo=UTC).timestamp()
    state.update(ok_at=early - 10 * 3600, error_at=None)
    assert desk_health.chatter_row(early, regular_window)["state"] == "unknown"


def test_tradingview_today_is_live_none_today_is_quiet_and_a_hidden_ticker_stays_silent(desk, engine, regular):  # noqa: F811
    with Session(engine) as db:
        tv_alert(db, "NBIS", -60 * 24)  # yesterday
        db.commit()
    row = by_id(read(desk))["tradingview"]
    assert row["state"] == "quiet" and row["line"] == "No alerts today · last Tue 10:00"
    with Session(engine) as db:
        tv_alert(db, "APLD", 30)  # today 10:30, on a ticker he then stops following
        db.add(DayJournalEntry(operation_id="unfollow-apld", day=T0.date(), kind="follow", symbol="APLD", text="Not following"))
        db.commit()
    row = by_id(read(desk))["tradingview"]
    assert row["state"] == "quiet" and "APLD" not in row["line"] and "10:30" not in row["line"]
    with Session(engine) as db:
        tv_alert(db, "NBIS", 40)
        db.commit()
    row = by_id(read(desk))["tradingview"]
    assert row["state"] == "live" and row["line"] == "Last alert 10:40"


def test_gmail_disconnected_offers_the_existing_reconnect(monkeypatch):
    from app.engine import gmail_health
    monkeypatch.setattr(gmail_health, "gmail_health", lambda db: {"status": "down", "action": "reconnect_gmail", "message": "x",
                                                                  "last_notification_at": "2026-10-21T18:40:00+00:00"})
    row = desk_health.gmail(None, NOW)
    assert row["state"] == "down" and row["fix"] == {"kind": "gmail_reconnect"}
    assert row["line"] == "Gmail disconnected · last email 14:40"


def test_budget_left_low_and_spent(monkeypatch):
    from app.ai import copilot, copilot_spend
    monkeypatch.setattr(copilot, "settings", lambda: SimpleNamespace(enabled=True, backend="anthropic", daily_budget_usd=4.0))
    spent = {"usd": 1.6}
    monkeypatch.setattr(copilot_spend, "spent_today", lambda db=None: spent["usd"])
    row = desk_health.budget(None)
    assert row["state"] == "live" and row["line"] == "$2.40 left of $4.00 today"
    spent["usd"] = 3.7
    assert desk_health.budget(None)["state"] == "low"
    spent["usd"] = 4.2
    row = desk_health.budget(None)
    assert row["state"] == "down" and row["line"] == "Spent for today ($4.00)"


def test_radar_stale_in_the_session_and_closed_after(tmp_path, monkeypatch):
    from app.engine.radar_store import RadarStore
    path = tmp_path / "radar.sqlite"
    store = RadarStore(path)
    def add(minute, status="ok"):
        at = (T0 + timedelta(minutes=minute)).replace(tzinfo=UTC).isoformat()
        store.append_pass({"session_date": "2026-10-21", "started_at": at, "finished_at": at, "universe_version": "v",
                           "status": status, "symbols_requested": 1, "symbols_returned": 1, "unmatched": [],
                           "requests_used": 1, "error": None, "skip_reason": None})
    add(280)  # 14:40
    monkeypatch.setenv("RADAR_ENABLED", "true")
    monkeypatch.setenv("RADAR_STORE", str(path))
    window = (int(OPEN), int(OPEN + 390 * 60))
    row = desk_health.radar(NOW, "regular", window)
    assert row["state"] == "stale" and row["line"] == "Last pass 14:40"
    add(288)
    assert desk_health.radar(NOW, "regular", window)["state"] == "live"
    assert desk_health.radar(NOW, "post", window)["state"] == "closed"
    monkeypatch.setenv("RADAR_ENABLED", "false")
    assert desk_health.radar(NOW, "regular", window)["state"] == "off"


def test_a_failing_source_is_unknown_and_the_rest_stand(desk, regular, monkeypatch):  # noqa: F811
    def boom(db, now):
        raise RuntimeError("no")
    monkeypatch.setattr(desk_health, "tradingview", boom)
    rows = by_id(read(desk))
    assert rows["tradingview"]["state"] == "unknown"
    assert rows["robinhood"]["state"] == "off"


def test_chatter_is_off_where_its_reader_never_runs(monkeypatch):
    monkeypatch.setenv("CHATTER_WSB_SOURCE", "apewisdom")
    monkeypatch.setenv("TJ_DOT_TRIAL_ENABLED", "true")
    assert desk_health.chatter_row(NOW, (int(OPEN), int(OPEN + 390 * 60)))["state"] == "off"


def test_overall_is_the_worst_state():
    def r(state):
        return {"state": state}
    assert desk_health.overall([r("live"), r("closed"), r("off"), r("quiet")]) == "ok"
    assert desk_health.overall([r("live"), r("unknown")]) == "unknown"
    assert desk_health.overall([r("unknown"), r("stale")]) == "bad"
    assert desk_health.overall([r("low")]) == "bad"


def test_fixture_mode_is_invented_and_reads_nothing(desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(copilot_desk.copilot, "settings", lambda: SimpleNamespace(enabled=True, evidence="fixture"))
    monkeypatch.setattr(desk_health, "robinhood", lambda now, facts: pytest.fail("fixture mode read a source"))
    monkeypatch.setattr(copilot_desk, "_robinhood_health", lambda now: pytest.fail("fixture mode read the feed"))
    body = read(desk)
    assert body["overall"] == "bad"
    assert by_id(body)["robinhood"]["state"] == "down"


def test_the_minute_request_serves_it():
    assert desk_minute.allowed("/copilot/desk/health")
