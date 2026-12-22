"""get_fact_sheet: one symbol's price, volume, tape, implied move, catalysts, peers, record and position. Pure; no network."""
from datetime import datetime

from app.ai import copilot_fact_sheet as fs, copilot_tools
from app.ai.copilot_fixture import FixtureEvidence
from app.ai.copilot_tool_summary import summarize
from app.engine.chart_math import ET

NOW = datetime(2026, 11, 27, 10, 15, tzinfo=ET)
QUOTES = {"state": "ok", "quotes": {"NBIS": {"last": 90.0, "change_pct": -5.0, "trade_time": "t"},
                                    "SPY": {"change_pct": 0.3}, "QQQ": {"change_pct": 0.5}}}
CHART = {"state": "ok", "last": 90.0, "vwap": {"vwap": 92.0},
         "levels": {"atr": 3.0, "at": [], "above": [{"low": 91.0, "high": 91.5, "label": "VWAP-ish", "state": "tested"}],
                    "below": [{"low": 88.0, "high": 88.2, "label": "Prior day low", "state": "untested"}]},
         "rvol": {"state": "ready", "last_bar": 2.4},
         "quote": {"open": 91.0, "previous_close": 94.74, "day_high": 92.5, "day_low": 89.6, "volume": 5_000_000}}
FORECAST = {"source": "Tradier", "moves": [
    {"tags": ["nearest"], "expiration": "2026-11-28", "days": 1, "state": "ready", "strike": 90.0, "move": 2.7,
     "percent": 0.03, "iv": 0.9, "call": {"bid": 1.2, "ask": 1.5}, "put": {"bid": 1.3, "ask": 1.4}},
    {"tags": ["friday"], "expiration": "2026-12-04", "days": 7, "state": "too_wide", "reason": "no bid"}]}
CATALYSTS = {"state": "ok", "since": "11-26 16:00 ET", "sources": {"sec_filings": "ok", "halts": "unavailable: x", "headlines": "ok"},
             "items": [{"type": "headline", "title": "h"}, {"type": "filing", "form": "424B5"}, {"type": "headline", "title": "old"}],
             "unexplained_moves": []}
PEERS = {"peers": [{"symbol": "CRWV", "change_pct": -3.0}, {"symbol": "APLD", "change_pct": 1.0}, {"symbol": "X", "change_pct": None}]}
RECORD = {"state": "ok", "trades": 20, "win_rate": 0.4, "total_pnl": -900.0, "median_pnl": -40.0, "broke_cut_rule": 6,
          "small_sample": False, "setups": [{"setup": "gap_fade", "total_pnl": -500}, {"setup": "vwap_reclaim", "total_pnl": 300}],
          "top_mistakes": [{"mistake": "chased", "total_pnl": -200}, {"mistake": "held_past_cut", "total_pnl": -700}]}
BOOK = {"state": "ok", "positions": [
    {"symbol": "NBIS", "instrument": "option", "direction": "long", "quantity": 3, "avg_entry": 200.0, "mark": 130.0,
     "unrealized_usd": -210.0, "unrealized_pct": -35.0, "option": {"side": "call", "strike": 95.0, "expiry": "2026-11-28"},
     "_cut": 140.0},
    {"symbol": "CRWV", "instrument": "stock", "direction": "long", "quantity": 10}]}



def _entry(side, bucket, vs_vwap, dte, pnl):
    return {"side": side, "time_bucket": bucket, "vs_vwap_pct": vs_vwap, "dte_bucket": dte, "pnl": pnl, "pct": pnl / 2}


# Ten 0DTE calls at the open below VWAP (two won), one 1-3DTE call there, two puts there, and the rest elsewhere.
HISTORY = ([_entry("call", "open", -1.5, "0dte", 50.0 if i < 2 else -80.0) for i in range(10)]
           + [_entry("call", "open", -0.8, "1-3dte", 120.0), _entry("put", "open", -2.0, "0dte", 30.0),
              _entry("put", "open", -0.6, "4-7dte", -10.0), _entry("call", "open", 1.0, "0dte", 500.0),
              _entry("call", "mid", -1.5, "0dte", 900.0), _entry("call", None, None, None, -40.0)])


