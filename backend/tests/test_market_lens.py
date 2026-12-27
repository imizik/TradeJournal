"""Invented prices only. No broker, database or real clock dependency."""

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.access_manifest import DOMAIN_ROUTES
from app.engine import access, market_lens as m
from app.routers import market_context


def at(hour, minute, day=14):
    return datetime(2026, 12, day, hour, minute, tzinfo=m.ET)


def tape(k=12):
    return {
        symbol: [[100 + i, 102 + i, 99 + i, 101 + i, 1000] for i in range(k)]
        for symbol in m.SYMBOLS
    }


@pytest.fixture
def book(monkeypatch):
    calls = []
    monkeypatch.setattr(m.alpaca, "alpaca_configured", lambda: True)
    monkeypatch.setattr(
        m.chart_calendar,
        "hours",
        lambda d: {"open": 570, "close": 780 if d.day == 24 else 960},
    )
    monkeypatch.setattr(m.time, "monotonic", iter(range(1000, 90000, 100)).__next__)
    monkeypatch.setattr(m, "fetch", lambda d, k: calls.append((d, k)) or tape(k))
    return m.Lens(), calls


def warm(lens, now):
    for _ in range(7):
        state = lens.read(now)
    return state


def test_checkpoint_cache_and_rolling_history(book):
    lens, calls = book
    assert lens.read(at(9, 20))["state"] == "waiting"
    assert not calls
    assert lens.read(at(9, 30))["state"] == "loading"
    assert len(calls) == m.WARM_PER_READ
    assert warm(lens, at(9, 45))["state"] == "waiting"
    assert len(calls) == 20 and max(d for d, _ in calls) < at(9, 45).date()
    first = lens.read(at(9, 46))
    assert set(first["panels"]) == {3}
    assert first["reads"][3]["requested"] == at(9, 46).isoformat()
    assert len(first["bars"]["NVDA"]) == 3
    assert lens.read(at(10, 0))["panels"] == first["panels"]
    assert len(calls) == 21
    second = lens.read(at(10, 1))
    assert set(second["panels"]) == {3, 6}
    assert second["panels"][3] == first["panels"][3]
    assert set(lens.read(at(10, 31))["panels"]) == {3, 6, 12}
    assert lens.read(at(11, 30))["state"] == "expired"
    assert len(calls) == 23
    tomorrow = lens.read(at(9, 33, 15))
    assert tomorrow["state"] == "waiting" and not tomorrow["panels"]
    assert not tomorrow["reads"]
    assert len(calls) == 24


def test_later_corrections_change_new_inputs_but_never_rewrite_an_earlier_read(book, monkeypatch):
    lens, calls = book
    warm(lens, at(9, 40))
    original = tape(3)
    original.pop("AMD")
    corrected = tape(6)
    corrected["NVDA"][2] = [102, 107, 101, 106.125, 3000]
    final = tape(12)
    final["NVDA"][5] = [105, 108, 104, 107.5, 9000]
    queued = iter([original, corrected, final])
    monkeypatch.setattr(m, "fetch", lambda d, k: calls.append((d, k)) or next(queued))
    history = list(lens.history.values())
    first = lens.read(at(9, 46))
    second = lens.read(at(10, 1))
    third = lens.read(at(10, 31))
    assert len(calls) == 23
    assert set(first["reads"]) == {3} and set(second["reads"]) == {3, 6}
    assert first["panels"][3] == second["panels"][3] == third["panels"][3]
    assert first["reads"][3] == second["reads"][3] == third["reads"][3]
    assert second["panels"][3] != m.predict(corrected, history, 3)
    assert second["reads"][3]["prices"]["NVDA"] == 103
    assert second["bars"]["NVDA"][2][3] == 106.125
    assert "AMD" not in second["panels"][3] and "AMD" in second["panels"][6]
    assert "AMD" not in second["reads"][3]["prices"]
    assert second["panels"][6] == third["panels"][6] == m.predict(corrected, history, 6)
    assert third["reads"][6]["prices"]["NVDA"] == 106
    assert third["panels"][12] == m.predict(final, history, 12)
    assert third["bars"]["NVDA"][5][3] == 107.5
    assert third["reads"][12]["requested"] == at(10, 31).isoformat()


