"""The Briefing's session timeline (GET /copilot/desk/session): today's regular session, its fills, phone pings, Radar
events and logged decisions, the time stops still ahead, the phone-ping counts, the prep and SPY/QQQ/VIX, composed
from readers that already exist. Owner-only, refused while the lab is off, read-only. No network."""

from datetime import UTC, datetime, timedelta
import json
from types import SimpleNamespace
import uuid

from sqlmodel import Session, select

from app.engine import day_replay
from app.engine.chart_feed import chart_feed
from app.engine.radar_store import RadarStore
from app.models import DayJournalEntry, PhonePing, PositionAlert, PositionAlertFeedback, PremarketPrep
from app.routers import copilot_desk, position_alerts, radar
from tests.test_browser_access import boundary, signin  # noqa: F401  (the shared access fixture)
from tests.test_copilot_desk import desk  # noqa: F401  (the desk app over the shared fixtures)
from tests.test_copilot_plans import APLD, NBIS, T0, WED, engine, quotes, time_stop  # noqa: F401  (fixtures)
from tests.test_today import RADAR_EVENT, ROTH, UUID_RE, buy, clock, marks  # noqa: F401  (fixtures)

OPEN = int(datetime(2026, 10, 21, 13, 30, tzinfo=UTC).timestamp())  # 9:30 New York
CLOSE = int(datetime(2026, 10, 21, 20, 0, tzinfo=UTC).timestamp())  # 16:00
at = lambda minutes: int((T0 + timedelta(minutes=minutes)).replace(tzinfo=UTC).timestamp())  # noqa: E731  (T0 is 10:00 New York)


def read(desk):  # noqa: F811
    response = desk.get("/copilot/desk/session")
    assert response.status_code == 200, response.text
    return response.json()


def ping(db, kind, minute, decision="sent", symbol="NBIS"):
    db.add(PhonePing(sender="position_alerts", source_id=f"{kind}-{minute}", kind=kind, rank=2, symbol=symbol, decision=decision,
                     title="t", body="b", decided_at=T0 + timedelta(minutes=minute)))


def test_a_quiet_day_is_the_session_and_the_indices(desk, quotes):  # noqa: F811
    assert read(desk)["realized_today"] == 0
    quotes["rows"] += [{"symbol": "SPY", "last": 580.1, "change_percentage": 0.42}, {"symbol": "QQQ", "last": 500.2, "change_percentage": -0.31},
                       {"symbol": "VIX", "last": 16.9, "change_percentage": 3.1}]
    body = read(desk)
    assert (body["phase"], body["open"], body["close"], body["day"]) == ("regular", OPEN, CLOSE, "2026-10-21")
    assert body["now"] == at(289)  # 14:49
    assert (body["events"], body["time_stops"], body["prep"]) == ([], [], None)
    assert body["pings"] == {"sent": 0, "held": 0, "cap": None}
    assert body["indices"] == [{"symbol": "SPY", "last": 580.1, "change_pct": 0.42}, {"symbol": "QQQ", "last": 500.2, "change_pct": -0.31},
                               {"symbol": "VIX", "last": 16.9, "change_pct": 3.1}]
    assert body["sections"]["radar"] == "off" and set(body["sections"].values()) <= {"ok", "off"}


def test_before_the_open_spy_and_qqq_read_the_premarket_trade_not_the_flat_quote(desk, quotes, clock, monkeypatch):  # noqa: F811
    """Tradier's quote has no premarket trade, so before the open its change is 0.00%. The bar reads the last premarket
    minute against the previous close instead; a symbol that has not traded yet is a dash, and VIX keeps its quote."""
    from app.ai import copilot_extended
    clock["t"] = int(datetime(2026, 10, 21, 13, 0, tzinfo=UTC).timestamp())  # 9:00 New York
    quotes["rows"] += [{"symbol": "SPY", "last": 580.0, "previous_close": 580.0, "change_percentage": 0.0},
                       {"symbol": "QQQ", "last": 500.0, "previous_close": 500.0, "change_percentage": 0.0},
                       {"symbol": "VIX", "last": 16.9, "change_percentage": 3.1}]
    minute = int(datetime(2026, 10, 21, 12, 55, tzinfo=UTC).timestamp())  # 8:55 New York
    bars = {"SPY": [{"time": minute, "open": 581.0, "high": 583.0, "low": 580.5, "close": 582.9, "volume": 1200}], "QQQ": []}
    monkeypatch.setattr(copilot_extended, "_bars", lambda symbol, day, now: bars[symbol])
    body = read(desk)
    assert body["phase"] == "pre"
    assert body["indices"] == [{"symbol": "SPY", "last": 580.0, "change_pct": 0.5}, {"symbol": "QQQ", "last": 500.0, "change_pct": None},
                               {"symbol": "VIX", "last": 16.9, "change_pct": 3.1}]


