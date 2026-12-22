"""His cut-line ping on his own paper options (``app/engine/paper_cut_line.py``): a short-dated paper call or put held an
hour and at or under 30% below its entry is pinged, again every 15 minutes while it stays there, and quiet after a
sale; longer-dated options, a position under the hour and the switch off are never pinged. Invented numbers."""

from datetime import UTC, datetime

import pytest

from app.engine import paper_book
from tests.test_paper_book import NOW, CLOSE, db, key, market, q  # noqa: F401 -- fixtures

OPEN = datetime(2026, 11, 13, 14, 30, tzinfo=UTC).timestamp()  # 09:30 New York
SHORT = "NBIS261116C00100000"  # Monday's expiry: 3 calendar days from Friday
LONG = "NBIS261120C00100000"


@pytest.fixture(autouse=True)
def session(monkeypatch, market):  # noqa: F811
    market.phase = "regular"
    monkeypatch.setattr(paper_book, "_window", lambda now: (market.phase, (int(OPEN), int(CLOSE))))
    monkeypatch.delenv("PAPER_CUT_PINGS", raising=False)
    paper_book._checks.clear()
    yield
    paper_book._checks.clear()


def buy(db, expiry="2026-11-16", qty=2):  # noqa: F811
    return paper_book.open_order(db, {"symbol": "NBIS", "instrument": "option", "option_type": "call", "expiry": expiry,
                                      "strike": 100, "quantity": qty, "order_key": key()}, NOW)["filled"]["position_id"]


def passes(db, now):  # noqa: F811
    return [p for p in paper_book.minute_pass(db, now, lambda symbol, at: []) if p["source"].startswith("cut:")]


def test_a_short_dated_paper_option_under_its_cut_line_after_an_hour_is_pinged_and_repeats_until_sold(db, market):  # noqa: F811
    paper_book.start_run(db, None, False, NOW)
    market.quotes = {SHORT: q(SHORT, 3.30, 3.40), "NBIS": q("NBIS", 98.0, 98.1, last=98.05)}
    pid = buy(db)  # 3.40 a share: the cut line is 2.38
    # Under the line inside the hour: nothing yet.
    market.quotes = {SHORT: q(SHORT, 2.00, 2.20, now=NOW + 1800)}
    assert passes(db, NOW + 1800) == []
    # An hour in and still under: one ping, priced from one quote read of that leg.
    market.reads.clear()
    market.quotes = {SHORT: q(SHORT, 2.00, 2.20, now=NOW + 3600)}
    [ping] = passes(db, NOW + 3600)
    assert market.reads == [[SHORT]]
    assert ping["title"] == "PAPER · NBIS $100 Call 11/16/26 under your cut line"
    assert ping["body"].startswith("Paper, not real money. Now 2.10, your cut line is 2.38 (30% under your 3.40 entry), held 1h 00m, −$260.00.")
    # Not again within 15 minutes; again at 15.
    market.quotes = {SHORT: q(SHORT, 2.00, 2.20, now=NOW + 3600 + 600)}
    assert passes(db, NOW + 3600 + 600) == []
    market.quotes = {SHORT: q(SHORT, 2.00, 2.20, now=NOW + 3600 + 900)}
    assert len(passes(db, NOW + 3600 + 900)) == 1
    # He sells one: quiet for the rest of the day.
    market.quotes = {SHORT: q(SHORT, 2.00, 2.20, now=NOW + 3600 + 1000), "NBIS": q("NBIS", 96.0, 96.1, last=96.05, now=NOW + 3600 + 1000)}
    paper_book.close_order(db, {"position_id": pid, "quantity": 1, "order_key": key()}, NOW + 3600 + 1000)
    market.quotes = {SHORT: q(SHORT, 2.00, 2.20, now=NOW + 3600 + 1800)}
    assert passes(db, NOW + 3600 + 1800) == []


def test_above_the_line_longer_dated_or_switched_off_is_never_pinged(db, market, monkeypatch):  # noqa: F811
    paper_book.start_run(db, None, False, NOW)
    market.quotes = {SHORT: q(SHORT, 3.30, 3.40), LONG: q(LONG, 3.30, 3.40), "NBIS": q("NBIS", 98.0, 98.1, last=98.05)}
    buy(db)
    buy(db, expiry="2026-11-20")  # 7 days out: no cut line
    assert {p["expiry"]: p["cut"] for p in paper_book.view(db, NOW)["positions"]} == {"2026-11-16": 2.38, "2026-11-20": None}  # the desk's rows
    later = NOW + 3700
    market.quotes = {SHORT: q(SHORT, 2.50, 2.60, now=later), LONG: q(LONG, 1.00, 1.10, now=later)}
    assert passes(db, later) == []  # the short one is over its line; the long one has none
    market.quotes = {SHORT: q(SHORT, 2.00, 2.20, now=later + 60), LONG: q(LONG, 1.00, 1.10, now=later + 60)}
    monkeypatch.setenv("PAPER_CUT_PINGS", "false")
    assert passes(db, later + 60) == []
    monkeypatch.delenv("PAPER_CUT_PINGS")
    [ping] = passes(db, later + 120)
    assert "11/16/26" in ping["title"]


def test_a_fresh_desk_mark_is_used_without_a_quote_read_and_a_stale_quote_never_pings(db, market):  # noqa: F811
    paper_book.start_run(db, None, False, NOW)
    market.quotes = {SHORT: q(SHORT, 3.30, 3.40), "NBIS": q("NBIS", 98.0, 98.1, last=98.05)}
    buy(db)
    later = NOW + 3700
    market.marks = {SHORT: {"last": 2.0, "at": later - 10}}
    market.reads.clear()
    assert len(passes(db, later)) == 1 and market.reads == []
    market.marks = {}
    market.quotes = {SHORT: q(SHORT, 2.00, 2.20, age=600, now=later + 900)}
    assert passes(db, later + 900) == []