def _sheet(**over):
    parts = dict(quotes=QUOTES, chart=CHART, forecast=FORECAST, premarket=None, catalyst=CATALYSTS, peer=PEERS, mine=RECORD,
                 book=BOOK, history=HISTORY)
    return fs.assemble("NBIS", NOW, **{**parts, **over})


def test_every_section_reads_from_its_source():
    out = _sheet()
    assert out["state"] == "ok" and out["missing"] == [] and out["as_of"] == "2026-11-27T10:15-05:00"
    assert out["price"]["gap_pct"] == -3.95 and out["price"]["change_pct"] == -5.0 and out["price"]["volume"] == 5_000_000
    assert out["volume"]["rvol"] == 2.4 and "rvol" not in out["tape"]
    assert out["tape"]["vs_vwap_pct"] == -2.17 and out["tape"]["level_above"]["distance_pct"] == 1.11
    assert out["tape"]["level_below"]["distance_pct"] == -2.0
    near, friday = out["implied_move"]["expirations"]
    assert (near["move_pct"], near["call_spread_pct"], near["put_spread_pct"], near["iv"]) == (3.0, 22.2, 7.4, 90.0)
    assert friday == {"expiration": "2026-12-04", "days": 7, "tags": ["friday"], "state": "too_wide", "reason": "no bid"}
    assert out["catalysts"]["counts"] == {"filing": 1, "halt": 0, "headline": 2}
    assert out["catalysts"]["newest_primary"]["form"] == "424B5" and out["catalysts"]["newest_headline"]["title"] == "h"
    assert out["catalysts"]["unavailable"] == {"halts": "unavailable: x"}
    assert out["peers"] == {"market": {"SPY": 0.3, "QQQ": 0.5}, "up": 1, "of": 2, "median_pct": -1.0,
                            "leader": {"symbol": "APLD", "change_pct": 1.0}, "laggard": {"symbol": "CRWV", "change_pct": -3.0}}
    assert out["my_record"]["best_setup"]["setup"] == "vwap_reclaim" and out["my_record"]["worst_mistake"]["mistake"] == "held_past_cut"


def test_a_short_dated_red_option_carries_its_cut_line():
    (pos,) = _sheet()["position"]
    assert pos["cut_line"] == 140.0 and pos["mark_vs_cut_pct"] == -7.14 and pos["past_cut"] is True
    assert pos["days_to_expiry"] == 1 and pos["short_dated_red"] is True


def test_a_holiday_weekend_s_next_session_is_flagged_like_any_short_dated_option():
    from datetime import date
    book = {"state": "ok", "positions": [{**BOOK["positions"][0], "opened_at": "2026-12-24T09:40:00-05:00",
                                          "option": {"side": "call", "strike": 95.0, "expiry": expiry}}
                                         for expiry in ("2026-12-28", "2026-12-29")]}
    at = datetime.fromisoformat("2026-12-24T11:10:00-05:00")
    monday, tuesday = fs.position("NBIS", book, date(2026, 12, 24), ADDS, at)
    assert (monday["days_to_expiry"], monday.get("short_dated_red")) == (4, True)
    assert (tuesday["days_to_expiry"], tuesday.get("short_dated_red")) == (5, None)
    # "Cut or add?" reads the short-dated record for Monday's, in the leak spot 90 minutes in; Tuesday's has no such record.
    assert (monday["add_check"]["answer"], monday["add_check"].get("leak_spot")) == ("no", True)
    assert (tuesday["add_check"]["answer"], tuesday["add_check"].get("leak_spot")) == ("no_clear_record", None)


def test_a_longer_dated_or_green_option_is_not_flagged():
    book = {"state": "ok", "positions": [{**BOOK["positions"][0], "option": {"side": "call", "strike": 95.0, "expiry": "2026-12-18"},
                                          "_cut": None}, {**BOOK["positions"][0], "unrealized_pct": 4.0, "_cut": None}]}
    longer, green = _sheet(book=book)["position"]
    assert "short_dated_red" not in longer and "cut_line" not in longer and "short_dated_red" not in green