def test_the_days_events_in_time_order_and_the_time_stops_ahead(desk, engine, tmp_path, monkeypatch):  # noqa: F811
    path = tmp_path / "radar.sqlite"
    monkeypatch.setenv("RADAR_ENABLED", "true")
    monkeypatch.setenv("RADAR_STORE", str(path))
    store = RadarStore(path)
    store.append_event({**RADAR_EVENT, "kind": "gap_reversal"})  # yesterday's: not on today's strip
    store.append_event({**RADAR_EVENT, "event_id": "today-1", "kind": "gap_reversal", "session_date": "2026-10-21",
                        "first_seen_at": "2026-10-21T14:12:04.000Z"})
    store.append_event({**RADAR_EVENT, "event_id": "today-flag", "session_date": "2026-10-21",  # a rule flag: silent
                        "first_seen_at": "2026-10-21T14:13:04.000Z"})
    buy(engine, 500, minute=5)  # 10:05 New York, the journal's wall clock
    time_stop(engine, NBIS, "NBIS", due_minute=330)  # 15:30, still scheduled
    time_stop(engine, APLD, "APLD", client_id="card-2", due_minute=60, delivery="skipped")  # judged already
    with Session(engine) as db:
        ping(db, "giveback", 31)
        ping(db, "time_stop", 40, decision="over_cap")
        db.add(DayJournalEntry(operation_id="d1", day=WED, kind="decision", symbol="NBIS", text="Holding. Give-back fired at 10:31; plan says hold.",
                               created_at=T0 + timedelta(minutes=44)))
        db.add(DayJournalEntry(operation_id="d2", day=WED, kind="update", symbol="NBIS", text="not a decision", created_at=T0))
        db.add(PremarketPrep(day=WED, investigation_id=APLD, body="NBIS 100C expires Friday.", delivery="sent",
                             detected_at=T0 - timedelta(minutes=90)))
        db.commit()
    body = read(desk)
    events = [(e["kind"], e["text"]) for e in body["events"]]
    assert [e for e in events if e[0] != "radar"] == [
        ("fill", "Bought NBIS"), ("ping", "Give-back ping · NBIS"), ("decision", "NBIS · Holding")]
    assert body["events"][0]["at"] == day_replay._ny(datetime(2026, 10, 21, 10, 5))
    assert [e["at"] for e in body["events"]] == sorted(e["at"] for e in body["events"])
    [radar] = [e for e in body["events"] if e["kind"] == "radar"]
    assert (radar["symbol"], radar["at"]) == ("MU", at(12) + 4) and radar["text"] == "Radar · MU Gap reversal"
    assert body["time_stops"] == [{"symbol": "NBIS", "at": at(330), "clock": "15:30"}]
    assert body["pings"] == {"sent": 1, "held": 1, "cap": None}
    assert body["prep"] == {"at": at(-90), "line": "NBIS 100C expires Friday.", "lines": ["NBIS 100C expires Friday."],
                            "fallback": False, "path": f"/copilot-lab?investigation={APLD}"}
    with Session(engine) as db:
        assert len(db.exec(select(PhonePing)).all()) == 2  # read-only: no ping written
    # A ticker he does not follow is in no event, row or not (Since you looked counts these).
    with Session(engine) as db:
        db.add(DayJournalEntry(operation_id="f1", day=WED, kind="follow", symbol="NBIS", text="Not following", created_at=T0))
        db.commit()
    assert [e["symbol"] for e in read(desk)["events"]] == ["MU"]


