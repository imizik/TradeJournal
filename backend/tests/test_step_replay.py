"""Synthetic clocks and prices only. Both ledgers are isolated in the fixture."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import sqlite3
from threading import Barrier

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.engine import level_replay, step_replay as step
from app.routers import level_replay as routes

BASE = "/market-context/level-replay/step"
WAIT = {"id": 1, "minute": 15, "by": 5}
PASS = {"id": 1, "minute": 15, "kind": "pass", "side": None}
CALL = {**PASS, "kind": "trade", "side": 1, "level": 101., "note": "Private intent"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    normal = [100, 101, 99, 100]
    bars = [normal] * 107
    bars[15] = [100, 109, 98, 102]  # an early break that a later decision must ignore
    bars[19] = [100, 104, 97, 103]
    bars[20] = [103, 104, 99, 100]  # through 101 from above
    bars[22] = [100, 101, 99, 100]
    bars[37] = [102, 103, 100, 100]
    bars[89] = [100, 101, 95, 96]  # final eligible confirmation after waiting to 10:30
    bars[91] = [95, 98, 94, 96]
    bars[106] = [93, 99, 92, 99]
    spy = [normal] * 60
    spy[15] = [101, 500, 100, 450]
    scenes = [dict(id=i, day="2025-09-02", symbol="HIDDEN", prevDay="2025-08-29",
                   extended={"high": 102, "low": 98, "from": "16:00", "to": "09:30"},
                   prior=[normal] * 13, spy=spy, bars=bars) for i in range(1, 101)]
    deck = tmp_path / "step.json"
    raw = json.dumps(scenes).encode()
    deck.write_bytes(raw)
    monkeypatch.setattr(step, "DECK", deck)
    monkeypatch.setattr(step, "DIGEST", sha256(raw).hexdigest())
    monkeypatch.setattr(step, "PATH", tmp_path / "step.sqlite3")
    monkeypatch.setattr(level_replay, "PATH", tmp_path / "blind.sqlite3")
    monkeypatch.setattr(level_replay, "DECK", tmp_path / "blind.json")
    app = FastAPI()
    app.include_router(routes.router, prefix="/market-context")
    return TestClient(app)


def test_server_rolls_forward_both_tapes_and_locks_from_actual_minute(client):
    response = client.get(BASE)
    assert response.headers["cache-control"] == "no-store"
    current = response.json()["current"]
    assert set(current) == {"id", "prior", "extended", "minute", "bars", "spy"}
    assert len(current["bars"]) == len(current["spy"]) == current["minute"] == 15
    assert "HIDDEN" not in response.text and "450" not in response.text
    assert not step.PATH.exists()
    assert client.post(BASE, json={**PASS, "minute": 20}).status_code == 409
    assert client.get(BASE).json() == response.json()
    moved = client.post(BASE + "/wait", json=WAIT)
    assert moved.headers["cache-control"] == "no-store"
    now = moved.json()["current"]
    assert len(now["bars"]) == len(now["spy"]) == now["minute"] == 20
    assert now["spy"][15][3] == 450 and now["bars"][-1][3] == 103
    assert client.post(BASE + "/wait", json=WAIT).status_code == 409
    assert client.post(BASE, json=CALL).status_code == 409
    assert client.get(BASE).json() == moved.json()
    assert client.get(BASE + "/results").json() == {"rows": []}
    choice = {**CALL, "minute": 20}
    locked = client.post(BASE, json=choice).json()
    assert locked["current"]["minute"] == 15 and locked["current"]["id"] == 2
    assert client.post(BASE, json=choice).json() == locked
    assert client.post(BASE, json={**choice, "side": -1}).status_code == 409
    row = locked["rows"][0]
    assert row["d"]["minute"] == row["t"]["minute"] == len(row["d"]["spy"]) == 20
    assert row["a"]["plan"]["cross"] == -1 and row["a"]["plan"]["side"] == 1
    assert [row["a"][k] for k in ("confirm", "entry", "exit")] == [21, 22, 37]
    assert row["a"]["net"] == pytest.approx(19.4)
    assert row["b"]["plan"]["level"] == 109 and row["b"]["status"] == "No trigger"
    results = client.get(BASE + "/results")
    assert results.headers["cache-control"] == "no-store"
    assert len(results.json()["rows"]) == 1
    assert results.json()["rows"][0]["minute"] == 20
    assert all(word not in results.text for word in ("Private intent", "bars", "spy", "current", "extended"))
    assert not level_replay.PATH.exists()


def test_last_decision_caps_wait_and_includes_last_valid_trigger(client):
    for minute in [15, 16, 21, 26, 31, 36, 41, 46, 51, 56]:
        body = {**WAIT, "minute": minute, "by": 1 if minute == 15 else 5}
        state = client.post(BASE + "/wait", json=body).json()["current"]
        assert len(state["bars"]) == state["minute"] == min(minute + body["by"], 60)
    assert client.post(BASE + "/wait", json={**WAIT, "minute": 60}).status_code == 422
    last = client.post(BASE, json={**CALL, "minute": 60, "side": -1, "level": 97}).json()["rows"][0]
    for leg in (last["a"], last["b"]):
        assert [leg[k] for k in ("confirm", "entry", "exit")] == [90, 91, 106]
        assert leg["net"] == pytest.approx(1000 * 1.94 / 95)


def test_locked_clock_validations_and_damaged_log_fail_closed(client):
    for by in (True, 2, 5.0, "5"):
        assert client.post(BASE + "/wait", json={**WAIT, "by": by}).status_code == 422
    for body in ({**CALL, "minute": 61}, {**CALL, "kind": "pass"}, {**PASS, "future": 2}):
        assert client.post(BASE, json=body).status_code == 422
    assert client.post(BASE, json={**CALL, "level": 100}).status_code == 409
    assert client.post(BASE + "/wait", json=WAIT).status_code == 200
    assert client.post(BASE, json={**PASS, "minute": 20}).json()["rows"][0]["a"]["status"] == "Pass"
    with sqlite3.connect(step.PATH) as db:
        db.execute("DELETE FROM actions WHERE seq=1")
    assert client.get(BASE).status_code == client.get(BASE + "/results").status_code == 503
    assert client.post(BASE, json=PASS).status_code == 503


def test_racing_wait_and_lock_are_mutually_exclusive(client):
    ready = Barrier(2)

    def submit(suffix, body):
        ready.wait(timeout=5)
        return client.post(BASE + suffix, json=body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(submit, "/wait", WAIT), pool.submit(submit, "", PASS)]
        responses = [f.result() for f in jobs]
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert client.get(BASE).json() == next(r.json() for r in responses if r.status_code == 200)


def test_step_routes_have_no_scoped_grants():
    from app.access_manifest import DOMAIN_ROUTES
    from app.engine import access
    operations = {"GET " + BASE, "POST " + BASE, "POST " + BASE + "/wait", "GET " + BASE + "/results"}
    assert operations <= DOMAIN_ROUTES
    for name in dir(access):
        value = getattr(access, name)
        if name.endswith(("_PATHS", "_OPERATIONS")) and isinstance(value, (set, frozenset)):
            assert not operations & value, name


def test_last_round_stays_locked_and_separate_from_the_blind_assessment(client):
    assert client.post(BASE, json=PASS).status_code == 200
    with sqlite3.connect(step.PATH) as db:
        for i in range(2, 100):
            db.execute("INSERT INTO actions(kind,payload,stamp) VALUES('lock',?,?)",
                       (json.dumps({**PASS, "id": i}), "2026-01-01T00:00:00+00:00"))
    final = {**PASS, "id": 100, "kind": "known"}
    result = client.post(BASE, json=final).json()
    assert result["current"] is None and len(result["rows"]) == 100 and "summary" not in result
    assert result["rows"][-1]["delta"] is None
    assert client.post(BASE, json=final).json() == result
    assert client.post(BASE + "/wait", json={**WAIT, "id": 100}).status_code == 409
    assert client.get(BASE).json() == result
    step.DECK.write_bytes(b"[]")
    assert client.get(BASE).status_code == 503
    assert client.post(BASE, json=PASS).status_code == 503
    assert not level_replay.PATH.exists()