def test_a_failed_section_is_named_and_never_hides_the_rest():
    out = _sheet(forecast=None, catalyst={"state": "unavailable"}, book={"state": "unavailable"})
    assert out["state"] == "partial" and out["missing"] == ["position", "implied_move", "catalysts"]
    assert out["price"]["last"] == 90.0


def test_pre_market_volume_replaces_rvol_before_the_open():
    pace = {"state": "ok", "kind": "pre-market", "volume": 2000, "typical": 100, "pace_x": 20.0}
    out = _sheet(premarket=pace, chart={**CHART, "rvol": {"state": "waiting"}})
    assert out["volume"] == pace and out["tape"]["rvol_state"] == "waiting"


def test_fixture_is_simulated_and_reads_as_one_line():
    data = FixtureEvidence().get_fact_sheet("NBIS")
    assert data["simulated"] is True and data["note"] == fs.FIXTURE_NOTE and data["missing"] == []
    assert summarize("get_fact_sheet", data) == ("NBIS 94.35 -2.95%, gap -0.43%, RVOL 1.3, implied ±3.29% (1d), "
                                                 "1 filing or halt, 1 headline")


def test_the_tool_is_listed_and_kept_off_research_jobs():
    from app.ai import research_job
    assert "get_fact_sheet" in {t["name"] for t in copilot_tools.TOOLS}
    assert "journal" in copilot_tools.PROVENANCE["get_fact_sheet"][0]
    assert "get_fact_sheet" not in research_job.JOB_TOOLS
    assert copilot_tools.validate("get_fact_sheet", {"symbol": "nbis"}) == {"symbol": "NBIS"}


def test_desk_and_phone_prompts_read_the_fact_sheet_first_and_shape_a_deep_read():
    from app.ai import copilot, copilot_prompt as cp
    for job in (cp.DESK, cp.TELEGRAM):
        prompt = " ".join(cp.system_prompt(job).split())
        assert "call get_fact_sheet first" in prompt and 'is never answered with hold or wait' in prompt
        assert '"Deep read <symbol>" asks for the full read now' in prompt and "may run to 250 words" in prompt
    for job in (cp.PREP, cp.COMPANION, cp.DESK_READ):
        assert "get_fact_sheet" not in cp.system_prompt(job)
    assert "get_fact_sheet" in copilot.DEEP_TOOLS  # the read itself opens the deep turn's room


def test_the_fact_line_never_counts_a_failed_catalyst_feed_as_zero():
    line = summarize("get_fact_sheet", _sheet())
    assert line.startswith("NBIS 90 -5%, past cut line, gap -3.95%") and "catalysts partial" in line  # halts were down


def test_live_reads_share_one_deadline_and_a_slow_one_is_only_missing(monkeypatch):
    import threading
    from app.ai import copilot_extended
    from app.engine.options_feed import options_feed
    release = threading.Event()
    fixture = FixtureEvidence()

    class Slow(FixtureEvidence):
        def get_catalysts(self, symbol):  # a cold SEC ticker list
            release.wait(5)
            return fixture.get_catalysts(symbol)
    monkeypatch.setattr(fs, "READ_DEADLINE", 0.3)
    monkeypatch.setattr(fs, "live_book", lambda symbol: fixture.get_positions())
    monkeypatch.setattr(copilot_extended, "premarket_pace", lambda symbol, now: None)
    monkeypatch.setattr(options_feed, "forecast", lambda symbol, spot, earnings: FORECAST if spot == 94.35 else None)
    try:
        out = fs.live_sheet(Slow(), "NBIS")
    finally:
        release.set()
    assert out["missing"] == ["catalysts"] and out["implied_move"]["expirations"][0]["move_pct"] == 3.0
    assert out["price"]["last"] == 94.35 and out["my_record"]["trades"] == 14


