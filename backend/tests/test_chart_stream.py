"""Stream prices cannot invent bars or open a session per browser tab."""

import asyncio
from datetime import date, datetime
import json

import httpx

from app.engine import chart_stream
from app.engine.chart_math import ET


MARKET_TIME = datetime(2026, 9, 29, 10, 2, tzinfo=ET).timestamp()


def event(price=264.9, *, symbol="MRVL", at=MARKET_TIME, **overrides):
    return {"type": "timesale", "symbol": symbol, "date": int(at * 1000), "last": price,
            "size": 100, "cancel": False, "correction": False, **overrides}


def test_stream_event_uses_new_york_session_buckets_and_rejects_bad_ticks():
    tick = chart_stream.trade_event(event(), now=MARKET_TIME)
    assert tick is not None
    assert tick["buckets"]["1m"]["time"] == int(MARKET_TIME)
    assert tick["buckets"]["5m"]["time"] == int(datetime(2026, 9, 29, 10, 0, tzinfo=ET).timestamp())
    assert tick["buckets"]["5m"]["extended"] is False
    assert chart_stream.trade_event(event(correction=True), now=MARKET_TIME) is None
    assert chart_stream.trade_event(event(cancel="true"), now=MARKET_TIME) is None
    assert chart_stream.trade_event(event(price=-1), now=MARKET_TIME) is None
    assert chart_stream.trade_event(event(at=MARKET_TIME - 180), now=MARKET_TIME) is None
    closed = datetime(2026, 9, 29, 20, 1, tzinfo=ET).timestamp()
    assert chart_stream.trade_event(event(at=closed), now=closed) is None


def test_stream_buckets_follow_the_calendar_on_early_close_and_holiday():
    half = {"status": "open", "open": 570, "close": 780}
    calendar = {date(2026, 11, 27): half, date(2026, 11, 26): {"status": "closed", "open": None, "close": None}}.get
    before_close = datetime(2026, 11, 27, 12, 58, tzinfo=ET).timestamp()
    tick = chart_stream.trade_event(event(at=before_close), now=before_close, calendar=calendar)
    assert tick["session"] == "regular"
    assert datetime.fromtimestamp(tick["buckets"]["1h"]["time"], ET).strftime("%H:%M") == "12:30"
    assert datetime.fromtimestamp(tick["buckets"]["1h"]["end_time"], ET).strftime("%H:%M") == "13:00"
    after_close = datetime(2026, 11, 27, 13, 7, tzinfo=ET).timestamp()
    post = chart_stream.trade_event(event(at=after_close), now=after_close, calendar=calendar)
    assert post["session"] == "post" and post["buckets"]["5m"]["extended"] is True
    assert datetime.fromtimestamp(post["buckets"]["5m"]["time"], ET).strftime("%H:%M") == "13:05"
    assert chart_stream.trade_event(event(at=after_close), now=after_close)["session"] == "regular"  # clock rule
    late = datetime(2026, 11, 27, 17, 1, tzinfo=ET).timestamp()
    assert chart_stream.trade_event(event(at=late), now=late, calendar=calendar) is None
    holiday = datetime(2026, 11, 26, 10, 0, tzinfo=ET).timestamp()
    assert chart_stream.trade_event(event(at=holiday), now=holiday, calendar=calendar) is None


def test_session_uses_websocket_endpoint_when_provider_returns_http_stream_url(monkeypatch):
    def response(request):
        assert request.url.path == "/v1/markets/events/session"
        return httpx.Response(200, json={"stream": {"url": "https://stream.tradier.com/v1/markets/events",
                                                    "sessionid": "temporary-session"}})

    real_client = httpx.AsyncClient
    transport = httpx.MockTransport(response)
    monkeypatch.setattr(chart_stream.httpx, "AsyncClient", lambda **kwargs: real_client(transport=transport, **kwargs))
    monkeypatch.setattr(chart_stream.tradier, "TRADIER_API_KEY", "test-token")
    url, session_id = asyncio.run(chart_stream.ChartMarketStream()._session())
    assert url == "wss://ws.tradier.com/v1/markets/events"
    assert session_id == "temporary-session"


