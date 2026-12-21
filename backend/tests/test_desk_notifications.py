"""The bell's list (GET /copilot/desk/notifications): every ping sent to the phone in the last week, newest first, with
its chip; held pings and tickers he does not follow stay out. Read-only, refused while the lab is off. No network."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from sqlmodel import Session

from app.models import PhonePing
from app.routers import copilot_desk, today
from tests.test_browser_access import boundary, signin  # noqa: F401  (the shared access fixture)
from tests.test_copilot_desk import desk  # noqa: F401  (the desk app over the shared fixtures)
from tests.test_copilot_plans import engine, quotes  # noqa: F401  (fixtures)
from tests.test_today import clock, marks  # noqa: F401  (fixtures)


def ping(db, kind, minutes_ago, decision="sent", symbol="SNDK", **more):
    at = datetime.fromtimestamp(today._now(), UTC).replace(tzinfo=None) - timedelta(minutes=minutes_ago)
    db.add(PhonePing(sender="position_alerts", source_id=f"{kind}-{minutes_ago}", kind=kind, rank=0, symbol=symbol, decision=decision,
                     title=f"{symbol} {kind}", body="Cut it.", decided_at=at, **more))


def test_every_sent_ping_of_the_week_newest_first_with_its_chip(desk, engine, clock):  # noqa: F811
    with Session(engine) as db:
        ping(db, "deep_red", 5, then="closed", then_minutes=3)
        ping(db, "week_review", 60, symbol=None)
        ping(db, "radar_event", 24 * 60, symbol="MU")
        ping(db, "giveback", 10, decision="suppressed")  # held: never reached the phone
        ping(db, "hold_hour", 8 * 24 * 60)  # over a week old
        db.commit()
    response = desk.get("/copilot/desk/notifications")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [(r["kind"], r["group"]) for r in body["rows"]] == [("deep_red", "guards"), ("week_review", "reviews"), ("radar_event", "other")]
    first = body["rows"][0]
    assert (first["title"], first["body"], first["then"], first["then_minutes"], first["kind_label"]) == ("SNDK deep_red", "Cut it.", "closed", 3, "deep-red")
    assert body["truncated"] is False and body["days"] == 7 and body["day"]


def test_groups():
    assert copilot_desk.notification_group("size_guard") == "guards"
    assert copilot_desk.notification_group("day_call") == "reviews"
    assert copilot_desk.notification_group("research") == "other"


def test_refused_while_the_lab_is_off(desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(copilot_desk.copilot, "settings", lambda: SimpleNamespace(enabled=False))
    assert desk.get("/copilot/desk/notifications").status_code == 503