def test_each_position_keeps_its_own_cut_line_and_the_symbol_is_read_ahead_of_the_book_limit(monkeypatch):
    """The same contract in two accounts at $100 and $200 keeps two cut lines, and 16 other open positions that sort
    first never push the symbol out of the read."""
    from datetime import date, timedelta
    from uuid import UUID
    from sqlalchemy.pool import StaticPool
    from sqlmodel import Session, SQLModel, create_engine
    import app.database
    from app.engine import quotes
    from app.engine.quotes import OptionQuoteResult
    from app.models import Account, Fill
    from app.routers.fills import _rebuild_trades
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    one, two = UUID(int=1), UUID(int=2)
    # Dated from today: an option that expired before the run is no longer an open position.
    today = date.today()
    bought = datetime.combine(today - timedelta(days=1), datetime.min.time()).replace(hour=10)
    call = {"option_type": "call", "strike": 95, "expiration": today + timedelta(days=1)}
    with Session(engine) as db:
        db.add(Account(id=one, name="Robinhood 1111", type="individual", last4="1111", broker="robinhood"))
        db.add(Account(id=two, name="Robinhood 2222", type="roth_ira", last4="2222", broker="robinhood"))
        db.add_all([Fill(id=UUID(int=10), account_id=one, ticker="NBIS", instrument_type="option", side="buy_to_open", contracts=1,
                         price=100, executed_at=bought, raw_email_id="fs:10", **call),
                    Fill(id=UUID(int=11), account_id=two, ticker="NBIS", instrument_type="option", side="buy_to_open", contracts=1,
                         price=200, executed_at=bought + timedelta(minutes=5), raw_email_id="fs:11", **call)])
        db.add_all([Fill(id=UUID(int=100 + i), account_id=one, ticker=f"A{i:02d}", instrument_type="stock", side="buy", contracts=1,
                         price=10, executed_at=bought - timedelta(days=6), raw_email_id=f"fs:{100 + i}") for i in range(16)])
        db.commit()
        _rebuild_trades(db, "test")
        db.commit()
    monkeypatch.setattr(app.database, "engine", engine)
    monkeypatch.setattr(quotes, "get_stock_quotes", lambda symbols: {s: 10.0 for s in symbols})
    monkeypatch.setattr(quotes, "option_mark", lambda req: (OptionQuoteResult(mid=1.0, last_price=1.0), 1792768320.0))
    book = fs.live_book("NBIS")
    assert sorted(p["_cut"] for p in book["positions"]) == [70.0, 140.0] and "incomplete" not in book
    rows = fs.position("NBIS", book, today)
    assert {(r["avg_entry"], r["cut_line"], r["past_cut"]) for r in rows} == {(100.0, 70.0, False), (200.0, 140.0, True)}
    engine.dispose()


def test_a_large_book_fits_the_result_with_the_risky_positions_first():
    risky = BOOK["positions"][0]
    calm = {**risky, "unrealized_pct": 5.0, "mark": 210.0, "_cut": None,
            "option": {"side": "put", "strike": 80.0, "expiry": "2027-01-15"}}
    book = {"state": "ok", "positions": [calm] * 14 + [risky]}
    long_title = "T" * 200
    catalyst = {**CATALYSTS, "items": [{"type": "headline", "title": long_title, "url": "https://x/" + "u" * 150,
                                        "reaction": {"move_15m_pct": 1.0, "volume_x": 2.0}, "backed_by": "none",
                                        "moved_before_pct": -2.5},
                                       {"type": "filing", "form": "8-K", "title": long_title, "detail": "Item 2.02, Item 9.01",
                                        "url": "https://y/" + "u" * 150, "reaction": {"move_15m_pct": 1.0, "volume_x": 2.0}}],
                "unexplained_moves": [{"at": "11-27 09:31 ET", "move_5m_pct": 2.0, "volume_x": 9.0}] * 3,
                "note": "n" * 120, "headlines_from": "11-27 08:00 ET", "unbacked_headlines": 12}
    full = [_entry(side, "mid", -1.5, dte, -33.33 if i % 3 else 77.77) for side in ("call", "put") for dte in fs.DTE_ORDER
            for i in range(9)]  # every days-to-expiry group on both sides
    out = _sheet(book=book, catalyst=catalyst, chart={**CHART, "delayed": True, "provider": "Alpaca SIP"}, history=full)
    assert len(out["like_now"]["calls"]["by_dte"]) == len(out["like_now"]["puts"]["by_dte"]) == 5
    text = copilot_tools.bounded(out)
    assert "[truncated]" not in text and len(text) <= copilot_tools.MAX_RESULT_CHARS
    assert len(out["position"]) == fs.MAX_POSITIONS_SHOWN and out["position"][0]["past_cut"] is True
    assert out["position_omitted"] == "9 more open positions in NBIS not shown"
    assert out["delayed"]["provider"] == "Alpaca SIP" and list(out)[:4] == ["symbol", "state", "as_of", "missing"]