def test_before_the_open_es_and_nq_from_yahoo_and_none_in_the_session(desk, quotes, clock, monkeypatch):  # noqa: F811
    """The pre-market futures line: ES and NQ from Yahoo's delayed quotes, only before the open; one failing symbol leaves
    the other, none is null (never zeros), and a read is kept a minute."""
    from app.engine import futures_line
    calls = []
    got = {"ES=F": {"last": 6012.5, "previous_close": 5990.0, "change_pct": 0.38, "at": 1},
           "NQ=F": {"last": 21050.25, "previous_close": 21100.0, "change_pct": -0.24, "at": 2}}

    def quote(yahoo):
        calls.append(yahoo)
        return got[yahoo]
    monkeypatch.setattr(futures_line, "_quote", quote)
    assert read(desk)["futures"] is None  # 14:49: the session is open
    assert calls == []
    clock["t"] = int(datetime(2026, 10, 21, 12, 30, tzinfo=UTC).timestamp())  # 8:30 New York
    body = read(desk)
    assert body["futures"] == {"source": "Yahoo, delayed ~10 min", "rows": [
        {"symbol": "ES", "last": 6012.5, "previous_close": 5990.0, "change_pct": 0.38, "at": 1},
        {"symbol": "NQ", "last": 21050.25, "previous_close": 21100.0, "change_pct": -0.24, "at": 2}]}
    read(desk)
    assert calls == ["ES=F", "NQ=F"]  # kept a minute
    futures_line.clear()
    got["NQ=F"] = None
    assert [r["symbol"] for r in read(desk)["futures"]["rows"]] == ["ES"]
    futures_line.clear()
    got["ES=F"] = None
    body = read(desk)
    assert body["futures"] is None and body["sections"]["futures"] == "unavailable"


def test_a_slow_yahoo_omits_its_symbol_within_the_wait(monkeypatch):
    """A Yahoo read slower than the line's wait is left out (the session read never waits past it); the other shows."""
    import threading
    import time
    from app.engine import futures_line
    release = threading.Event()

    def quote(yahoo):
        if yahoo == "NQ=F":
            release.wait(5)
        return {"last": 1.0, "previous_close": 1.0, "change_pct": 0.0, "at": 1}
    monkeypatch.setattr(futures_line, "_quote", quote)
    monkeypatch.setattr(futures_line, "WAIT_SECONDS", 0.3)
    futures_line.clear()
    started = time.monotonic()
    assert [r["symbol"] for r in futures_line.rows(1000.0)["rows"]] == ["ES"]
    assert time.monotonic() - started < 2
    release.set()
    futures_line.clear()


def test_a_yahoo_quote_is_its_last_trade_against_the_prior_close(monkeypatch):
    import pandas as pd
    from app.engine import futures_line

    class Ticker:
        def __init__(self, symbol):
            self.history_metadata = {}

        def history(self, **kwargs):
            assert kwargs["timeout"] == futures_line.TIMEOUT_SECONDS
            self.history_metadata = meta
            return bars
    import yfinance
    monkeypatch.setattr(yfinance, "Ticker", Ticker)
    bars = pd.DataFrame({"Close": [6000.0, 6006.0]}, index=pd.to_datetime([1_800_000_000, 1_800_000_060], unit="s", utc=True))
    meta = {"regularMarketPrice": 6010.0, "regularMarketTime": 1_800_000_100, "previousClose": 5980.0}
    assert futures_line._quote("ES=F") == {"last": 6010.0, "previous_close": 5980.0, "change_pct": 0.5, "at": 1_800_000_100}
    meta = {"regularMarketPrice": 6010.0, "regularMarketTime": pd.Timestamp(1_800_000_100, unit="s", tz="America/Chicago"),
            "previousClose": 5980.0}  # yfinance 1.8 hands the time back as a Timestamp
    assert futures_line._quote("ES=F")["at"] == 1_800_000_100
    meta = {"chartPreviousClose": 6006.0}  # no market price: the last minute's close and time
    assert futures_line._quote("ES=F") == {"last": 6006.0, "previous_close": 6006.0, "change_pct": 0.0, "at": 1_800_000_060}
    meta = {"regularMarketPrice": 6010.0, "regularMarketTime": 1}  # no prior close: nothing, never a zero change
    assert futures_line._quote("ES=F") is None


