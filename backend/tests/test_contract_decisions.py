"""Contract Lab on-demand snapshots. Isolated ledger, fixed clock, no external quote calls."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import sqlite3
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.engine import contract_decisions as tracker
from app.routers import contract_decisions as routes
from tests.test_desk_chain import EXPIRY, NOW, chain_of


@pytest.fixture
def desk(monkeypatch, tmp_path):
    state = SimpleNamespace(at=NOW, close=NOW+8000, allowed=True, bid=2., ask=2.1, age=1,
                            bid_size=9, ask_size=1,
                            excluded=set(), reads=0, timers=[], day="regular", spot=100.)
    monkeypatch.setattr(tracker, "PATH", tmp_path/"tracker.sqlite")
    monkeypatch.setattr(tracker, "allowed", lambda: state.allowed)
    monkeypatch.setattr(tracker, "time", SimpleNamespace(time=lambda: state.at))
    monkeypatch.setattr(tracker, "_timers", {})
    monkeypatch.setattr(tracker.desk_chain, "_session", lambda t: (state.day, (NOW-800, state.close)))

    def read(s, e, ttl):
        state.reads += 1
        return {"spot": state.spot, "spot_at": state.at, "trade_at": state.at-1, "spot_type": "stock",
                "chain": None if e in state.excluded else chain_of([95, 100, 105], expiry=e, bid=state.bid,
                            ask=state.ask, quoted=state.at-state.age, bid_size=state.bid_size,
                            ask_size=state.ask_size), "fetched": state.at, "simulated": False}

    monkeypatch.setattr(tracker.desk_chain, "_live_read", read)

    def timer(delay, call):
        return SimpleNamespace(start=lambda: state.timers.append((delay, call)))
    monkeypatch.setattr(tracker, "threading", SimpleNamespace(Timer=timer))
    return state


def idea():
    def leg(e, k):
        return dict(key=f"NBIS{e:%y%m%d}C{k*1000:08d}", strike=k, expiry=e.isoformat(), iv=.55, bid=2.,
                    ask=2.1, quoted=NOW-1)
    return dict(operation=str(uuid4()), symbol="NBIS", side="call", spot=100., trade_at=NOW-1, target=102,
                wrong=99, minutes=15, budget=500, fee=.4, spread=1, ivShift=-5, goal=20, loss=25,
                lens=dict(start=NOW-900, base=99, move=.42, both=.2, delayed=True),
                legs=[leg(EXPIRY, 100), leg(EXPIRY, 105), leg(date(2026, 11, 20), 100)])


def client():
    app = FastAPI()
    app.include_router(routes.router, prefix="/copilot")
    return TestClient(app)


URL = "/copilot/contract-decisions"


def test_displayed_sizes_from_each_read_and_client_limits_are_separate(desk):
    c, data = client(), idea()
    data.update(intent=dict(prior_help=False, match="alternative"), lens=None,
                legs=[dict(data["legs"][0], max_entry_cents=215), dict(data["legs"][1], max_entry_cents=0)])
    for changes in ({"ask_size": 99}, {"bid_size": 10}, {"max_entry_cents": -1}, {"max_entry_cents": True},
                    {"max_entry_cents": 12.5}):
        assert c.post(URL, json={**data, "legs": [{**data["legs"][0], **changes}, data["legs"][1]]}).status_code == 422
    too_high = {**data["legs"][0], "max_entry_cents": 500}  # $500 debit cap with a $0.40 fee
    assert c.post(URL, json={**data, "legs": [too_high, data["legs"][1]]}).status_code == 409
    assert not desk.reads
    saved = c.post(URL, json=data).json()
    assert [x["max_entry_cents"] for x in saved["legs"]] == [215, 0]
    assert (saved["legs"][0]["bid_size"], saved["legs"][0]["ask_size"]) == (9, 1)
    desk.at, desk.ask, desk.ask_size, desk.bid_size = NOW+72, 2.16, 0, None
    desk.timers[0][1]()
    desk.at, desk.ask_size, desk.bid_size = NOW+312, None, 2
    desk.timers[1][1]()
    record = c.post(URL, json=data).json()
    assert record["legs"] == saved["legs"] and desk.reads == 3
    entry, exit_quote = [record["marks"][m]["quotes"][0] for m in ("1", "5")]
    assert (entry["ask"], entry["ask_size"], entry["bid_size"]) == (2.16, 0, None)
    assert (exit_quote["ask_size"], exit_quote["bid_size"]) == (None, 2)
    data["legs"][0]["max_entry_cents"] = 216
    assert c.post(URL, json=data).status_code == 409


@pytest.mark.parametrize("first", [True, False])
def test_old_request_bytes_still_retry_with_no_entry_limit(desk, first):
    data = idea()
    if first:
        data.update(legs=data["legs"][:1], intent=dict(match="same", prior_help=True), lens=None)
    d = tracker.Decision(**data)
    exclude = {"legs": {"__all__": {"max_entry_cents"}}}
    if not first:
        exclude["intent"] = True
    legacy = d.model_dump_json(exclude=exclude)
    saved = tracker.save(d)
    with sqlite3.connect(tracker.PATH) as db:
        assert db.execute("SELECT request FROM decisions").fetchone()[0] == legacy
    desk.allowed = False
    assert tracker.save(d) == saved


@pytest.mark.parametrize("match", ["same", "none", "alternative"])
def test_intent_choice_is_once_and_deadline_is_strict(desk, match):
    c = client()
    data = idea()
    data["legs"] = data["legs"][:2 if match == "alternative" else 1]
    data["intent"] = dict(prior_help=False, match=match)
    res = c.post(URL, json=data)
    assert res.status_code == 200, res.text
    assert "1" in res.json()["marks"]
    choice = dict(operation=data["operation"], choice="switch")
    if match != "alternative":
        assert c.post(URL, json=choice).status_code == 409
        choice["choice"] = "keep"
    desk.at += 59
    saved = c.post(URL, json=choice)
    assert saved.status_code == 200, saved.text
    assert saved.json()["choice"] == choice["choice"]
    assert saved.json()["chosen_at"] == desk.at
    desk.at += 2
    assert c.post(URL, json=choice).json()["chosen_at"] == saved.json()["chosen_at"]
    assert c.post(URL, json={**choice, "choice": "pass"}).status_code == 409
    assert c.post(URL, json=data).json()["choice"] == choice["choice"]


def test_intent_invalid_shape_and_late_choice(desk):
    c = client()
    data = idea()
    data.update(intent=dict(prior_help=True, match="none"))
    assert c.post(URL, json=data).status_code == 409
    data["legs"] = data["legs"][:1]
    assert c.post(URL, json={**data, "minutes": 1}).status_code == 409
    assert c.post(URL, json=data).status_code == 200
    desk.at += 60
    assert c.post(URL, json=dict(operation=data["operation"], choice="pass")).status_code == 409


def test_save_refresh_read_retry_and_refusal(desk):
    c = client()
    data = idea()
    assert c.get(URL).json() == {"decisions": []}
    assert not tracker.PATH.exists()
    desk.allowed = False
    assert c.get(URL).status_code == c.post(URL, json=data).status_code == 503
    assert not tracker.PATH.exists()
    desk.allowed = True
    res = c.post(URL, json=data)
    assert res.status_code == 200, res.text
    saved = res.json()
    assert saved["legs"][0]["gamma"] is None and saved["legs"][1]["delta"] == .5
    assert saved["legs"][2]["spread"] == .1 and saved["lens"] == data["lens"]
    assert list(saved["marks"]) == ["5", "15", "30", "60"]
    assert len(desk.timers) == 4 and desk.reads == 2
    desk.at += 312
    desk.bid, desk.ask, desk.spot = 2.55, 2.6, 101.
    desk.timers[0][1]()
    updated = c.post(URL, json=data).json()
    assert updated == c.get(URL).json()["decisions"][0]
    assert updated["saved"] == saved["saved"] and updated["legs"] == saved["legs"]
    mark = updated["marks"]["5"]
    assert mark["state"] == "observed" and mark["spot"] == 101.
    assert mark["quotes"][0]["net"] == pytest.approx(100*(254.6/210.4-1))
    assert len(desk.timers) == 4 and desk.reads == 4
    assert c.post(URL, json={**data,"goal":30}).status_code == 409


@pytest.mark.parametrize("reason", ["stale", "moved", "expired", "simulated", "side", "duplicate", "over", "lens"])
def test_reject_unusable_decisions(desk, reason):
    data = idea()
    if reason == "stale":
        desk.age = 91
    if reason == "moved":
        desk.spot = 101
    if reason == "expired":
        desk.close = NOW+900
    if reason == "simulated":
        desk.allowed = False
    if reason == "side":
        data["legs"][0]["key"] = "NBIS261113P00100000"
    if reason == "duplicate":
        data["legs"][1] = data["legs"][0]
    if reason == "over":
        data["budget"] = 200
    if reason == "lens":
        data["lens"]["start"] = NOW-3601
    assert client().post(URL, json=data).status_code == (503 if reason=="simulated" else 409)
    assert tracker.history() == [] and not desk.timers


def test_no_backfill_on_restart_no_pre_checkpoint_marks_or_silent_substitution(desk):
    desk.close = NOW+2400
    body = tracker.Decision(**{**idea(),"minutes":10})
    tracker.save(body)
    desk.at = NOW+400
    tracker.resume()
    assert len(desk.timers) == 3
    assert desk.timers[0][0] == 212
    desk.at = NOW+612
    desk.excluded = {EXPIRY}
    desk.timers[0][1]()
    desk.at = NOW+912
    desk.age = 13  # still before the intended exit
    desk.timers[1][1]()
    desk.at = NOW+1846
    desk.timers[2][1]()
    m = tracker.history()[0]["marks"]
    assert m[5]["state"] == "missed" and m[60]["state"] == "closed"
    assert m[10]["state"] == "partial" and m[10]["quotes"][:2] == [None, None]
    assert m[15]["state"] == "unavailable" and m[30]["state"] == "missed"
    assert desk.reads == 6


def test_racing_saves_and_timers_do_not_duplicate(desk):
    d = tracker.Decision(**idea())
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(tracker.save,[d]*3))
        assert len(tracker.history()) == 1
        desk.at = NOW+312
        before = desk.reads
        list(pool.map(lambda _:tracker._run(str(d.operation),5,NOW+300),range(3)))
    assert desk.reads-before == 2 and tracker.history()[0]["marks"][5]["state"] == "observed"


def test_first_pick_entry_recovered_after_restart_and_choice_is_not_a_timer(desk):
    c = client()
    data = idea()
    data.update(legs=data["legs"][:2], intent=dict(prior_help=False, match="alternative"), lens=None)
    assert c.post(URL, json=data).status_code == 200
    assert c.post(URL, json=dict(operation=data["operation"], choice="pass")).status_code == 200
    assert len(desk.timers) == 5
    assert desk.timers[0][0] == 72
    tracker._timers.clear()
    desk.timers.clear()
    tracker.resume()
    assert len(desk.timers) == 5
    desk.at += 72
    desk.ask = 2.35
    desk.timers[0][1]()
    saved = c.get(URL).json()["decisions"][0]
    assert saved["choice"] == "pass" and saved["marks"]["1"]["quotes"][0]["ask"] == 2.35
    assert saved["legs"][0]["ask"] == 2.1 and "0" not in saved["marks"]