def test_an_untagged_record_never_reads_as_zero_cut_rule_breaks():
    untagged = {**RECORD, "trades": 100, "tagged_trades": 0, "broke_cut_rule": 0, "top_mistakes": [],
                "note": "100 matching closed trade(s) have no AI tag; top_mistakes and broke_cut_rule cover tagged trades only."}
    rec = _sheet(mine=untagged)["my_record"]
    assert "broke_cut_rule" not in rec and rec["tagged_trades"] == 0 and "tagged trades only" in rec["note"]
    assert _sheet(mine={**RECORD, "tagged_trades": 20})["my_record"]["broke_cut_rule"] == 6


def test_a_tradier_outage_still_gives_the_quote_engines_price():
    fallback = {"state": "ok", "quotes": {}, "prices": {"NBIS": 88.5}, "source_note": "quote engine (60 s cache), price only: x"}
    out = _sheet(quotes=fallback, chart={"state": "unavailable"})
    assert out["price"] == {"last": 88.5, "source": "quote engine (60 s cache), price only: x"}


def test_an_old_option_chain_is_marked_stale_with_its_age():
    fresh, old = NOW.timestamp() - 120, NOW.timestamp() - 3600
    forecast = {**FORECAST, "moves": [{**FORECAST["moves"][0], "fetched_at": int(fresh)},
                                      {**FORECAST["moves"][0], "tags": ["friday"], "fetched_at": int(old)}]}
    near, friday = _sheet(forecast=forecast)["implied_move"]["expirations"]
    assert near["chain_age_min"] == 2 and "stale" not in near
    assert friday["chain_age_min"] == 60 and friday["stale"] is True


def test_like_now_is_his_record_on_entries_at_this_time_and_side_of_vwap():
    like = _sheet()["like_now"]  # 10:15 is "mid"; move the clock to the open to meet the history
    assert like["entered"] == "mid" and like["vs_vwap"] == "below" and like["calls"]["trades"] == 1
    like = fs.like_now(HISTORY, datetime(2026, 11, 27, 9, 45, tzinfo=ET), -2.17)
    assert (like["entered"], like["vs_vwap"], like["for"]) == ("open", "below", "now")
    calls = like["calls"]
    assert (calls["trades"], calls["win_rate"], calls["total_pnl"], calls["median_return_pct"]) == (11, 0.27, -420, -40)
    assert calls["by_dte"] == [{"dte": "0dte", "trades": 10, "total_pnl": -540, "win_rate": 0.2},  # not above VWAP
                               {"dte": "1-3dte", "trades": 1, "total_pnl": 120}]  # too few for a win rate
    assert calls["all_calls"] == {"trades": 14, "total_pnl": 940, "win_rate": 0.36}  # his whole side, context or not
    assert like["puts"] == {"trades": 2, "total_pnl": 20, "by_dte": [{"dte": "0dte", "trades": 1, "total_pnl": 30},
                                                                    {"dte": "4-7dte", "trades": 1, "total_pnl": -10}],
                            "all_puts": {"trades": 2, "total_pnl": 20}}
    assert "below VWAP" in like["note"]