def test_one_upstream_connection_serves_tabs_and_updates_symbols(monkeypatch):
    class Socket:
        def __init__(self):
            self.sent = []
            self.incoming = asyncio.Queue()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def send(self, payload):
            self.sent.append(json.loads(payload))

        async def recv(self):
            return await self.incoming.get()

    async def scenario():
        socket = Socket()
        market = chart_stream.ChartMarketStream()
        sessions = 0

        async def session():
            nonlocal sessions
            sessions += 1
            return "wss://ws.tradier.com/v1/markets/events", "test-session"

        monkeypatch.setattr(market, "_session", session)
        monkeypatch.setattr(chart_stream, "connect", lambda *_args, **_kwargs: socket)
        first, _ = market.subscribe("MRVL")
        second, _ = market.subscribe("MRVL")
        for _ in range(100):
            if socket.sent:
                break
            await asyncio.sleep(0.01)
        assert sessions == 1
        assert socket.sent[0]["symbols"] == ["MRVL"]
        third, _ = market.subscribe("SPY")
        for _ in range(150):
            if len(socket.sent) == 2:
                break
            await asyncio.sleep(0.01)
        assert sessions == 1
        assert socket.sent[-1]["symbols"] == ["MRVL", "SPY"]
        market.unsubscribe(first)
        market.unsubscribe(second)
        market.unsubscribe(third)
        await market.stop()

    asyncio.run(scenario())


def test_tabs_following_several_symbols_share_one_upstream_subscription(monkeypatch):
    market = chart_stream.ChartMarketStream()
    layout, other_tab = asyncio.Queue(), asyncio.Queue()
    # One tab: MRVL with panels holding SPY and QQQ. Another tab: QQQ alone.
    market._clients = {1: (frozenset({"MRVL", "SPY", "QQQ"}), layout), 2: (frozenset({"QQQ"}), other_tab)}
    assert market._wanted() == {"MRVL", "SPY", "QQQ"}
    original = chart_stream.trade_event
    monkeypatch.setattr(chart_stream, "trade_event", lambda row, **kw: original(row, now=MARKET_TIME, **kw))
    market._receive("\n".join(json.dumps(row) for row in (
        event(264.9), event(712.4, symbol="SPY"), event(611.2, symbol="QQQ"), event(99.0, symbol="IWM"))))
    market._flush()
    received = [layout.get_nowait()["symbol"] for _ in range(layout.qsize())]
    assert sorted(received) == ["MRVL", "QQQ", "SPY"]  # IWM was never subscribed
    assert [other_tab.get_nowait()["symbol"] for _ in range(other_tab.qsize())] == ["QQQ"]