def test_failed_bundle_cannot_publish_an_earlier_read_or_backdate_a_review(book, monkeypatch):
    lens, _ = book
    warm(lens, at(9, 40))
    broken = tape(12)
    broken["SPY"].pop()
    monkeypatch.setattr(m, "fetch", lambda *_: broken)
    failed = lens.read(at(10, 31))
    assert failed["state"] == "unavailable"
    assert not lens.panels and not lens.reads and not lens.tape
    monkeypatch.setattr(m, "fetch", lambda *_: tape(12))
    read = lens.read(at(11, 45))
    assert set(read["reads"]) == {3, 6, 12}
    assert {x["requested"] for x in read["reads"].values()} == {at(11, 45).isoformat()}
    assert lens.read(at(12, 0))["reads"] == read["reads"]
    cold = warm(m.Lens(), at(12, 0))
    assert cold["reads"][3]["requested"] == at(12, 0).isoformat()


def test_sip_refusal_never_labels_an_older_hour_as_new(book, monkeypatch):
    lens, calls = book
    warm(lens, at(9, 40))

    def refused(d, k):
        raise m.Refused("SIP refused")

    monkeypatch.setattr(m, "fetch", refused)
    state = lens.read(at(9, 46))
    assert state["state"] == "waiting" and state["delayed"] and not state["bars"]
    monkeypatch.setattr(m, "fetch", lambda d, k: tape(k))
    for (h, minute), last in [
        ((10, 0), 0),
        ((10, 1), 3),
        ((10, 15), 3),
        ((10, 16), 6),
        ((10, 46), 12),
    ]:
        data = lens.read(at(h, minute))
        assert max(data["panels"], default=0) == last
        assert set(data["reads"]) == set(data["panels"])
        assert data["delayed"]
    assert data["reads"][3]["requested"] == at(10, 1).isoformat()
    assert data["reads"][6]["requested"] == at(10, 16).isoformat()
    assert data["reads"][12]["requested"] == at(10, 46).isoformat()
    assert lens.read(at(11, 30))["state"] == "expired"


def test_weekend_and_short_day_are_explicit_reviews(book):
    lens, _ = book
    sunday = warm(lens, at(12, 0, 13))
    assert sunday["state"] == "review" and sunday["session"] == "2026-12-11"
    short = warm(lens, at(10, 0, 24))
    assert short["state"] == "review" and short["session"] == "2026-12-23"


def test_odds_stop_after_the_last_session_of_their_quarter(book, monkeypatch):
    lens, calls = book
    monkeypatch.setattr(m, "LAST_SESSION", at(9, 0, 14).date())
    last = warm(lens, at(10, 31))
    assert last["state"] == "active" and set(last["panels"]) == {3, 6, 12}
    used = len(calls)
    for now in (at(9, 0, 15), at(10, 31, 15), at(12, 0, 19)):
        gone = lens.read(now)
        assert gone["state"] == "unavailable" and "Odds expired" in gone["note"]
        assert not {"panels", "bars", "reads"} & set(gone)
    assert len(calls) == used
    # A restart after the quarter must not rebuild them either.
    assert "Odds expired" in m.Lens().read(at(10, 31, 15))["note"]


def test_the_shipped_quarter_matches_its_label():
    end = m.LAST_SESSION
    assert m.PERIOD == f"Q{(end.month + 2) // 3} {end.year}"
    assert end.month % 3 == 0 and (end + timedelta(days=1)).day == 1