def test_off_hours_like_now_is_the_open_without_vwap():
    like = fs.like_now(HISTORY, datetime(2026, 11, 27, 8, 0, tzinfo=ET), 3.0)
    assert (like["entered"], like["for"]) == ("open", "the next open") and "vs_vwap" not in like
    assert like["calls"]["trades"] == 12 and "VWAP" not in like["note"]
    assert fs.like_now(HISTORY, datetime(2026, 11, 28, 11, 0, tzinfo=ET), 3.0)["for"] == "the next open"  # a Saturday
    thanksgiving = fs.like_now(HISTORY, datetime(2026, 11, 26, 11, 0, tzinfo=ET), 3.0, session=False)  # the calendar's word
    assert (thanksgiving["entered"], thanksgiving["for"]) == ("open", "the next open") and "vs_vwap" not in thanksgiving


def test_the_live_sheet_asks_the_market_calendar_whether_the_session_is_open(monkeypatch):
    from app.ai import copilot_extended
    from app.engine.options_feed import options_feed
    seen = {}
    monkeypatch.setattr(options_feed, "forecast", lambda symbol, spot, _: None)  # no chain read from a test
    monkeypatch.setattr(copilot_extended, "phase", lambda now: "closed")  # a weekday holiday at 11:00
    monkeypatch.setattr(copilot_extended, "premarket_pace", lambda symbol, now: None)
    monkeypatch.setattr(fs, "cached_history", lambda: HISTORY)
    monkeypatch.setattr(fs, "live_book", lambda symbol: BOOK)
    monkeypatch.setattr(fs, "assemble", lambda *a, **k: seen.update(k) or {})
    evidence = FixtureEvidence()
    fs.live_sheet(evidence, "NBIS")
    assert seen["session"] is False and seen["history"] == HISTORY


def test_like_now_reads_first_entries_of_closed_long_options(monkeypatch):
    """One read: each closed long call or put by its first entry; a stale fill context counts as none, a first entry
    that sells to open is left out, and Webull is left out."""
    from datetime import date
    from uuid import UUID
    from sqlalchemy.pool import StaticPool
    from sqlmodel import Session, SQLModel, create_engine
    from app.engine.metric_versions import CONTEXT_VERSION
    from app.models import Account, Fill, FillMarketContext
    from app.routers.fills import _rebuild_trades
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    rh, wb = UUID(int=1), UUID(int=2)
    opt = {"instrument_type": "option", "strike": 95, "expiration": date(2026, 11, 20)}

    def fill(n, account, ticker, side, price, minute, option_type="call", contracts=1):
        return Fill(id=UUID(int=n), account_id=account, ticker=ticker, side=side, price=price, option_type=option_type,
                    contracts=contracts, executed_at=datetime(2026, 11, 20, 9, 30 + minute), raw_email_id=f"lk:{n}", **opt)

    def ctx(n, version, vs_vwap):
        return FillMarketContext(fill_id=UUID(int=n), data_source="alpaca_sip", fetched_at=datetime(2026, 11, 21),
                                 calculation_version=version, entry_time_bucket="open", entry_vs_vwap_pct=vs_vwap,
                                 dte_bucket="0dte")
    with Session(engine) as db:
        db.add(Account(id=rh, name="Robinhood 1111", type="individual", last4="1111", broker=None))
        db.add(Account(id=wb, name="Webull", type="individual", last4="2222", broker="webull"))
        db.add_all([fill(10, rh, "NBIS", "buy_to_open", 2.0, 1), fill(11, rh, "NBIS", "buy_to_open", 1.0, 5),
                    fill(12, rh, "NBIS", "sell_to_close", 3.0, 20, contracts=2),  # +$3 on two contracts bought at $2 and $1 (fills store dollars per contract)
                    fill(20, rh, "AMD", "buy_to_open", 2.0, 2, "put"), fill(21, rh, "AMD", "sell_to_close", 1.0, 10, "put"),
                    fill(30, wb, "TSLA", "buy_to_open", 2.0, 2), fill(31, wb, "TSLA", "sell_to_close", 5.0, 10),
                    ctx(10, CONTEXT_VERSION, -1.2), ctx(11, CONTEXT_VERSION, 3.0), ctx(20, "entry-context-v1", -1.0),
                    ctx(30, CONTEXT_VERSION, -1.0)])
        db.commit()
        _rebuild_trades(db, "test")
        db.commit()
        rows = sorted(fs.entry_history(db), key=lambda r: r["side"])
    engine.dispose()
    assert rows == [{"side": "call", "time_bucket": "open", "vs_vwap_pct": -1.2, "dte_bucket": "0dte", "pnl": 3.0, "pct": 100.0},
                    {"side": "put", "time_bucket": None, "vs_vwap_pct": None, "dte_bucket": None, "pnl": -1.0, "pct": -50.0}]