def test_volume_diagnostic_requests_extended_timesales_on_the_shared_socket(monkeypatch):
    """Joining a chart with the exact same symbols still needs the richer payload."""
    class Socket:
        def __init__(self):
            self.sent = asyncio.Queue()
            self.incoming = asyncio.Queue()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def send(self, payload):
            self.sent.put_nowait(json.loads(payload))

        async def recv(self):
            return await self.incoming.get()

    async def scenario(start_on_chart):
        now = [MARKET_TIME - 10]
        market = chart_stream.ChartMarketStream(clock=lambda: now[0])
        socket = Socket()
        sessions = []

        async def session():
            sessions.append(1)
            return "wss://test", "only-session"

        original = chart_stream.trade_event
        monkeypatch.setattr(chart_stream, "trade_event", lambda row, **kw: original(row, now=now[0], **kw))
        monkeypatch.setattr(market, "_session", session)
        monkeypatch.setattr(chart_stream, "connect", lambda *_args, **_kwargs: socket)
        ordinary = {"symbols": ["MRVL"], "sessionid": "only-session",
                    "filter": ["timesale"], "linebreak": True, "validOnly": True}
        _, chart = market.subscribe("MRVL")
        try:
            if start_on_chart:
                assert await asyncio.wait_for(socket.sent.get(), 1) == ordinary
            probe, events = market.subscribe("MRVL")
            sample = market.sample_sizes(probe)
            assert sample
            assert await asyncio.wait_for(socket.sent.get(), 1) == {**ordinary, "advancedDetails": True}
            assert (await events.get())["state"] == "connecting"
            assert (await asyncio.wait_for(events.get(), 1))["state"] == "connected"
            now[0] = MARKET_TIME + 1
            socket.incoming.put_nowait(json.dumps(event(size="25", seq=352795, flag="")))
            while (tick := await asyncio.wait_for(chart.get(), 1))["type"] != "tick":
                pass
            assert tick["price"] == 264.9 and not ({"seq", "size", "provisional_size"} & tick.keys())
            assert sample.previous("MRVL", MARKET_TIME + 65)["shares"] == 25
            market.unsubscribe(probe)
            # A new reader can replace the old one in the same event loop turn.
            probe, events = market.subscribe("MRVL")
            replacement = market.sample_sizes(probe)
            assert replacement and replacement.previous("MRVL", MARKET_TIME + 65) is None
            assert await asyncio.wait_for(socket.sent.get(), 1) == {**ordinary, "advancedDetails": True}
            assert (await events.get())["state"] == "connecting"
            assert (await asyncio.wait_for(events.get(), 1))["state"] == "connected"
            market.unsubscribe(probe)
            assert await asyncio.wait_for(socket.sent.get(), 1) == {**ordinary, "advancedDetails": False}
            assert market._sample is None and len(sessions) == 1
        finally:
            await market.stop()
            monkeypatch.setattr(chart_stream, "trade_event", original)

    asyncio.run(scenario(False))
    asyncio.run(scenario(True))


