"""Chart data integrity, request sharing, and private journal marker boundaries."""

from concurrent.futures import ThreadPoolExecutor
import json
import threading
import time
from datetime import date, datetime, time as wall_time, timedelta, timezone
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import update
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app.database import get_session
from app.engine import chart_feed as feed_module
from app.engine.chart_feed import ChartFeed, ChartFeedError
from app.engine.chart_math import CLOCK_NOTE, ET, chart_bars, indicators, market_day, normalize_bars, session_part
from app.engine.symbol_info_tradier import SymbolEvents
from app.models import Account, ChartSettingsRecord, Fill
from app.routers import charts


def minute(at, close=100, volume=10):
    stamp = int(datetime.fromisoformat(at).replace(tzinfo=ET).timestamp())
    return {"time": stamp, "end_time": stamp + 60, "open": close, "high": close + 1, "low": close - 1, "close": close, "volume": volume}


@pytest.mark.parametrize("date,utc_hour", [("2026-07-06", 13), ("2026-11-02", 14)])
def test_hour_buckets_obey_new_york_dst_and_do_not_mix_sessions(date, utc_hour):
    raw = [minute(f"{date}T{t}", p) for t, p in [("09:29", 80), ("09:30", 100), ("10:29", 110), ("10:30", 120), ("16:00", 130)]]
    regular = chart_bars(raw, [], "1h", "regular")
    extended = chart_bars(raw, [], "1h", "extended")
    assert len(regular) == 2
    assert regular[0]["open"] == 100
    assert regular[0]["close"] == 110
    assert regular[0]["volume"] == 20
    assert datetime.fromtimestamp(regular[0]["time"], timezone.utc).hour == utc_hour
    assert [b for b in extended if not b["extended"]][0]["open"] == 100
    assert len(extended) == 4


def test_vwap_is_minute_weighted_and_resets_at_regular_open():
    raw = [minute("2026-09-28T09:00", 10, 10000), minute("2026-09-28T09:30", 100, 10),
           minute("2026-09-28T09:31", 110, 30), minute("2026-09-28T16:01", 900, 10000),
           minute("2026-09-29T09:30", 200, 1)]
    one = chart_bars(raw, [], "1m", "extended")
    five = chart_bars(raw, [], "5m", "extended")
    assert one[0]["vwap"] is None
    assert one[2]["vwap"] == pytest.approx(107.5)
    assert five[1]["vwap"] == one[2]["vwap"]
    assert one[3]["vwap"] is None
    assert one[4]["vwap"] == 200


def test_vwap_standard_deviation_is_the_volume_weighted_spread_of_minute_prices():
    # Typical prices (H + L + C) / 3 equal the close here. 09:30: 100 x 10; 09:31: 110 x 30.
    # VWAP 107.5; variance (10 x 100^2 + 30 x 110^2) / 40 - 107.5^2 = 11,575 - 11,556.25 = 18.75.
    raw = [minute("2026-09-28T09:00", 10, 10000), minute("2026-09-28T09:30", 100, 10),
           minute("2026-09-28T09:31", 110, 30), minute("2026-09-28T16:01", 900, 10000)]
    one = chart_bars(raw, [], "1m", "extended")
    five = chart_bars(raw, [], "5m", "extended")
    assert one[0]["vwap_sd"] is None and one[3]["vwap_sd"] is None  # none outside the regular session
    assert one[1]["vwap_sd"] == 0
    assert one[2]["vwap_sd"] == pytest.approx(18.75 ** 0.5)
    assert five[1]["vwap_sd"] == one[2]["vwap_sd"]  # a resampled candle carries its last minute's
    assert chart_bars([], [{"time": 0, "end_time": 1, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}], "1D", "regular")[0]["vwap_sd"] is None


def test_wilder_rsi_matches_published_reference_sequence_and_warmup_is_null():
    closes = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28, 46.00, 46.03]
    out = indicators([{"close": close} for close in closes])
    assert all(b["rsi"] is None for b in out[:14])
    assert out[14]["rsi"] == pytest.approx(70.464135, abs=0.000001)
    assert out[15]["rsi"] == pytest.approx(66.249619, abs=0.000001)
    assert out[16]["rsi"] == pytest.approx(66.480942, abs=0.000001)
    assert all(b["ema20"] is None for b in out)
    assert indicators([{"close": 100}] * 16)[-1]["rsi"] == 50


def test_normalization_rejects_bad_prices_and_deduplicates_updated_candle():
    first = {"timestamp": 1790693820, "open": 100, "high": 102, "low": 99, "close": 101, "volume": 10}
    out = normalize_bars([first, {**first, "close": 102}, {**first, "timestamp": 10, "high": 90},
                          {**first, "timestamp": 20, "close": "nan"}, {**first, "timestamp": 30, "volume": -1}])
    assert len(out) == 1 and out[0]["close"] == 102


def test_daily_and_weekly_keep_provider_daily_ohlc_and_do_not_use_extended_minutes():
    daily = normalize_bars([{"date": "2026-09-28", "open": 100, "high": 120, "low": 90, "close": 110, "volume": 10},
                            {"date": "2026-09-29", "open": 110, "high": 130, "low": 100, "close": 125, "volume": 20}], daily=True)
    assert chart_bars([minute("2026-09-29T17:00", 999)], daily, "1D", "extended")[-1]["close"] == 125
    week = chart_bars([], daily, "1W", "extended")[0]
    assert (week["open"], week["high"], week["low"], week["close"], week["volume"]) == (100, 130, 90, 125, 30)
    assert week["vwap"] is None


HALF_DAY = date(2025, 11, 28)  # Tradier: "Market closes early at 13:00"
HALF_HOURS = {"date": "2025-11-28", "status": "open", "open": 570, "close": 780, "description": "Market closes early at 13:00", "source": "tradier"}


def test_older_half_day_ends_regular_session_vwap_and_buckets_at_13_00():
    raw = [minute(f"2025-11-28T{t}", p, v) for t, p, v in [("09:30", 100, 10), ("12:59", 110, 30), ("13:00", 120, 1000),
                                                          ("16:59", 130, 5), ("17:00", 140, 5)]]
    calendar = {HALF_DAY: HALF_HOURS}
    regular = chart_bars(raw, [], "1h", "regular", calendar)
    assert [datetime.fromtimestamp(b["time"], ET).strftime("%H:%M") for b in regular] == ["09:30", "12:30"]
    assert datetime.fromtimestamp(regular[-1]["end_time"], ET).strftime("%H:%M") == "13:00"
    assert regular[-1]["close"] == 110 and regular[-1]["vwap"] == pytest.approx((100 * 10 + 110 * 30) / 40)
    extended = chart_bars(raw, [], "1h", "extended", calendar)
    post = [b for b in extended if b["extended"]]
    # The 13:00 closing print is postmarket; trading ends four hours after the close.
    assert [datetime.fromtimestamp(b["time"], ET).strftime("%H:%M") for b in post] == ["13:00", "16:00"]
    assert datetime.fromtimestamp(post[-1]["end_time"], ET).strftime("%H:%M") == "17:00"
    assert all(b["vwap"] is None for b in post) and 140 not in [b["close"] for b in extended]
    # Without the calendar the clock rule would call 13:00-15:59 regular trading.
    assert chart_bars(raw, [], "1h", "regular")[-1]["close"] == 120