# Eight closed short-dated calls where he added 30% below cost and the added contracts lost $50 each.
ADDS = [{"closed_at": f"2026-11-{10 + i:02d}T15:00:00", "underlying": "AMD", "side": "call", "realized_pnl": -400.0,
         "source_fill_key": f"k{i}", "adds": [{"dte": 1, "below_cost_pct": 30.0, "minutes_held": 70, "premium": 100.0,
                                               "pnl": -50.0}]} for i in range(8)]


def test_cut_or_add_rows_carry_the_add_record_and_the_breakeven_floor():
    red = {**BOOK["positions"][0], "opened_at": "2026-11-27T09:40:00-05:00"}
    winner = {**red, "avg_entry": 100.0, "mark": 150.0, "unrealized_pct": 50.0, "_cut": 70.0, "_floor": 100.0}
    out = _sheet(book={"state": "ok", "positions": [red, winner]}, adds=ADDS)
    loser, won = out["position"]
    assert loser["add_check"]["answer"] == "no" and "lost $400 across 8 positions" in loser["add_check"]["headline"]
    assert "leak_spot" not in loser["add_check"]  # held 35 minutes, not over an hour
    assert "add_check" not in won and won["breakeven_floor"] == 100.0 and won["above_floor"] is True
    held = _sheet(book={"state": "ok", "positions": [{**red, "opened_at": "2026-11-27T08:00:00-05:00"}]}, adds=ADDS)
    assert held["position"][0]["add_check"]["leak_spot"] is True
    # The record unread, or no opening time: nothing is invented.
    assert "add_check" not in _sheet(book={"state": "ok", "positions": [red]})["position"][0]
    assert "add_check" not in _sheet(book=BOOK, adds=ADDS)["position"][0]
    text = copilot_tools.bounded(out)
    assert "[truncated]" not in text


def test_the_day_call_shows_only_while_on_and_says_it_is_paper():
    view = {"enabled": True, "day": "2026-11-27", "calls": [{"call": "risk_off", "time_et": "09:45", "read": "r" * 400}],
            "record": {"days": 3, "scored": 4, "right": 1, "hit_rate": 0.25}}
    call = _sheet(day_call=view)["day_call"]
    assert call["call"] == "risk_off" and call["at_et"] == "09:45" and len(call["read"]) == fs.DAY_CALL_READ_CHARS
    assert call["paper_record"] == {"scored": 4, "right": 1, "hit_rate": 0.25} and "never a reason to hold" in call["note"]
    for off in (None, {**view, "enabled": False}, {**view, "calls": []}):
        out = _sheet(day_call=off)
        assert "day_call" not in out and out["missing"] == []


def test_the_prompt_answers_cut_or_add_with_his_rules_first():
    from app.ai import copilot_prompt
    for job in ("desk", "telegram"):
        text = copilot_prompt.PROMPTS[job]
        assert '"Cut or add?"' in text and "past_cut means the cut line" in text and "never a reason" in text