@pytest.mark.parametrize("hour, minute", [(9, 0), (10, 30)])
def test_review_finishes_previous_delayed_session_immediately(book, hour, minute):
    lens, calls = book
    friday = at(10, 16, 11)
    warm(lens, friday)
    lens.delayed = True
    assert set(lens.panels) == {3, 6}
    review = lens.read(at(hour, minute, 12))
    assert review["state"] == "review" and not review["delayed"]
    assert review["session"] == "2026-12-11"
    assert review["reads"][3]["requested"] == friday.isoformat()
    assert review["reads"][12]["requested"] == at(hour, minute, 12).isoformat()
    assert calls[-1] == (friday.date(), 12)
    assert set(review["panels"]) == {3, 6, 12}


def test_missing_calendar_and_network_fail_closed(book, monkeypatch):
    lens, _ = book
    warm(lens, at(9, 46))
    monkeypatch.setattr(m, "fetch", lambda *args: {})
    broken = lens.read(at(10, 1))
    assert broken["state"] == "unavailable" and "bars" not in broken
    monkeypatch.setattr(m.chart_calendar, "hours", lambda d: None)
    assert "calendar" in lens.read(at(10, 2))["note"]
    monkeypatch.setattr(m.alpaca, "alpaca_configured", lambda: False)
    assert "not configured" in lens.read(at(10, 3))["note"]


def test_frozen_features_and_coverage():
    rows = tape()
    past = [m.baseline(rows) for _ in range(20)]
    a = m.predict(rows, past, 6)
    assert len(a) == 150 and a["NVDA"]["volume"] == 1
    rows["NVDA"][6][1] = 500
    assert m.predict(rows, past, 6) == a
    for x in past[:6]:
        del x[6]["NVDA"]
    assert "NVDA" not in m.predict(rows, past, 6)
    for s in m.STOCKS[:16]:
        rows.pop(s)
    with pytest.raises(m.Unavailable):
        m.predict(rows, past, 6)
    with pytest.raises(m.Unavailable):
        m.baseline({s: b for s, b in tape().items() if s != "QQQ"})


def test_pages_sip_cutoff_and_gap(monkeypatch):
    start = at(9, 30)

    def bar(i):
        return dict(
            t=(start + timedelta(minutes=i)).isoformat(),
            o=100,
            h=101,
            l=98,
            c=99,
            v=101,
        )

    def provider(path, params):
        assert path == "/v2/stocks/bars"
        assert params["feed"] == "sip" and params["adjustment"] == "raw"
        assert params["end"].endswith("09:44:59-05:00")
        if "page_token" not in params:
            return {"bars": {"NVDA": [bar(0)]}, "next_page_token": "two"}
        return {"bars": {"NVDA": [bar(5), bar(10)], "SPY": [bar(0), bar(10)]}}

    monkeypatch.setattr(m.alpaca, "_alpaca_get_fast", provider)
    data = m.fetch(start.date(), 3)
    assert len(data["NVDA"]) == 3 and len(data["SPY"]) == 1
    monkeypatch.setattr(
        m.alpaca, "_alpaca_get_fast", lambda *_: {"bars": {"NVDA": [bar(15)]}}
    )
    with pytest.raises(m.Unavailable):
        m.fetch(start.date(), 3)


def test_owner_route_inventory_and_no_store(monkeypatch):
    op = "GET /market-context/lens"
    assert op in DOMAIN_ROUTES
    assistant = SimpleNamespace(
        service=False, owner=False, grants={"journal_read": True}
    )
    with pytest.raises(HTTPException) as denied:
        access.authorize(
            SimpleNamespace(state=SimpleNamespace(access=assistant), method="GET"),
            op,
            {},
        )
    assert denied.value.status_code == 403
    app = FastAPI()
    app.include_router(market_context.router, prefix="/market-context")
    monkeypatch.setattr(m.alpaca, "alpaca_configured", lambda: False)
    response = TestClient(app).get("/market-context/lens")
    assert (
        response.json()["state"] == "unavailable"
        and "no-store" in response.headers["cache-control"]
    )