def test_calendar_classifies_regular_extended_and_closed_days():
    def at(clock):
        return datetime.fromisoformat(f"2025-11-28T{clock}").replace(tzinfo=ET)

    assert session_part(at("04:00"), HALF_HOURS) == ("pre", 240, 570)
    assert session_part(at("12:59"), HALF_HOURS) == ("regular", 570, 780)
    assert session_part(at("13:00"), HALF_HOURS) == ("post", 780, 1020)
    assert session_part(at("17:00"), HALF_HOURS) is None
    assert session_part(at("13:00")) == ("regular", 570, 960)
    holiday = {"date": "2025-11-27", "status": "closed", "open": None, "close": None, "description": "Thanksgiving", "source": "tradier"}
    thursday = [minute("2025-11-27T10:00")]
    assert chart_bars(thursday, [], "5m", "extended", {date(2025, 11, 27): holiday}) == []
    assert session_part(datetime(2025, 11, 27, 10, tzinfo=ET), holiday) is None


def test_market_day_sends_the_same_windows_to_the_browser():
    half = market_day(HALF_DAY, HALF_HOURS)
    def stamp(clock):
        return int(datetime.fromisoformat(f"2025-11-28T{clock}").replace(tzinfo=ET).timestamp())

    assert half["sessions"] == [{"part": "pre", "start": stamp("04:00"), "end": stamp("09:30")},
                                {"part": "regular", "start": stamp("09:30"), "end": stamp("13:00")},
                                {"part": "post", "start": stamp("13:00"), "end": stamp("17:00")}]
    assert (half["status"], half["source"], half["note"]) == ("open", "tradier", None)
    closed = market_day(date(2025, 11, 27), {"status": "closed", "open": None, "close": None, "description": "Market is closed for Thanksgiving Day", "source": "tradier"})
    assert closed["sessions"] == [] and closed["description"] == "Market is closed for Thanksgiving Day"
    unknown = market_day(date(2025, 11, 27), None)
    assert unknown["status"] == "unknown" and unknown["note"] == CLOCK_NOTE and len(unknown["sessions"]) == 3