def test_add_history_reads_closed_multi_entry_options_from_the_journal():
    """Two buys, the second below cost, sold together: one add whose own contracts' P&L is first in, first out. A
    single-entry trade and Webull are left out."""
    from datetime import date
    from uuid import UUID
    from sqlalchemy.pool import StaticPool
    from sqlmodel import Session, SQLModel, create_engine
    from app.models import Account, Fill
    from app.routers.fills import _rebuild_trades
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    rh, wb = UUID(int=1), UUID(int=2)
    opt = {"instrument_type": "option", "strike": 95, "expiration": date(2026, 11, 21), "option_type": "call"}

    def fill(n, account, ticker, side, price, minute, contracts=1):
        return Fill(id=UUID(int=n), account_id=account, ticker=ticker, side=side, price=price, contracts=contracts,
                    executed_at=datetime(2026, 11, 20, 9, 30 + minute), raw_email_id=f"ad:{n}", **opt)
    with Session(engine) as db:
        db.add(Account(id=rh, name="Robinhood 1111", type="individual", last4="1111", broker=None))
        db.add(Account(id=wb, name="Webull", type="individual", last4="2222", broker="webull"))
        db.add_all([fill(10, rh, "NBIS", "buy_to_open", 200.0, 1), fill(11, rh, "NBIS", "buy_to_open", 100.0, 20),
                    fill(12, rh, "NBIS", "sell_to_close", 120.0, 25, contracts=2),
                    fill(20, rh, "AMD", "buy_to_open", 200.0, 1), fill(21, rh, "AMD", "sell_to_close", 100.0, 9),
                    fill(30, wb, "TSLA", "buy_to_open", 200.0, 1), fill(31, wb, "TSLA", "buy_to_open", 100.0, 5),
                    fill(32, wb, "TSLA", "sell_to_close", 50.0, 9, contracts=2)])
        db.commit()
        _rebuild_trades(db, "test")
        db.commit()
        rows = fs.add_history(db)
    engine.dispose()
    assert len(rows) == 1 and rows[0]["underlying"] == "NBIS" and rows[0]["realized_pnl"] == -60.0
    (add,) = rows[0]["adds"]
    assert (add["dte"], add["below_cost_pct"], add["minutes_held"], add["pnl"]) == (1, 50.0, 19, 20.0)


def test_a_large_book_under_cost_with_the_add_record_and_day_call_still_fits():
    """Six under-cost positions shown, full catalysts and base rates, the add record on each and a day call: the add
    headlines give way from the safest row up, so nothing is cut mid-JSON and day_call survives."""
    risky = {**BOOK["positions"][0], "opened_at": "2026-11-27T08:00:00-05:00"}
    calm = {**risky, "unrealized_pct": -5.0, "mark": 190.0, "_cut": None,
            "option": {"side": "put", "strike": 80.0, "expiry": "2027-01-15"}}
    catalyst = {**CATALYSTS, "items": [{"type": "headline", "title": "T" * 200, "url": "https://x/" + "u" * 150},
                                       {"type": "filing", "form": "8-K", "title": "T" * 200, "url": "https://y/" + "u" * 150}],
                "note": "n" * 120}
    full = [_entry(side, "mid", -1.5, dte, -33.33 if i % 3 else 77.77) for side in ("call", "put") for dte in fs.DTE_ORDER
            for i in range(9)]
    view = {"enabled": True, "calls": [{"call": "risk_off", "time_et": "09:45", "read": "r" * 400}],
            "record": {"scored": 4, "right": 1, "hit_rate": 0.25}}
    out = _sheet(book={"state": "ok", "positions": [calm] * 14 + [risky]}, catalyst=catalyst, history=full, adds=ADDS,
                 day_call=view)
    text = copilot_tools.bounded(out)
    assert "[truncated]" not in text and len(text) <= copilot_tools.MAX_RESULT_CHARS
    assert out["day_call"]["call"] == "risk_off" and len(out["like_now"]["calls"]["by_dte"]) == 5
    first = out["position"][0]
    assert first["past_cut"] is True and first["add_check"]["answer"] == "no" and "headline" in first["add_check"]