def test_before_the_open_and_a_closed_day(desk, clock, monkeypatch):  # noqa: F811
    clock["t"] = datetime(2026, 10, 21, 12, 30, tzinfo=UTC).timestamp()  # 8:30 New York
    body = read(desk)
    assert (body["phase"], body["open"], body["close"]) == ("pre", OPEN, CLOSE)
    monkeypatch.setattr(copilot_desk, "_hours", lambda day: {"status": "closed"})
    body = read(desk)
    assert (body["phase"], body["open"], body["close"]) == ("closed", None, None)


def test_realized_today_sums_the_trades_closed_today_in_new_york(desk, engine):  # noqa: F811
    from app.models import Fill, Trade
    from app.routers.fills import _rebuild_trades
    with Session(engine) as db:
        for n, (day, minute) in enumerate(((21, 5), (20, 5)), start=700):  # one closed today, one yesterday
            for side, price, hour in (("buy_to_open", 310, 10), ("sell_to_close", 450, 11)):
                db.add(Fill(id=uuid.UUID(int=n * 10 + hour), account_id=ROTH, ticker="MU", instrument_type="option", side=side,
                            contracts=1, price=price, executed_at=datetime(2026, 10, day, hour, minute),
                            raw_email_id=f"gmail:{n}-{hour}", option_type="call", strike=100, expiration=datetime(2026, 10, 23).date()))
        db.commit()
        _rebuild_trades(db, "test")
        db.commit()
        closed = {t.closed_at.day: float(t.realized_pnl) for t in db.exec(select(Trade).where(Trade.ticker == "MU")).all()}
    assert set(closed) == {20, 21} and closed[21] != 0
    body = read(desk)
    assert body["realized_today"] == round(closed[21], 2) and body["sections"]["realized"] == "ok"


def test_one_failing_source_leaves_the_rest(desk, engine, monkeypatch):  # noqa: F811
    buy(engine, 500)

    def broken(*_args, **_kwargs):
        raise RuntimeError("boom")
    monkeypatch.setattr(copilot_desk, "_hours", broken)
    monkeypatch.setattr(chart_feed, "quote_rows", broken)
    body = read(desk)
    assert (body["sections"]["hours"], body["sections"]["indices"], body["sections"]["phase"]) == ("unavailable",) * 3
    assert (body["open"], body["phase"], body["indices"]) == (None, None, [])
    assert [e["kind"] for e in body["events"]] == ["fill"] and body["sections"]["fills"] == "ok"


def test_no_ids_out(desk, engine):  # noqa: F811
    buy(engine, 500)
    time_stop(engine, NBIS, "NBIS")
    text = json.dumps(read(desk))
    assert UUID_RE.findall(text) == [] and "gmail:" not in text and "card-1" not in text


def sent(db, key, kind, minute, delivery="sent", answer=None, generation=0):
    alert = PositionAlert(account_id=ROTH, source_key=key, kind=kind, generation=generation, trade_id=uuid.uuid4(),
                          contract=f"{'APLD' if key == 'gmail:501' else 'NBIS'} 10/23/26 100C", contracts=2, avg_cost=310,
                          delivery=delivery, detected_at=T0 + timedelta(minutes=minute))
    db.add(alert)
    if answer:
        db.flush()
        db.add(PositionAlertFeedback(alert_id=alert.id, rating=answer, version=1, created_at=T0, updated_at=T0))
    return str(alert.id)