@pytest.fixture
def provider(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(feed_module.time, "time", lambda: clock[0])
    # 10:00 New York today, so today's session has started whenever the suite runs.
    opened = datetime.combine(datetime.now(ET).date(), wall_time(10), ET)

    class MarketHours(datetime):
        @classmethod
        def now(cls, tz=None):
            return opened.astimezone(tz)

    monkeypatch.setattr(feed_module, "datetime", MarketHours)
    monkeypatch.setattr(feed_module.tradier, "TRADIER_API_KEY", "test-secret")
    monkeypatch.setattr(feed_module.tradier, "TRADIER_BASE_URL", "https://api.tradier.com")
    calls = []
    status = [200]
    today = datetime.now(ET).date().isoformat()

    def get(url, params, headers, timeout):
        calls.append((url, params))
        assert headers["Authorization"] == "Bearer test-secret"
        if "timesales" in url:
            candle = minute(f"{today}T09:30")
            payload = {"series": {"data": {**candle, "timestamp": candle["time"]}}}
        elif "history" in url:
            payload = {"history": {"day": {"date": today, "open": 100, "high": 101, "low": 99, "close": 100, "volume": 100}}}
        else:
            payload = {"quotes": {"quote": {"symbol": "SPY", "type": "etf", "last": 100, "trade_date": 1000000,
                                                "prevclose": 98, "close": 99, "high": 102, "low": 98,
                                                "week_52_high": 120, "week_52_low": 80}}}
        return httpx.Response(status[0], json=payload, request=httpx.Request("GET", url))

    monkeypatch.setattr(feed_module.market_http, "get", get)
    return ChartFeed(), calls, clock, status


def test_five_panels_share_history_and_poll_only_recent_data(provider):
    feed, calls, clock, _ = provider
    frames = ["1m", "5m", "15m", "1h", "1D"]
    data = feed.workspace("SPY", frames, ["QQQ", "SPY"], "extended")
    assert len(calls) == 4  # today, the whole daily series (once per date), the daily tail and quotes
    quote = data["quotes"][0]
    assert quote["regular_close"] == 99
    assert quote["instrument_type"] == "etf"
    assert (quote["day_low"], quote["day_high"], quote["week_52_low"], quote["week_52_high"]) == (98, 102, 80, 120)
    feed.workspace("SPY", frames, ["SPY", "QQQ"], "regular")
    assert len(calls) == 4  # completed minutes use SIP history
    clock[0] += 16
    feed.workspace("SPY", frames, ["SPY", "QQQ"], "regular")
    assert len(calls) == 6  # current minute history + one batch of quotes
    clock[0] += 60
    feed.workspace("SPY", frames, ["SPY", "QQQ"], "regular")
    assert len(calls) == 9  # the daily tail is due again; the series is not read twice in a date, and no Tradier historical request


def test_workspace_uses_todays_calendar_and_discloses_when_it_is_missing(provider):
    feed, calls, _, _ = provider
    today = datetime.now(ET).date()

    class Calendar:
        def hours(self, day):
            assert day == today
            return {"date": today.isoformat(), "status": "open", "open": 570, "close": 780, "description": "Market closes early at 13:00", "source": "tradier"}

    data = feed.workspace("SPY", ["5m"], [], "regular", calendar=Calendar())
    regular = [s for s in data["market"]["sessions"] if s["part"] == "regular"][0]
    assert datetime.fromtimestamp(regular["end"], ET).strftime("%H:%M") == "13:00"
    assert data["market"]["note"] is None
    assert data["panels"]["5m"]["bars"][0]["extended"] is False
    missing = feed.workspace("SPY", ["5m"], [], "regular")
    assert missing["market"]["status"] == "unknown" and missing["market"]["note"] == CLOCK_NOTE
    assert "issues" in missing and not missing["issues"]  # disclosed, not reported as stale data


def test_before_four_am_today_is_not_requested_so_quotes_and_daily_bars_still_load(provider, monkeypatch):
    """Tradier answers a start in the future with HTTP 400 ("start: must be before
    now"), which used to cool down every chart read from midnight to 04:00 New York."""
    feed, calls, clock, _ = provider
    moment = [datetime(2026, 10, 1, 0, 10, tzinfo=ET)]

    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment[0].astimezone(tz)

    monkeypatch.setattr(feed_module, "datetime", Fixed)
    data = feed.workspace("SPY", ["5m", "1D"], ["QQQ"], "extended")
    assert [url.rsplit("/", 1)[-1] for url, _ in calls] == ["history", "history", "quotes"]  # daily tail, daily series, quotes
    assert data["panels"]["5m"]["bars"] == [] and data["panels"]["1D"]["bars"] and data["quotes"]
    assert data["issues"] == [] and data["intraday_as_of"] is None
    clock[0] += 16
    moment[0] = datetime(2026, 10, 1, 4, 0, 30, tzinfo=ET)
    feed.workspace("SPY", ["5m", "1D"], ["QQQ"], "extended")
    assert calls[3][0].endswith("/timesales") and calls[3][1]["start"] == "2026-10-01 04:00"


@pytest.mark.parametrize("levels,expected", [(False, 17), (True, 19)])
def test_three_symbol_layout_from_two_tabs_stays_within_the_chart_budget(provider, levels, expected):
    """MRVL (five panels) plus SPY and QQQ held by panels, refreshed every 15 s by two tabs."""
    feed, calls, clock, _ = provider
    watchlist = ["SPY", "QQQ", "MRVL", "NVDA"]
    stored = (lambda symbol, day: None) if levels else None
    per_minute = []
    for _minute in range(3):
        start = len(calls)
        for _refresh in range(4):
            for _tab in range(2):
                feed.workspace("MRVL", ["5m", "15m", "1h", "1D", "1m"], watchlist, "extended", stored_session=stored)
                feed.workspace("SPY", ["5m", "1h"], [], "extended", quotes=False, stored_session=stored)
                feed.workspace("QQQ", ["15m"], [], "extended", quotes=False, stored_session=stored)
            clock[0] += 15.01
        per_minute.append(len(calls) - start)
    # Each 15 s: three minute reads and one quote batch; MRVL's daily bars once a minute.
    # Held symbols never read quotes, and the second tab is served from the shared cache.
    # Automatic levels (C2.3) also read SPY's and QQQ's daily bars once a minute; the previous session comes from disk.
    assert per_minute[1:] == [expected, expected]
    # The first minute adds each symbol's whole daily series, read once per date.
    assert max(per_minute) <= 22 < 60  # about a third of the chart budget; Tradier allows 120
    assert sum("quotes" in url for url, _ in calls) == 12
    assert {params["symbol"] for url, params in calls if "timesales" in url} == {"MRVL", "SPY", "QQQ"}


def test_provider_failure_retains_previous_data_with_original_timestamp(provider):
    feed, calls, clock, status = provider
    path, params = "/v1/markets/quotes", {"symbols": "SPY"}
    original, stamp, issue = feed.read(path, params, 15)
    clock[0] += 16
    status[0] = 429
    result, retained_stamp, issue = feed.read(path, params, 15)
    assert result == original and retained_stamp == stamp
    assert "allowance" in issue
    feed.read(path, params, 15)
    assert len(calls) == 2
    with pytest.raises(ChartFeedError, match="cooling down"):
        feed.read(path, {"symbols": "AAPL"}, 15)
    clock[0] += 59
    feed.read(path, params, 15)
    clock[0] += 2
    status[0] = 200
    feed.read(path, params, 15)
    assert len(calls) == 3  # cooldown reads cannot extend the original deadline


def test_provider_timeout_backs_off_only_that_request(provider):
    feed, calls, clock, status = provider
    path = "/v1/markets/quotes"
    status[0] = 504
    with pytest.raises(ChartFeedError, match="could not load"):
        feed.read(path, {"symbols": "SPY"}, 15)
    status[0] = 200
    feed.read(path, {"symbols": "NBIS"}, 15)  # other symbols keep loading
    clock[0] += 10
    with pytest.raises(ChartFeedError, match="unavailable"):
        feed.read(path, {"symbols": "SPY"}, 15)
    assert len(calls) == 2
    clock[0] += 6
    feed.read(path, {"symbols": "SPY"}, 15)  # retried attempts cannot extend the backoff
    assert len(calls) == 3


def _held(monkeypatch, status=200):
    """A provider that holds each request until released: ``(inside, release, calls)``."""
    inside, release, calls = threading.Semaphore(0), threading.Event(), []

    def get(url, params, headers, timeout):
        calls.append((url, params))
        inside.release()
        assert release.wait(5)
        return httpx.Response(status, json={"quotes": {"quote": {"symbol": params.get("symbols"), "last": 1}}},
                              request=httpx.Request("GET", url))

    monkeypatch.setattr(feed_module.market_http, "get", get)
    return inside, release, calls


def test_different_requests_are_read_side_by_side(provider, monkeypatch):
    """A copilot round's reads, the alert monitors and the Charts tab ask for different things at once: none of them
    waits for another's provider call (one lock across every call used to queue them one behind the other)."""
    feed, _, _, _ = provider
    inside, release, calls = _held(monkeypatch)
    with ThreadPoolExecutor(2) as pool:
        reads = [pool.submit(feed.read, "/v1/markets/quotes", {"symbols": s}, 15) for s in ("SPY", "NBIS")]
        assert inside.acquire(timeout=2) and inside.acquire(timeout=2)  # both requests are with the provider together
        release.set()
        assert [r.result(timeout=2)[0]["quotes"]["quote"]["symbol"] for r in reads] == ["SPY", "NBIS"]
    assert len(calls) == 2


def test_at_most_four_provider_calls_go_out_at_once(provider, monkeypatch):
    """The connection pool (eight) is shared with the alert monitors' quote reads: the feed never takes more than half."""
    feed, _, _, _ = provider
    inside, release, calls = _held(monkeypatch)
    symbols = [f"S{i}" for i in range(feed_module.PROVIDER_SLOTS + 1)]
    with ThreadPoolExecutor(len(symbols)) as pool:
        reads = [pool.submit(feed.read, "/v1/markets/quotes", {"symbols": s}, 15) for s in symbols]
        for _ in range(feed_module.PROVIDER_SLOTS):
            assert inside.acquire(timeout=2)
        assert not inside.acquire(timeout=0.2) and len(calls) == feed_module.PROVIDER_SLOTS  # the fifth waits for a slot
        release.set()
        assert [r.result(timeout=2)[0]["quotes"]["quote"]["symbol"] for r in reads] == symbols
    assert len(calls) == len(symbols)


def test_a_read_that_waited_for_a_slot_counts_its_backoff_from_its_own_call(provider, monkeypatch):
    feed, _, clock, _ = provider
    inside, release, calls = _held(monkeypatch, status=504)
    symbols = [f"S{i}" for i in range(feed_module.PROVIDER_SLOTS + 1)]
    with ThreadPoolExecutor(len(symbols)) as pool:
        reads = [pool.submit(feed.read, "/v1/markets/quotes", {"symbols": s}, 15) for s in symbols]
        for _ in range(feed_module.PROVIDER_SLOTS):
            assert inside.acquire(timeout=2)
        time.sleep(0.1)  # the fifth has reserved its call and waits for a slot
        clock[0] += 20  # longer than the 15 s backoff
        release.set()
        for read in reads:
            with pytest.raises(ChartFeedError, match="could not load"):
                read.result(timeout=2)
    waited = calls[-1][1]["symbols"]
    with pytest.raises(ChartFeedError, match="unavailable"):  # still inside its own backoff, so not sent again
        feed.read("/v1/markets/quotes", {"symbols": waited}, 15)
    assert len(calls) == len(symbols)


def test_a_request_already_in_flight_is_joined_not_sent_twice(provider, monkeypatch):
    from app.engine.chart_timing import collected
    feed, _, _, _ = provider
    inside, release, calls = _held(monkeypatch)

    def second():
        with collected() as parts:
            return feed.read("/v1/markets/quotes", {"symbols": "SPY"}, 15), parts

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(feed.read, "/v1/markets/quotes", {"symbols": "SPY"}, 15)
        assert inside.acquire(timeout=2)
        joined = pool.submit(second)
        time.sleep(0.2)
        release.set()
        (data, stamp, issue), parts = joined.result(timeout=2)
        assert (data, stamp, issue) == first.result(timeout=2)
    assert len(calls) == 1 and parts["tradier_queue"] >= 100  # it waited for the read in flight, then took its result


def test_a_joined_request_that_fails_reports_the_failure_without_sending_again(provider, monkeypatch):
    feed, _, clock, _ = provider
    inside, release, calls = _held(monkeypatch, status=504)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(feed.read, "/v1/markets/quotes", {"symbols": "SPY"}, 15)
        assert inside.acquire(timeout=2)
        joined = pool.submit(feed.read, "/v1/markets/quotes", {"symbols": "SPY"}, 15)
        time.sleep(0.2)
        release.set()
        with pytest.raises(ChartFeedError, match="could not load"):
            first.result(timeout=2)
        with pytest.raises(ChartFeedError, match="unavailable"):  # the request's backoff, as a read after it would see
            joined.result(timeout=2)
    assert len(calls) == 1 and not feed._flights


def test_chart_budget_bounds_rapid_symbol_changes_and_recovers(provider):
    feed, calls, clock, _ = provider
    for index in range(60):
        feed.read("/v1/markets/quotes", {"symbols": f"S{index}"}, 15)
    with pytest.raises(ChartFeedError) as exc:
        feed.read("/v1/markets/quotes", {"symbols": "NEXT"}, 15)
    assert exc.value.code == "rate_limited"
    assert len(calls) == 60
    clock[0] += 61
    feed.read("/v1/markets/quotes", {"symbols": "NEXT"}, 15)
    assert len(calls) == 61


def test_missing_key_and_denied_access_do_not_fall_back_to_other_feeds(provider, monkeypatch):
    feed, calls, _, status = provider
    monkeypatch.setattr(feed_module.tradier, "TRADIER_API_KEY", "")
    with pytest.raises(ChartFeedError) as exc:
        feed.workspace("SPY", ["1m"], [], "regular")
    assert exc.value.code == "not_configured" and not calls
    monkeypatch.setattr(feed_module.tradier, "TRADIER_API_KEY", "test-secret")
    status[0] = 403
    with pytest.raises(ChartFeedError, match="refused"):
        feed.workspace("SPY", ["1m"], [], "regular")
    assert len(calls) == 1


@pytest.fixture
def route_client(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        account = Account(id=UUID(int=1), name="Charts test", type="individual", last4="9876")
        db.add(account)
        for i, when in enumerate(("2026-09-29T09:20", "2026-09-29T09:32", "2026-09-29T10:01"), start=1):
            db.add(Fill(id=UUID(int=10 + i), account_id=account.id, ticker="SPY", side="buy_to_open", instrument_type="option",
                        option_type="put", price=250, contracts=1, executed_at=datetime.fromisoformat(when), raw_email_id=f"charts:{i}"))
        db.commit()
    app = FastAPI()
    app.include_router(charts.router, prefix="/charts")

    def session():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_session] = session

    def fake_workspace(*_, **__):
        return {"panels": {"5m": {"bars": chart_bars([minute("2026-09-29T09:30"), minute("2026-09-29T10:00")], [], "5m", "regular"), "markers": []}}}

    monkeypatch.setattr(charts.chart_feed, "workspace", fake_workspace)
    # Earnings come from the cache only; no key here, so none are read.
    monkeypatch.setattr(charts.symbol_info_tradier, "symbol_events", SymbolEvents(root=tmp_path, spawn=lambda work: None))
    monkeypatch.setattr(charts.symbol_info_tradier.tradier, "TRADIER_API_KEY", "")
    with TestClient(app) as client:
        yield client
    engine.dispose()


def test_fill_markers_use_new_york_time_and_preserve_option_identity(route_client):
    response = route_client.get("/charts/workspace?symbol=SPY&intervals=5m&session=regular")
    assert response.status_code == 200
    data = response.json()
    assert len(data["fills"]) == 2  # the 9:20 fill is outside the visible session
    markers = data["panels"]["5m"]["markers"]
    assert len(markers) == 2
    assert markers[0]["time"] == minute("2026-09-29T09:30")["time"]
    assert "put" in markers[0]["label"] and "price" not in markers[0]


def test_workspace_json_matches_fastapi_encoding_and_keeps_opt_in_timing(route_client, monkeypatch):
    # Serialized in the worker thread, not by FastAPI on the event loop: same JSON.
    odd = {"id": UUID(int=7), "at": datetime(2026, 9, 29, 9, 30), "pair": (1.5, None), "name": "Café"}
    bars = chart_bars([minute("2026-09-29T09:30")], [], "5m", "regular")
    monkeypatch.setattr(charts.chart_feed, "workspace", lambda *_, **__: {"panels": {"5m": {"bars": bars, "markers": []}}, "odd": odd})
    response = route_client.get("/charts/workspace?symbol=MRVL&intervals=5m&session=regular&timing=1")
    assert response.status_code == 200 and response.headers["content-type"] == "application/json"
    assert "total;dur=" in response.headers["server-timing"]
    assert response.json()["odd"] == {"id": str(UUID(int=7)), "at": "2026-09-29T09:30:00", "pair": [1.5, None], "name": "Café"}
    assert response.json()["panels"]["5m"]["bars"] == json.loads(json.dumps(bars))
    assert "server-timing" not in route_client.get("/charts/workspace?symbol=MRVL&intervals=5m&session=regular").headers
    monkeypatch.setattr(charts.chart_feed, "workspace", lambda *_, **__: {"panels": {"5m": {"bars": bars, "markers": []}}, "odd": {UUID(int=8): 1}})
    assert route_client.get("/charts/workspace?symbol=MRVL&intervals=5m&session=regular").json()["odd"] == {str(UUID(int=8)): 1}


def test_history_route_identifies_window_and_returns_bounded_old_markers(route_client, monkeypatch):
    bars = chart_bars([minute("2026-09-29T09:30"), minute("2026-09-29T10:00")], [], "5m", "regular")
    before = bars[-1]["end_time"] + 1
    monkeypatch.setattr(charts.chart_history, "page", lambda symbol, interval, session, cursor, limit, continuation: {
        "symbol": symbol, "interval": interval, "session": session, "before": cursor, "limit": limit,
        "bars": bars, "older_cursor": bars[0]["time"], "exhausted": False, "continuation": None,
        "warmup": "ready", "source": "alpaca_sip", "price_basis": "split_adjusted", "issue": None,
    })
    response = route_client.get(f"/charts/history?symbol=SPY&interval=5m&session=regular&before={before}")
    assert response.status_code == 200
    result = response.json()
    assert result["before"] == before and result["older_cursor"] == bars[0]["time"]
    assert [m["id"] for m in result["markers"]] == ["00000000-0000-0000-0000-00000000000c", "00000000-0000-0000-0000-00000000000d"]
    assert route_client.get(f"/charts/history?symbol=SPY&interval=5m&session=regular&before={before}&limit=1201").status_code == 422


def test_workspace_route_loads_symbols_held_by_panels_without_their_quotes(route_client, monkeypatch):
    calls = []

    def fake_workspace(symbol, frames, watchlist, session, calendar=None, quotes=True, stored_session=None, volume_profile=None):
        calls.append((symbol, frames, watchlist, quotes))
        assert stored_session == charts.chart_history.stored  # every symbol gets its automatic levels
        assert volume_profile == charts.chart_history.volume_profile  # and its relative volume
        if symbol == "BAD":
            raise ChartFeedError("Tradier could not load these charts.")
        bars = chart_bars([minute("2026-09-29T09:30"), minute("2026-09-29T10:00")], [], "5m", "regular")
        return {"panels": {f: {"bars": bars, "markers": []} for f in frames}, "fetched_at": {"intraday": 1}, "intraday_as_of": 2,
                "issues": [], "adjustment": {"basis": "split_adjusted"}, "quotes": [{"symbol": symbol}] if quotes else []}

    monkeypatch.setattr(charts.chart_feed, "workspace", fake_workspace)
    data = route_client.get("/charts/workspace?symbol=MRVL&intervals=5m,1D&watchlist=NVDA&session=regular&extras=SPY:5m.1h,BRK.B:15m").json()
    assert calls == [("MRVL", ["5m", "1D"], ["NVDA"], True), ("SPY", ["5m", "1h"], [], False), ("BRK.B", ["15m"], [], False)]
    assert set(data["extras"]) == {"SPY", "BRK.B"} and set(data["extras"]["SPY"]["panels"]) == {"5m", "1h"}
    assert data["extras"]["SPY"]["fetched_at"] == {"intraday": 1} and "quotes" not in data["extras"]["SPY"]
    # Fill markers are per symbol: the seeded SPY fills mark the held SPY panel, not MRVL's.
    assert len(data["extras"]["SPY"]["panels"]["5m"]["markers"]) == 2 and not data["fills"]
    # A held symbol that fails leaves the main charts and the other held symbol intact.
    data = route_client.get("/charts/workspace?symbol=MRVL&intervals=5m&session=regular&extras=SPY:5m,BAD:5m").json()
    assert data["panels"]["5m"]["bars"] and data["extras"]["SPY"]["panels"]["5m"]["bars"]
    assert data["extras"].pop("BAD") | {"earnings": None} == {"panels": {}, "fetched_at": {}, "intraday_as_of": None,
                                                         "issues": ["Tradier could not load these charts."], "adjustment": None, "auto_levels": None, "rvol": None,
                                                         "fills_truncated": False, "earnings": None, "positions": []}
    # Every symbol on screen carries its earnings (C2.5), even one whose candles failed.
    assert data["earnings"]["state"] == "unavailable" and data["extras"]["SPY"]["earnings"]["source"] == "Tradier corporate calendar"


def test_held_symbol_discloses_when_its_fill_markers_are_capped(route_client, monkeypatch):
    db = next(route_client.app.dependency_overrides[get_session]())
    for i in range(1001):  # one more than the marker cap, all inside the 09:30-10:05 window
        db.add(Fill(id=UUID(int=5000 + i), account_id=UUID(int=1), ticker="QQQ", side="buy_to_open", instrument_type="stock",
                    price=500, contracts=1, executed_at=datetime.fromisoformat("2026-09-29T09:31") + timedelta(seconds=i), raw_email_id=f"qqq:{i}"))
    db.commit()
    bars = chart_bars([minute("2026-09-29T09:30"), minute("2026-09-29T10:00")], [], "5m", "regular")
    monkeypatch.setattr(charts.chart_feed, "workspace", lambda symbol, frames, *_, **__: {
        "panels": {f: {"bars": bars, "markers": []} for f in frames}, "fetched_at": {}, "intraday_as_of": None, "issues": [], "adjustment": None, "quotes": []})
    data = route_client.get("/charts/workspace?symbol=MRVL&intervals=5m&session=regular&extras=QQQ:5m,SPY:5m").json()
    assert data["fills_truncated"] is False
    assert data["extras"]["QQQ"]["fills_truncated"] is True and data["extras"]["SPY"]["fills_truncated"] is False
    assert data["extras"]["QQQ"]["panels"]["5m"]["markers"]  # the newest 1,000 are still drawn


@pytest.mark.parametrize("extras", ["SPY:5m,QQQ:5m,IWM:5m,AAPL:5m,NVDA:5m", "MRVL:5m", "SPY:", "SPY:2m", "SPY:5m.15m.1h.4h.1D.1m", "../x:5m"])
def test_workspace_route_refuses_more_than_five_symbols_or_bad_held_panels(route_client, extras):
    assert route_client.get(f"/charts/workspace?symbol=MRVL&intervals=5m&extras={extras}").status_code == 422


@pytest.mark.parametrize("query", ["symbol=../../secret", "intervals=1s", "session=overnight", "intervals=", "watchlist=" + ",".join(f"S{i}" for i in range(31))])
def test_route_rejects_unsupported_requests(route_client, query):
    assert route_client.get(f"/charts/workspace?{query}").status_code == 422


def test_chart_settings_save_only_on_top_of_the_revision_they_were_based_on(route_client):
    assert route_client.get("/charts/settings").json() == {"revision": 0, "data": None, "updated_at": None}
    desktop = {"watchlist": ["SPY"], "levels": {"SPY": [{"id": "a", "price": 500.25, "label": "Desktop"}]}}
    first = route_client.put("/charts/settings", json={"base_revision": 0, "data": desktop})
    assert first.status_code == 200 and first.json()["revision"] == 1 and first.json()["data"] == desktop
    # A second device loads revision 1 and saves: revision 2.
    phone = {**desktop, "levels": {"SPY": [*desktop["levels"]["SPY"], {"id": "b", "price": 501, "label": "Phone"}]}}
    assert route_client.put("/charts/settings", json={"base_revision": 1, "data": phone}).json()["revision"] == 2
    # The first device still thinks it is on revision 1: refused, with the phone's copy to merge.
    stale = route_client.put("/charts/settings", json={"base_revision": 1, "data": {"watchlist": ["QQQ"]}})
    assert stale.status_code == 409
    detail = stale.json()["detail"]
    assert detail["code"] == "revision_conflict" and detail["current"]["revision"] == 2 and detail["current"]["data"] == phone
    # So is a second "first save", and a revision from the future.
    assert route_client.put("/charts/settings", json={"base_revision": 0, "data": {}}).status_code == 409
    assert route_client.put("/charts/settings", json={"base_revision": 7, "data": {}}).status_code == 409
    saved = route_client.get("/charts/settings").json()
    assert saved["revision"] == 2 and saved["data"] == phone and saved["updated_at"]


def test_chart_settings_keep_saved_layouts_whole_and_return_them_with_a_refused_save(route_client):
    def layout(name, **changes):
        return {"id": f"id-{name}", "name": name, "layout": "multi", "intervals": ["5m", "15m", "1h", "1D", "1m"],
                "panelSymbols": [None, None, "SPY", None, "QQQ"], "smallSize": "normal", "linkRange": False, **changes}

    desk = {"levels": {"SPY": [{"id": "a", "price": 500.25, "label": "Desk"}]},
            "layouts": [layout("0DTE SPY", intervals=["1m", "5m", "15m", "30m", "1h"], linkRange=True), layout("Names")]}
    saved = route_client.put("/charts/settings", json={"base_revision": 0, "data": desk}).json()
    assert saved["data"] == desk and route_client.get("/charts/settings").json()["data"] == desk  # held-symbol nulls included
    # Another device renames a layout and saves a third; the first device's stale save is refused with all of it.
    phone = {**desk, "layouts": [desk["layouts"][0], {**desk["layouts"][1], "name": "Names (phone)"}, layout("Scalp", layout="single")]}
    assert route_client.put("/charts/settings", json={"base_revision": 1, "data": phone}).json()["revision"] == 2
    stale = route_client.put("/charts/settings", json={"base_revision": 1, "data": {**desk, "layouts": [layout("Desk only")]}})
    assert stale.status_code == 409
    assert stale.json()["detail"]["current"]["data"]["layouts"] == phone["layouts"]
    assert route_client.get("/charts/settings").json()["data"] == phone
    # The most layouts the page keeps (twelve) are a sliver of the size limit.
    twelve = {"layouts": [layout(f"Layout {n}") for n in range(12)]}
    assert len(json.dumps(twelve, separators=(",", ":")).encode()) < charts.SETTINGS_BYTES // 50


def test_chart_settings_save_reports_the_revision_it_wrote_not_a_later_one(route_client, monkeypatch):
    assert route_client.put("/charts/settings", json={"base_revision": 0, "data": {"device": "phone"}}).json()["revision"] == 1
    # Another device saves between this request's commit and its response.
    commit, raced = Session.commit, []

    def commit_then_race(self):
        commit(self)
        if not raced:
            raced.append(True)
            with Session(self.get_bind()) as other:
                other.execute(update(ChartSettingsRecord).values(revision=3, data_json='{"device":"tablet"}'))
                other.commit()

    monkeypatch.setattr(Session, "commit", commit_then_race)
    saved = route_client.put("/charts/settings", json={"base_revision": 1, "data": {"device": "desktop"}}).json()
    assert (saved["revision"], saved["data"]) == (2, {"device": "desktop"})
    assert route_client.get("/charts/settings").json()["revision"] == 3  # the later save is still there to conflict with


def test_chart_settings_save_keeps_top_level_fields_it_leaves_out(route_client):
    # A newer build saves drawings; a tab still on an older build knows nothing about them.
    trend = {"id": "t", "kind": "trend", "points": [{"time": 1789392750, "price": 250.5}, {"time": 1789410750, "price": 252}],
             "color": "#67d5eb", "width": 2, "drawn_on": "2026-10-02", "extendLeft": False, "extendRight": True}
    newer = {"watchlist": ["SPY"], "levels": {}, "drawings": {"SPY": [trend]}, "magnet": True}
    assert route_client.put("/charts/settings", json={"base_revision": 0, "data": newer}).status_code == 200
    older = route_client.put("/charts/settings", json={"base_revision": 1, "data": {"watchlist": ["SPY", "QQQ"], "levels": {}}})
    assert older.status_code == 200 and older.json()["data"]["drawings"] == {"SPY": [trend]}
    assert route_client.get("/charts/settings").json()["data"] == {**newer, "watchlist": ["SPY", "QQQ"]}
    # Saving a field empty clears it; a refused save lends nothing.
    assert route_client.put("/charts/settings", json={"base_revision": 2, "data": {"drawings": {}}}).json()["data"]["drawings"] == {}
    assert route_client.put("/charts/settings", json={"base_revision": 2, "data": {"magnet": False}}).status_code == 409
    saved = route_client.get("/charts/settings").json()
    assert saved["revision"] == 3 and saved["data"] == {**newer, "watchlist": ["SPY", "QQQ"], "drawings": {}}


@pytest.mark.parametrize("body", [{"base_revision": -1, "data": {}}, {"base_revision": 0, "data": []}, {"base_revision": 0}, {"data": {}}])
def test_chart_settings_reject_malformed_saves(route_client, body):
    assert route_client.put("/charts/settings", json=body).status_code == 422
    assert route_client.get("/charts/settings").json()["revision"] == 0


def test_chart_settings_refuse_oversized_documents(route_client):
    huge = {"levels": {"SPY": [{"id": str(i), "price": 1, "label": "x" * 30} for i in range(12_000)]}}
    response = route_client.put("/charts/settings", json={"base_revision": 0, "data": huge})
    assert response.status_code == 413 and response.json()["detail"]["code"] == "too_large"
    assert route_client.get("/charts/settings").json()["revision"] == 0


# --- the options levels layer (C4.4) and the strike ladder (C4.5) -----------


def test_options_levels_join_the_automatic_levels_before_they_merge():
    from app.engine.chart_levels import Level
    weekdays = [date(2026, 8, 3) + timedelta(days=i) for i in range(56)]
    daily = normalize_bars([{"date": d.isoformat(), "open": 100, "high": 101, "low": 99, "close": 100, "volume": 10}
                            for d in weekdays if d.weekday() < 5], daily=True)
    asked = []

    def options(symbol, spot):
        asked.append((symbol, spot))
        return [Level("call_wall", "Call wall", 101.1, "calculated", None, "tradier")], {"state": "ready"}

    feed = ChartFeed()
    found = feed._levels("SPY", date(2026, 9, 28), [], daily, {}, None, lambda *_: None, {}, options, True)
    # The latest price is the last daily close when today has no minutes yet.
    assert asked == [("SPY", 100)]
    # ATR 2, so a band of 0.2: the wall 0.1 above the prior day's high is one zone with it.
    zone = next(z for z in found["zones"] if any(m["kind"] == "call_wall" for m in z["members"]))
    assert {"call_wall", "prior_day_high"} <= {m["kind"] for m in zone["members"]}
    assert found["options"] == {"state": "ready"} and found["auto"] is True
    # With the automatic levels hidden, the options levels merge only among themselves.
    alone = feed._levels("SPY", date(2026, 9, 28), [], daily, {}, None, lambda *_: None, {}, options, False)
    assert [[m["kind"] for m in z["members"]] for z in alone["zones"]] == [["call_wall"]]
    assert alone["auto"] is False and "prior_day" not in alone["missing"]


def test_workspace_route_asks_options_for_the_main_scope_and_the_held_nearest(route_client, monkeypatch):
    seen, asked = [], []

    def fake_workspace(symbol, frames, watchlist, session, **kwargs):
        seen.append((symbol, kwargs.get("auto")))
        kwargs["extra_levels"](symbol, 100.0)
        return {"panels": {}, "fetched_at": {}, "intraday_as_of": None, "issues": [], "adjustment": None, "quotes": []}

    class Options:
        def chart(self, symbol, layer, spot):
            asked.append((symbol, layer.measure, layer.scope, layer.signed, spot))
            return [], {}

    monkeypatch.setattr(charts.chart_feed, "workspace", fake_workspace)
    monkeypatch.setattr(charts, "options_feed", Options())
    assert route_client.get("/charts/workspace?symbol=MRVL&intervals=5m&extras=SPY:5m&options=gamma.all.1&auto=0").status_code == 200
    assert seen == [("MRVL", False), ("SPY", False)]
    # Panels holding their own symbol read only its nearest expiration (SPY and QQQ 0DTE).
    assert asked == [("MRVL", "gamma", "all", True, 100.0), ("SPY", "gamma", "nearest", True, 100.0)]


def test_range_bands_join_the_zones_and_the_route_asks_for_them_on_every_symbol(route_client, monkeypatch):
    from app.engine.chart_levels import Level
    weekdays = [date(2026, 8, 3) + timedelta(days=i) for i in range(56)]
    daily = normalize_bars([{"date": d.isoformat(), "open": 100, "high": 101, "low": 99, "close": 100, "volume": 10}
                            for d in weekdays if d.weekday() < 5], daily=True)

    def bands(symbol, spot):
        return [Level("expected_move_high", "EM 0DTE high", 101.05, "calculated", None, "tradier", formed_at=1)], {"state": "ready"}

    priced = []

    def spy(symbol, spot):
        priced.append(spot)
        return bands(symbol, spot)

    found = ChartFeed()._levels("SPY", date(2026, 9, 28), [], daily, {}, None, lambda *_: None, {}, None, True, spy)
    # No minutes today: the bands get no price (never the last daily close), while other levels still use that close.
    assert priced == [None]
    zone = next(z for z in found["zones"] if any(m["kind"] == "expected_move_high" for m in z["members"]))
    assert {"expected_move_high", "prior_day_high"} <= {m["kind"] for m in zone["members"]}
    assert found["ranges"] == {"state": "ready"} and "options" not in found

    seen = []

    def fake_workspace(symbol, frames, watchlist, session, **kwargs):
        seen.append((symbol, kwargs.get("auto"), "extra_levels" in kwargs, kwargs.get("range_levels") is not None))
        return {"panels": {}, "fetched_at": {}, "intraday_as_of": None, "issues": [], "adjustment": None, "quotes": []}

    monkeypatch.setattr(charts.chart_feed, "workspace", fake_workspace)
    assert route_client.get("/charts/workspace?symbol=MRVL&intervals=5m&extras=SPY:5m&ranges=1&auto=0").status_code == 200
    assert seen == [("MRVL", False, False, True), ("SPY", False, False, True)]
    seen.clear()
    assert route_client.get("/charts/workspace?symbol=MRVL&intervals=5m&auto=0").status_code == 200
    assert seen == [("MRVL", None, False, False)]  # without a layer asked for, nothing to leave out


@pytest.mark.parametrize("options", ["gamma", "oi.year.0", "delta.week.0", "oi.week.yes"])
def test_workspace_route_refuses_a_malformed_options_layer(route_client, options):
    assert route_client.get(f"/charts/workspace?symbol=MRVL&intervals=5m&options={options}").status_code == 422


def test_ladder_route_checks_its_scope_and_passes_the_price(route_client, monkeypatch):
    calls = []
    monkeypatch.setattr(charts, "options_feed", type("Options", (), {"ladder": lambda self, *args: calls.append(args) or {"rows": []}})())
    assert route_client.get("/charts/options/spy/ladder?scope=all&signed=1&spot=660.5").json() == {"rows": []}
    assert calls == [("SPY", "all", True, 660.5)]
    assert route_client.get("/charts/options/BRK%2FB/ladder").status_code == 200  # a class share's slash
    assert route_client.get("/charts/options/SPY/ladder?scope=month").status_code == 422
    assert route_client.get("/charts/options/SPY/ladder?spot=-1").status_code == 422


def test_macro_route_accepts_five_symbols_and_skips_index_journal(route_client, monkeypatch):
    calls = []
    def workspace(symbol, intervals, watchlist, session, **kwargs):
        calls.append(symbol)
        return {"symbol": symbol, "panels": {i: {"bars": [], "markers": []} for i in intervals}, "issues": [],
                "fetched_at": {}, "intraday_as_of": None, "adjustment": None}
    monkeypatch.setattr(charts.chart_feed, "workspace", workspace)
    markers, positions = charts._markers, charts.chart_journal.positions
    def mark(db, symbol, panels):
        assert symbol not in ("VIX", "US10Y")
        return markers(db, symbol, panels)
    def position(db, symbol):
        assert symbol not in ("VIX", "US10Y")
        return positions(db, symbol)
    monkeypatch.setattr(charts, "_markers", mark)
    monkeypatch.setattr(charts.chart_journal, "positions", position)
    response = route_client.get("/charts/workspace?symbol=SPY&intervals=4h&extras=QQQ:4h,IWM:4h,VIX:4h,US10Y:4h")
    assert response.status_code == 200
    assert calls == ["SPY", "QQQ", "IWM", "VIX", "US10Y"]
    assert response.json()["extras"]["US10Y"]["positions"] == []


def test_index_main_keeps_independent_equity_calendar(route_client, monkeypatch):
    market = {"date": "2026-10-21", "status": "open", "sessions": [{"part": "regular", "start": 1, "end": 2}]}
    def workspace(symbol, intervals, watchlist, session, **kwargs):
        return {"symbol": symbol, "panels": {}, "issues": [], "fetched_at": {}, "intraday_as_of": None,
                "adjustment": None, "market": market if symbol == "SPY" else {"sessions": []}}
    monkeypatch.setattr(charts.chart_feed, "workspace", workspace)
    monkeypatch.setattr(charts.chart_calendar, "hours", lambda day: {"status": "open", "open": 570, "close": 960, "source": "tradier"})
    data = route_client.get("/charts/workspace?symbol=US10Y&intervals=4h&watchlist=SPY&extras=SPY:4h").json()
    assert data["market"]["sessions"] == []
    assert data["equity_market"]["sessions"][1]["part"] == "regular"
    assert data["extras"]["SPY"]["market"] == market

def test_workspace_timing_is_opt_in_and_does_not_change_payload(route_client):
    url = '/charts/workspace?symbol=SPY&intervals=5m&session=regular'
    plain = route_client.get(url)
    timed = route_client.get(url + '&timing=true')
    assert plain.status_code == timed.status_code == 200
    assert 'server-timing' not in plain.headers
    assert 'total;dur=' in timed.headers['server-timing']
    assert plain.json() == timed.json()


def test_prices_phase_defers_context_and_preserves_access(route_client, monkeypatch):
    calls = []
    original = charts.chart_feed.workspace

    def read(*args, **kwargs):
        calls.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(charts.chart_feed, "workspace", read)
    monkeypatch.setattr(charts, "_markers", lambda *a, **k: pytest.fail("prices must not read the journal"))
    response = route_client.get("/charts/workspace?symbol=SPY&intervals=5m&phase=prices&extras=QQQ:1h&options=oi.week.0")
    assert response.status_code == 200
    data = response.json()
    assert data["context_pending"] is True
    assert data["extras"] == {} and data["positions"] == [] and data["fills"] == []
    assert len(calls) == 1
    assert calls[0][0][0:3] == ("SPY", ["5m"], [])
    assert calls[0][1]["auto"] is False
    assert "stored_session" not in calls[0][1]
    assert route_client.get("/charts/workspace?phase=unknown").status_code == 422


def test_first_prices_match_full_candles_without_duplicate_minute_download(provider):
    feed, calls, _, _ = provider
    first = feed.workspace("SPY", ["5m"], [], "extended", quotes=False, auto=False)
    assert len(calls) == 1 and "timesales" in calls[0][0]
    full = feed.workspace("SPY", ["5m", "1D"], ["SPY", "QQQ"], "extended")
    assert first["panels"]["5m"] == full["panels"]["5m"]
    assert first["fetched_at"]["intraday"] == full["fetched_at"]["intraday"]
    assert first["adjustment"] == full["adjustment"]
    assert sum("timesales" in url for url, _ in calls) == 1


def test_workspace_uses_delayed_sip_and_pages_same_daily_feed_when_tradier_denies_access(route_client, monkeypatch):
    from app.engine import chart_fallback
    from app.engine.chart_splits import UNAVAILABLE

    today = datetime.now(ET).date()
    previous = today - timedelta(days=1)
    calls = []

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.combine(today, wall_time(11), ET).astimezone(tz)

    def denied(*args, **kwargs):
        raise ChartFeedError("Tradier refused access.", "access_denied")

    def read(path, params, ttl):
        calls.append((path, params))
        if path.endswith("/snapshots"):
            assert params == {"symbols": "QQQ,SPY", "feed": "delayed_sip"}
            return {"SPY": {"latestTrade": {"t": f"{today}T10:44:00-05:00", "p": 101}}}, 10, None
        if params["timeframe"] == "1Min":
            assert datetime.fromisoformat(params["end"]).time() == wall_time(10, 44)
            stamp = datetime.combine(today, wall_time(10, 43), ET)
            assert params["adjustment"] == "raw"
        else:
            assert params["adjustment"] == "split"
            stamp = datetime.combine(previous, wall_time(), ET)
        assert params["feed"] == "sip"
        return {"symbol": "SPY", "bars": [{"t": stamp.isoformat(), "o": 100, "h": 102, "l": 99, "c": 101, "v": 9}]}, 10, None

    monkeypatch.setattr(charts.alpaca, "alpaca_configured", lambda: True)
    monkeypatch.setattr(charts.chart_feed, "workspace", denied)
    monkeypatch.setattr(charts.chart_feed.splits, "get", lambda symbol: UNAVAILABLE)
    monkeypatch.setattr(charts.chart_calendar, "hours", lambda day: HALF_HOURS)
    monkeypatch.setattr(chart_fallback, "datetime", Clock)
    monkeypatch.setattr(chart_fallback.feed, "read", read)
    result = route_client.get("/charts/workspace?symbol=SPY&intervals=5m,1D,1W&watchlist=QQQ")
    assert result.status_code == 200
    data = result.json()
    assert data["provider"] == "Alpaca SIP" and data["delayed"]
    assert not data["issues"]
    assert all(panel["bars"][0]["source"] == "alpaca_sip" for panel in data["panels"].values())
    assert data["quotes"][0]["last"] == 101 and data["quotes"][0]["source"] == "Alpaca SIP"
    assert len(calls) == 3
    before = int(datetime.combine(today, wall_time(), ET).timestamp())
    page = route_client.get(f"/charts/history?symbol=SPY&interval=1D&session=extended&before={before}&provider=alpaca_sip")
    assert page.status_code == 200
    assert page.json()["bars"] == data["panels"]["1D"]["bars"]


def test_a_share_class_is_read_under_tradiers_slash_and_quoted_under_its_own_name(provider, monkeypatch):
    feed, _, _, _ = provider
    sent = []

    def get(url, params, headers, timeout):
        sent.append(params)
        body = {"quotes": {"quote": [{"symbol": "BRK/B", "type": "stock", "last": 500}, {"symbol": "SPY", "type": "etf", "last": 100}]}}
        return httpx.Response(200, json=body if "quotes" in url else {"series": None}, request=httpx.Request("GET", url))

    monkeypatch.setattr(feed_module.market_http, "get", get)
    rows, _, _ = feed.quote_rows(["SPY", "BRK.B"])
    assert sent[0]["symbols"] == "BRK/B,SPY" and {r["symbol"]: r["last"] for r in rows} == {"BRK.B": 500, "SPY": 100}
    feed.quote_rows(["SPY", "BRK.B"])
    assert len(sent) == 1  # one cached read
    assert [r["symbol"] for r in feed.quote_rows(["BRK/B"])[0]][:1] == ["BRK/B"]  # Charts' own spelling stays
    day = datetime.now(ET).date()
    feed.read("/v1/markets/timesales", feed._minutes_params("BRK.B", day), 15)
    assert sent[-1]["symbol"] == "BRK/B" and feed.peek_minutes("BRK.B", day) is not None
