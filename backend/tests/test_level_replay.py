import json
from hashlib import sha256

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.engine import level_replay as replay
from app.routers import level_replay as routes


@pytest.fixture
def client(tmp_path, monkeypatch):
    bar = [100., 101., 99., 100.]
    scenes = [dict(id=i, day=f"2024-01-{i % 28 + 1:02}", symbol="TEST",
                   prevDay="2023-12-29", prior=[bar] * 13, spy=[bar] * 15,
                   bars=[bar] * 62) for i in range(1, 101)]
    deck = tmp_path / "deck.json"
    raw = json.dumps(scenes).encode()
    deck.write_bytes(raw)
    monkeypatch.setattr(replay, "DECK", deck)
    monkeypatch.setattr(replay, "DIGEST", sha256(raw).hexdigest())
    monkeypatch.setattr(replay, "PATH", tmp_path / "replay.sqlite3")
    app = FastAPI()
    app.include_router(routes.router, prefix="/market-context")
    return TestClient(app)


BASE = "/market-context/level-replay"


def test_blind_and_sequential(client):
    r = client.get(BASE)
    assert r.headers["cache-control"] == "no-store"
    assert set(r.json()["current"]) == {"id", "prior", "spy", "bars"}
    assert len(r.json()["current"]["bars"]) == 15
    assert not r.json()["rows"]
    assert client.get(BASE + "/results").json()["rows"] == []
    assert client.post(BASE, json={"id": 2, "kind": "pass", "side": None}).status_code == 409
    choice = {"id": 1, "kind": "trade", "side": 1, "level": 101., "note": "reason"}
    r = client.post(BASE, json=choice)
    assert r.status_code == 200
    assert r.json()["current"]["id"] == 2
    assert len(r.json()["rows"][0]["d"]["bars"]) == 62
    assert client.post(BASE, json=choice).json()["rows"][0]["t"]["locked"] == r.json()["rows"][0]["t"]["locked"]
    assert client.post(BASE, json={**choice, "side": -1}).status_code == 409
    result = client.get(BASE + "/results")
    assert result.headers["cache-control"] == "no-store"
    row = result.json()["rows"][0]
    assert set(row) == {"id", "day", "symbol", "kind", "side", "level", "locked", "a", "b", "delta", "delta6", "parts"}
    assert "reason" not in result.text


def test_validation_and_corruption(client):
    assert client.post(BASE, json={"id": 1, "kind": "pass", "side": 1}).status_code == 422
    assert client.post(BASE, json={"id": 1, "kind": "pass", "side": None, "extra": 1}).status_code == 422
    assert client.post(BASE, json={"id": 1, "kind": "trade", "side": 1, "level": 100.}).status_code == 409
    assert client.post(BASE, json={"id": 1, "kind": "known", "side": None}).status_code == 200
    replay.DECK.write_text("{}")
    assert client.get(BASE).status_code == 503
    assert client.post(BASE, json={"id": 2, "kind": "pass", "side": None}).status_code == 503


def test_invalid_saved_record_and_boolean_side(client):
    assert client.post(BASE, json={"id": 1, "kind": "trade", "side": True, "level": 101}).status_code == 422
    assert client.post(BASE, json={"id": 1, "kind": "pass", "side": None}).status_code == 200
    import sqlite3
    with sqlite3.connect(replay.PATH) as db:
        db.execute("UPDATE choices SET payload = ?", ('{"id": 2}',))
    assert client.get(BASE).status_code == 503
    assert client.get(BASE + "/results").status_code == 503


def test_routes_are_owner_only():
    from app.access_manifest import DOMAIN_ROUTES
    from app.engine import access
    operations = {"GET /market-context/level-replay", "POST /market-context/level-replay",
                  "GET /market-context/level-replay/results"}
    assert operations <= DOMAIN_ROUTES
    # No scoped sample, guest or cloud grant names these owner routes.
    for name in dir(access):
        value = getattr(access, name)
        if name.endswith(("_PATHS", "_OPERATIONS")) and isinstance(value, (set, frozenset)):
            assert not operations & value, name


def test_concurrent_devices_cannot_replace_another_lock(client):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    ready = Barrier(2)

    def attempt(kind):
        ready.wait(timeout=5)
        return client.post(BASE, json={"id": 1, "kind": kind, "side": None})

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(attempt, ["known", "pass"]))
    assert sorted(r.status_code for r in responses) == [200, 409]
    committed = next(r.json() for r in responses if r.status_code == 200)
    assert client.get(BASE).json() == committed
    assert committed["current"]["id"] == 2
