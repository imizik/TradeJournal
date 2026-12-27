"""Prospective A/B choices on invented stocks and a controlled clock."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.engine import stock_choices as c
from app.engine.chart_math import ET
from app.routers import stock_choices as api

URL = "/copilot/stock-choices"


def at(h, m=0):
    return datetime(2026, 12, 14, h, m, tzinfo=ET).timestamp()


@pytest.fixture
def desk(monkeypatch, tmp_path):
    state = SimpleNamespace(now=at(10)+10, close=at(16), hours=dict(status="open", open=570, close=960),
                            live=True, delay=0, calls=[], bars={}, quotes=0)
    monkeypatch.setattr(c, "PATH", tmp_path / "choices.sqlite3")
    monkeypatch.setattr(c, "time", SimpleNamespace(time=lambda: state.now))
    monkeypatch.setattr(api.contract_decisions, "allowed", lambda: state.live)
    monkeypatch.setattr(c.desk_sparks, "_session",
                        lambda t: (None, "regular", state.hours, (at(9, 30), state.close)))

    def quotes(names):
        state.quotes += 1
        return {n: SimpleNamespace(symbol=n, trade_date=(state.now-state.delay)*1000, last=100) for n in names}

    def bars(path, params):
        state.calls.append(params)
        return state.bars

    monkeypatch.setattr(c.tradier, "get_quotes_once", quotes)
    monkeypatch.setattr(c.alpaca, "_alpaca_get_fast", bars)
    app = FastAPI()
    app.include_router(api.router, prefix="/copilot")
    state.client = TestClient(app)
    return state


def idea():
    return dict(operation=str(uuid4()), a=dict(symbol="AAA", side="long", distance=1),
                b=dict(symbol="BBB", side="short", distance=2), choice="b", assisted=False,
                minutes=30, budget=1000, risk=10, reason="Stronger relative move")


def ready(d, request=None):
    row = d.client.post(URL, json=request or idea()).json()
    assert row["state"] == "waiting" and row["entry"] == at(10, 2) and row["finish"] == at(10, 32)
    def pair(start, end):
        return [{"t": c._iso(row["entry"]), "o": start}, {"t": c._iso(row["finish"]), "o": end}]
    d.bars = {"bars": {"AAA": pair(100, 101), "BBB": pair(50, 52)}}
    d.now = row["ready"]
    return f"{URL}/{row['operation']}/review"


def test_gate_clock_order_and_immutability(desk):
    p = idea()
    desk.live = False
    assert desk.client.get(URL).status_code == desk.client.post(URL, json=p).status_code == 503
    assert desk.client.post(f"{URL}/{uuid4()}/review").status_code == 503
    assert not c.PATH.exists()
    desk.live = True
    route = ready(desk, p)
    desk.now -= .01
    assert desk.client.post(route).status_code == 409
    assert not desk.calls
    desk.now += .01
    result = desk.client.post(route).json()["result"]
    assert result["a"] == dict(entry=100, exit=101, shares=9, dollars=8.46, pct=.94)
    assert result["b"] == dict(entry=50, exit=52, shares=9, dollars=-18.54, pct=-4.12)
    assert desk.calls[0]["feed"] == "sip" and desk.calls[0]["adjustment"] == "raw"
    desk.now = at(18)
    assert desk.client.post(route).json()["result"] == result and len(desk.calls) == 1
    assert desk.client.post(URL, json=p).json()["result"] == result and desk.quotes == 1
    assert desk.client.post(URL, json={**p, "choice": "pass"}).status_code == 409
    history = desk.client.get(URL)
    assert history.headers["cache-control"] == "no-store"
    assert len(history.json()) == 1 and history.json()[0]["choice"] == "b"


def test_bad_decisions_and_missing_quotes(desk):
    p = idea()
    for patch in [{"a": p["b"]}, {"choice": "wait"}, {"saved": 100}, {"risk": 1001},
                  {"minutes": 350}, {"a": {**p["a"], "distance": 0}}, {"a": {**p["a"], "symbol": "../"}}]:
        assert desk.client.post(URL, json={**p, **patch}).status_code == 422
    desk.hours = None
    assert desk.client.post(URL, json=p).status_code == 409
    assert desk.quotes == 0
    desk.hours = dict(status="open", open=570, close=780)
    desk.close = at(13)
    desk.now = at(12, 29)
    assert desk.client.post(URL, json=p).status_code == 409
    desk.now = at(11)
    desk.delay = 61
    assert desk.client.post(URL, json=p).status_code == 409
    assert desk.client.get(URL).json() == []


def test_same_pair_reversed_and_concurrent_retries(desk):
    p = idea()
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(lambda _: c.lock(c.Pick(**p)), range(4)))
    assert all(r == rows[0] for r in rows) and len(c.history()) == 1
    assert desk.client.post(URL, json={**idea(), "a": p["b"], "b": p["a"]}).status_code == 409


def test_pass_missing_exact_bar_no_substitute(desk):
    route = ready(desk, {**idea(), "choice": "pass"})
    desk.bars["bars"]["BBB"][0]["t"] = c._iso(at(10, 3))
    row = desk.client.post(route).json()
    assert row["choice"] == "pass" and row["result"] == {"state": "incomplete",
                                                          "reason": "BBB missing entry", "checked": desk.now}
    assert desk.client.post(route).json() == row


def test_provider_failure_is_unresolved_not_a_miss(desk):
    route = ready(desk)
    page = desk.bars
    for invalid in [{}, {**page, "next_page_token": "more"}, {"bars": {"AAA": page["bars"]["AAA"] * 2}}]:
        desk.bars = invalid
        assert desk.client.post(route).status_code == 409
        assert c.history()[0]["state"] == "due"
    desk.bars = page
    assert desk.client.post(route).json()["state"] == "scored"


def test_zero_shares_keep_pair_unscored(desk):
    route = ready(desk, {**idea(), "risk": 1})
    assert desk.client.post(route).json()["state"] == "incomplete"