def test_what_waits_on_an_answer_counts_as_proof_does(desk, engine, tmp_path, monkeypatch):  # noqa: F811
    nbis, apld = buy(engine, 500), buy(engine, 501, "APLD")
    with Session(engine) as db:
        waiting = sent(db, "gmail:500", "giveback", 31)
        answered = sent(db, "gmail:500", "hold_hour", 60, answer="already_aware")
        older = sent(db, "gmail:501", "expiry_final", -1200, delivery="unknown")
        sent(db, "gmail:501", "expiry_first", -1300, answer="prompted_review")  # answered before today: counted, not listed
        sent(db, "gmail:500", "giveback", 20, delivery="expired", generation=1)  # never sent: outside the proof's scope
        sent(db, "gmail:999", "giveback", -1400)  # its position left the journal: counted, not answerable here
        db.commit()
    path = tmp_path / "radar.sqlite"
    monkeypatch.setenv("RADAR_ENABLED", "true")
    monkeypatch.setenv("RADAR_STORE", str(path))
    store = RadarStore(path)
    version = {"rule_version": "radar-rules-v0"}
    store.append_event({**RADAR_EVENT, "event_id": "old-rules"})  # an earlier rule version: outside the proof's scope
    store.append_event({**RADAR_EVENT, **version, "event_id": "yesterday-rated"})
    store.append_event({**RADAR_EVENT, **version, "event_id": "yesterday-unrated", "first_seen_at": "2026-10-20T16:00:00.000Z"})
    store.append_event({**RADAR_EVENT, **version, "event_id": "today-1", "session_date": "2026-10-21", "first_seen_at": "2026-10-21T14:12:04.000Z"})
    store.append_feedback("yesterday-rated", "useful", "2026-10-20T20:00:00Z")

    body = read(desk)["to_answer"]
    assert body["alerts"]["count"] == 3
    assert [(r["id"], r["trade_id"], r["symbol"], r["kind"], r["today"]) for r in body["alerts"]["rows"]] == [
        (answered, nbis, "NBIS", "hold_hour", True), (waiting, nbis, "NBIS", "giveback", True), (older, apld, "APLD", "expiry_final", False)]
    assert body["alerts"]["rows"][0]["feedback"]["rating"] == "already_aware" and body["alerts"]["rows"][1]["feedback"] is None
    assert body["radar"]["count"] == 2
    assert [(r["event_id"], r["symbol"], r["kind"], r["today"], r["rating"]) for r in body["radar"]["rows"]] == [
        ("today-1", "MU", "vs sector", True, None), ("yesterday-unrated", "MU", "vs sector", False, None)]

    # The same answers move the counts, through the routes the trade page and the Radar feed save with.
    desk.app.include_router(position_alerts.router, prefix="/trades")
    desk.app.include_router(radar.router, prefix="/radar")
    assert desk.put(f"/trades/{nbis}/phone-alerts/{waiting}/feedback", json={"rating": "too_late", "base_version": 0}).status_code == 200
    assert desk.post("/radar/events/today-1/feedback", json={"rating": "too_late"}).status_code == 200
    body = read(desk)["to_answer"]
    assert (body["alerts"]["count"], body["radar"]["count"]) == (2, 1)
    assert body["radar"]["rows"][0]["rating"] == "too_late"


def test_nothing_to_answer_while_radar_is_off(desk):  # noqa: F811
    body = read(desk)
    assert body["to_answer"] == {"alerts": {"count": 0, "rows": []}, "radar": None}
    assert (body["sections"]["alerts_to_answer"], body["sections"]["radar_to_rate"]) == ("ok", "off")


def test_refused_while_the_lab_is_off(desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(copilot_desk.copilot, "settings", lambda: SimpleNamespace(enabled=False))
    assert desk.get("/copilot/desk/session").status_code == 503


def test_assistant_sessions_cannot_reach_it(boundary, monkeypatch):  # noqa: F811
    boundary.patch.setenv("COPILOT_ENABLED", "true")
    monkeypatch.setattr(chart_feed, "quote_rows", lambda symbols: ([], None, None))
    monkeypatch.setattr(copilot_desk, "_hours", lambda day: None)
    owner = boundary.owner.get("/copilot/desk/session")
    assert owner.status_code == 200, owner.text
    assert signin(boundary).status_code == 200
    assert boundary.public.get("/copilot/desk/session").status_code == 403
