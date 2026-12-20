from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.engine import contract_decisions, morning_decision as m
from app.routers import contract_decisions as routes

URL = "/copilot/contract-decisions"
DAY = "2026-12-21"
PICK = dict(kind="morning", day=DAY, watch="a"*64, symbol="ASDF", side="up")
PASS = dict(PICK, symbol=None, side="pass")


@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "BOARD", tmp_path)
    monkeypatch.setattr(m, "PATH", tmp_path/"calls.db")
    monkeypatch.setattr(contract_decisions, "allowed", lambda: True)
    monkeypatch.setattr(contract_decisions, "resume", lambda: pytest.fail("unexpected tracking"))
    clock = ["10:03:00"]
    monkeypatch.setattr(m, "now", lambda: datetime.fromisoformat(DAY+"T"+clock[0]).replace(tzinfo=m.ET))
    (tmp_path/"sessions.json").write_text(json.dumps([DAY]))
    prices = {s: [1.5]*16 for s in ("ZZZ", "ASDF", "BBB", "CCC")}
    data = dict(day=DAY, published=DAY+"T10:02:11-05:00", watch=PICK["watch"], prices=prices)
    path = tmp_path/(DAY+".json")
    path.write_text(json.dumps(data))
    app = FastAPI()
    app.include_router(routes.router, prefix="/copilot")
    return TestClient(app), clock, data, path


def test_only_one_decision_and_same_receipt_after_cutoff(board):
    c, clock, _, path = board
    read = c.get(URL+"?morning=true")
    assert read.headers["cache-control"] == "no-store"
    assert list(read.json()["prices"]) == ["ASDF", "BBB", "CCC", "ZZZ"]
    for invalid in (dict(PASS, symbol="BBB"), dict(PICK, symbol=None), dict(PICK, saved=2)):
        assert c.post(URL, json=invalid).status_code == 422
    for stale in (dict(PICK, symbol="QQQ"), dict(PICK, day="2026-12-18"), dict(PICK, watch="b"*64)):
        assert c.post(URL, json=stale).status_code == 409
    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(lambda x: c.post(URL, json=x), [PICK, PASS]))
    assert sorted(r.status_code for r in replies) == [200, 409]
    chosen = [PICK, PASS][replies[1].status_code == 200]
    receipt = m.view()
    assert receipt["state"] == "locked" and receipt["side"] == chosen["side"]
    assert "prices" not in receipt and receipt["saved"] == m.now().timestamp()
    clock[0] = "10:05:00"
    path.unlink()
    assert c.post(URL, json=chosen).json()["saved"] == receipt["saved"]


def test_schedule_cutoff_and_access(board, monkeypatch):
    c, clock, _, path = board
    for t, state in [("10:02:09", "scheduled"), ("10:02:10", "collecting"), ("10:04:20", "missed")]:
        clock[0] = t
        assert m.view()["state"] == state
        assert c.post(URL, json=PASS).status_code == 409
    clock[0] = "10:04:19"
    assert c.post(URL, json=PASS).json()["side"] == "pass"
    monkeypatch.setattr(contract_decisions, "allowed", lambda: False)
    assert c.get(URL+"?morning=true").status_code == c.post(URL, json=PASS).status_code == 503


def test_untrusted_or_missing_board_never_opens(board):
    c, clock, data, path = board
    clock[0] = "10:03:40"
    for change in ({"day": "2026-12-18"}, {"published": DAY+"T10:03:20-05:00"},
                   {"prices": {}}, {"prices": {**data["prices"], "BBB": [0]*16}}, {"score": 1}):
        path.write_text(json.dumps({**data, **change}))
        assert m.view()["state"] == "unavailable"
        assert c.post(URL, json=PICK).status_code == 409
    path.unlink()
    assert m.view()["state"] == "unavailable"


def test_cutoff_rechecked_after_read(board, monkeypatch):
    first = m.now()
    times = iter([first, first.replace(minute=4, second=20)])
    monkeypatch.setattr(m, "now", lambda: next(times))
    with pytest.raises(m.Invalid):
        m.save(m.MorningChoice(**PICK))