def test_stream_route_accepts_chart_symbols_and_full_watchlist(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routers import charts

    app = FastAPI()
    app.include_router(charts.router, prefix="/charts")
    monkeypatch.setattr(charts.tradier, "TRADIER_API_KEY", "")
    with TestClient(app) as client:
        for query in ("symbols=", "symbol=MRVL&symbols=../x"):
            assert client.get(f"/charts/stream?{query}").status_code == 422
        assert client.get("/charts/stream?symbols=" + ",".join(f"S{i}" for i in range(36))).status_code == 422
        # Five chart symbols plus all 30 watchlist symbols share this route.
        assert client.get("/charts/stream?symbols=" + ",".join(f"S{i}" for i in range(35))).status_code == 503
        assert client.get("/charts/stream?symbols=MRVL,SPY,QQQ").status_code == 503
        assert client.get("/charts/stream?symbols=MRVL,SPY,QQQ,NVDA&sample_volume=true").status_code == 422
        assert client.get("/charts/stream?symbols=VIX,US10Y").status_code == 422
        assert client.get("/charts/stream?symbol=MRVL").status_code == 503


def test_stream_aggregates_one_batch_of_prices_without_crossing_symbols(monkeypatch):
    market = chart_stream.ChartMarketStream()
    mrvl, spy = asyncio.Queue(), asyncio.Queue()
    market._clients = {1: (frozenset({"MRVL"}), mrvl), 2: (frozenset({"SPY"}), spy)}
    original = chart_stream.trade_event
    monkeypatch.setattr(chart_stream, "trade_event", lambda row, **kw: chart_stream_trade_event(row, **kw))

    def chart_stream_trade_event(row, **kw):
        # Keep this sample at a fixed market time regardless of the test clock.
        return original(row, now=MARKET_TIME, **kw)

    market._receive("\n".join(json.dumps(row) for row in (
        event(264.9), event(265.1, at=MARKET_TIME + 0.2), event(264.8, at=MARKET_TIME + 0.4),
        event(764.2, symbol="SPY"),
    )))
    market._flush()
    result = mrvl.get_nowait()
    assert (result["open"], result["high"], result["low"], result["price"]) == (264.9, 265.1, 264.8, 264.8)
    assert spy.get_nowait()["price"] == 764.2


def test_slow_client_merges_extremes_and_keeps_minute_boundaries():
    market = chart_stream.ChartMarketStream()
    queue = asyncio.Queue(maxsize=3)
    market._clients = {1: (frozenset({"MRVL"}), queue)}
    def tick(price, at):
        return chart_stream.trade_event(event(price, at=at), now=at)
    for price, at in [(100, MARKET_TIME), (120, MARKET_TIME + 1), (80, MARKET_TIME + 2),
                      (105, MARKET_TIME + 3), (110, MARKET_TIME + 60)]:
        market._publish(tick(price, at))
    received = [queue.get_nowait() for _ in range(queue.qsize())]
    first = received[0]
    assert (first["open"], first["high"], first["low"], first["price"]) == (100, 120, 80, 105)
    assert received[-1]["minute"] == MARKET_TIME + 60
    assert not any(item.get("resync") for item in received)


def test_slow_client_distinct_bucket_overflow_reports_loss_until_consumed():
    market = chart_stream.ChartMarketStream()
    queue = asyncio.Queue(maxsize=3)
    market._clients = {1: (frozenset({"MRVL"}), queue)}
    for minute in range(8):
        at = MARKET_TIME + minute * 60
        market._publish(chart_stream.trade_event(event(100 + minute, at=at), now=at))
    market._publish({"type": "status", "state": "connected"})
    received = [queue.get_nowait() for _ in range(queue.qsize())]
    assert received[0] == {"type": "status", "state": "fallback", "resync": True}
    assert len(received) <= 3
    assert received[-1]["price"] == 107


def test_quarter_second_relay_flushes_without_another_trade_and_alerts_see_every_trade(monkeypatch):
    class Socket:
        def __init__(self):
            self.incoming = asyncio.Queue()
        async def __aenter__(self):
            return self
        async def __aexit__(self, *_):
            return None
        async def send(self, _):
            pass
        async def recv(self):
            return await self.incoming.get()
    class Alerts:
        def __init__(self):
            self.prices = []
        def symbols(self):
            return set()
        def on_tick(self, tick):
            self.prices.append(tick["price"])
    async def scenario():
        socket = Socket()
        market = chart_stream.ChartMarketStream(clock=lambda: MARKET_TIME + .2)
        alerts = Alerts()
        market.attach(alerts)
        async def session():
            return "wss://test", "session"
        monkeypatch.setattr(market, "_session", session)
        monkeypatch.setattr(chart_stream, "connect", lambda *args, **kw: socket)
        original = chart_stream.trade_event
        monkeypatch.setattr(chart_stream, "trade_event", lambda row, **kw: original(row, now=MARKET_TIME, **kw))
        _, queue = market.subscribe("MRVL")
        await socket.incoming.put("\n".join(json.dumps(event(price, at=MARKET_TIME + i * .01))
                                                 for i, price in enumerate([100, 120, 80, 105])))
        started = asyncio.get_running_loop().time()
        while True:
            item = await asyncio.wait_for(queue.get(), timeout=.7)
            if item["type"] == "tick":
                break
        assert asyncio.get_running_loop().time() - started < .7  # old 1s relay fails
        assert alerts.prices == [100, 120, 80, 105]
        assert (item["open"], item["high"], item["low"], item["price"]) == (100, 120, 80, 105)
        assert item["received_at"] == MARKET_TIME + .2
        assert 0 <= item["relay_ms"] < 700
        assert "_received_mono" not in item
        await market.stop()
    asyncio.run(scenario())


def test_opt_in_sizes_are_private_provisional_and_not_coalesced(monkeypatch):
    now = [MARKET_TIME]
    market = chart_stream.ChartMarketStream(clock=lambda: now[0])
    ordinary, probe = asyncio.Queue(), asyncio.Queue()
    market._clients = {1: (frozenset({"MRVL"}), ordinary), 2: (frozenset({"MRVL", "QQQ"}), probe)}
    original = chart_stream.trade_event
    monkeypatch.setattr(chart_stream, "trade_event", lambda row, **kw: original(row, now=now[0], **kw))
    market._cover({"MRVL", "QQQ"})
    sample = market.sample_sizes(2)
    assert sample and not market.sample_sizes(1)
    market._receive("\n".join(json.dumps(row) for row in [
        event(seq=7, size="25"), event(seq=8, size=15), event(symbol="QQQ", seq=7), event(symbol="SPY", seq=9)
    ]))
    market._flush()
    assert not sample.previous("MRVL", MARKET_TIME + 59)
    now[0] += 63
    assert sample.previous("MRVL", now[0]) == dict(minute=MARKET_TIME, shares=40, prints=2, as_of=now[0])
    assert sample.previous("QQQ", now[0])["shares"] == 100
    assert sample.previous("SPY", now[0]) is None
    assert ordinary.qsize() == 1 and "provisional_size" not in ordinary.get_nowait()
    market._receive(json.dumps(event(seq=8)))
    assert not sample.previous("MRVL", now[0])
    market._cover(set())
    assert not sample.previous("QQQ", now[0])
    market.unsubscribe(2)
    assert market.sample_sizes(1)
    market.unsubscribe(1)
    assert market._sample is None


def test_size_sample_excludes_partial_minutes_bad_sequence_and_corrections():
    symbol = "MRVL"
    t = MARKET_TIME
    sample = chart_stream.SizeSample(1, frozenset([symbol]), t + .1)
    def send(row, now):
        sample.observe(row, chart_stream.trade_event(row, now=now), now)
    send(event(seq=1), t+1)
    assert not sample.previous(symbol, t+62)
    for i, bad in enumerate(({"correction": True}, {"cancel": True}, {"seq": None}, {"seq": 0}, {"size": 1.5})):
        minute = t + (i+1)*60
        send(event(at=minute, seq=2), minute)
        send(event(at=minute+1, **bad), minute+1)
        assert not sample.previous(symbol, minute+62)
    for i in range(7, 110):
        minute = t + i*60
        send(event(at=minute, seq=10), minute)
        assert sample.previous(symbol, minute+62)["shares"] == 100
        assert len(sample.buckets) <= 2


def test_correction_invalidates_only_its_symbol_until_a_full_new_minute():
    t = MARKET_TIME
    sample = chart_stream.SizeSample(1, frozenset(["MRVL", "QQQ"]), t)

    def send(row, now):
        sample.observe(row, chart_stream.trade_event(row, now=now), now)

    send(event(seq=1), t)
    send(event(symbol="QQQ", seq=1), t)
    send(event(correction=True), t + 61)
    assert sample.previous("MRVL", t + 66) is None
    assert sample.previous("QQQ", t + 66)["shares"] == 100
    assert sample.issue("MRVL", t + 66) == "correction"
    send(event(at=t + 67, seq=2), t + 67)
    assert sample.previous("MRVL", t + 126) is None
    send(event(at=t + 127, seq=3), t + 127)
    assert sample.previous("MRVL", t + 186)["shares"] == 100
    assert sample.issue("MRVL", t + 186) is None
    sample.reset(t + 187)
    for name in sample.symbols:
        assert sample.previous(name, t + 188) is None
        assert sample.issue(name, t + 188) == "stream_reset"


def test_size_issues_retain_first_rejection_and_never_publish_partial_counts():
    t = MARKET_TIME
    for overrides, reason in [
        ({"seq": None}, "missing_sequence"), ({"seq": "3"}, "invalid_sequence_type"),
        ({"seq": 2}, "repeated_sequence"), ({"seq": 1}, "decreasing_sequence"),
        ({"seq": 3, "size": 2.5}, "invalid_size"), ({"cancel": True}, "cancel"),
        ({"size": 0}, "invalid_trade"),
    ]:
        sample = chart_stream.SizeSample(1, frozenset(["MRVL"]), t)
        assert sample.issue("MRVL", t + 5) == "partial_minute"
        assert sample.issue("MRVL", t + 60) == "no_prints"
        for row in (event(seq=2), event(**overrides), event(seq=4)):
            sample.observe(row, chart_stream.trade_event(row, now=t), t)
        assert sample.issue("MRVL", t + 65) == reason
        assert sample.previous("MRVL", t + 65) is None


def test_diagnostic_route_adds_previous_size_only_on_request(monkeypatch):
    from types import SimpleNamespace
    from app.routers import charts

    async def scenario(enabled, seq=1):
        market = chart_stream.ChartMarketStream(clock=lambda: MARKET_TIME)
        q = asyncio.Queue()
        market._clients[1] = (frozenset({"MRVL"}), q)
        monkeypatch.setattr(market, "subscribe", lambda wanted: (1, q))
        monkeypatch.setattr(charts.tradier, "tradier_configured", lambda: True)
        monkeypatch.setattr(charts.access, "enabled", lambda: False)
        monkeypatch.setattr(charts.owner_lock, "mode", lambda: "off")
        monkeypatch.setattr(charts, "time", SimpleNamespace(time=lambda: MARKET_TIME + 66, monotonic=lambda: 0))
        checks = 0

        async def disconnected():
            nonlocal checks
            checks += 1
            if checks > 1:
                return True
            if market._sample:
                row = event(seq=seq)
                market._sample.observe(row, chart_stream.trade_event(row, now=MARKET_TIME), MARKET_TIME)
            q.put_nowait({"symbol": "MRVL", "type": "tick"})
            return False

        req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(chart_market_stream=market)), is_disconnected=disconnected)
        response = await charts.stream(req, "MRVL", "", enabled)
        events = [json.loads(item.split("data: ")[1]) async for item in response.body_iterator]
        assert len(events) == 1
        if enabled and seq is None:
            assert events[0]["provisional_size"] is None
            assert events[0]["provisional_size_issue"] == "missing_sequence"
            assert events[0]["provisional_sequence_counts"] == {
                "minute": MARKET_TIME, "integer": 0, "missing": 1, "other": 0}
        elif enabled:
            assert events[0]["provisional_size"]["shares"] == 100
            assert "provisional_size_issue" not in events[0]
            assert "provisional_sequence_counts" not in events[0]
        else:
            assert "provisional_size" not in events[0]
            assert "provisional_size_issue" not in events[0]
            assert "provisional_sequence_counts" not in events[0]
        assert market._sample is None and not market._clients

    asyncio.run(scenario(False))
    asyncio.run(scenario(True))
    asyncio.run(scenario(True, None))


def test_missing_sequence_keeps_only_field_counts_through_minute_end():
    t = MARKET_TIME
    sample = chart_stream.SizeSample(1, frozenset(["MRVL", "QQQ"]), t)
    for row in (event(seq=2), event(), event(seq="4"), event(seq=5), event(symbol="QQQ", seq=1),
                event(at=t + 61, seq=6)):
        sample.observe(row, chart_stream.trade_event(row, now=row["date"]/1000), row["date"]/1000)
    assert sample.issue("MRVL", t+65) == "missing_sequence"
    assert sample.previous("MRVL", t+65) is None
    assert sample.sequence_counts("MRVL", t+65) == {"minute": t, "integer": 2, "missing": 1, "other": 1}
    assert sample.previous("QQQ", t+65)["prints"] == 1
    assert sample.sequence_counts("MRVL", t+125) == {"minute": t+60, "integer": 1, "missing": 0, "other": 0}
    sample.reset(t+130)
    assert sample.sequence_counts("MRVL", t+131) is None
