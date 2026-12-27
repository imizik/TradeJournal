"""The paper ticket's rules (``app/engine/paper_book.py``): buying a call or put needs an exit first and stays under his
size cap in one contract; the exit works by itself from the fill (at the option's own price, or the stock's), can only be
moved closer, and never sells on a stale, too wide or bidless quote. Invented numbers, no network."""

import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlmodel import select

from app.database import get_session
from app.engine import paper_book, paper_cut_line
from app.models import PaperEvent
from app.routers import copilot_paper
from tests.test_paper_book import CALL, CLOSE, NOW, P90, P95, buy_call, db, key, market, q  # noqa: F401 -- fixtures
from tests.test_paper_orders import OPEN, bar, limit, passes

MON = "NBIS261116C00100000"


@pytest.fixture(autouse=True)
def rules(monkeypatch, db, market):  # noqa: F811
    """The ticket's rules as shipped (on with nothing set), a regular session and a running paper account."""
    monkeypatch.delenv("PAPER_TICKET_RULES", raising=False)
    monkeypatch.delenv("SIZE_GUARD_CAP", raising=False)
    monkeypatch.setattr(paper_book, "_window", lambda now: ("regular", (int(OPEN), int(CLOSE))))
    paper_book._checks.clear()
    paper_book.start_run(db, None, False, NOW)
    quote(market, 3.30, 3.40)


def quote(market, bid, ask, now=NOW, age=5.0, name=CALL):  # noqa: F811
    market.quotes = {name: q(name, bid, ask, now=now, age=age), "NBIS": q("NBIS", 98.0, 98.1, last=98.05, now=now)}


def closes(db):  # noqa: F811
    return [json.loads(e.data_json) for e in db.exec(select(PaperEvent).where(PaperEvent.kind == "close")).all()]


def test_a_call_without_an_exit_is_refused_and_nothing_is_stored(db, market):  # noqa: F811
    for order in (lambda: buy_call(db), lambda: limit(db, 3.20), lambda: buy_call(db, target=105)):
        with pytest.raises(paper_book.PaperError, match="Set your exit first") as refused:
            order()
        assert refused.value.status == 409
    assert db.exec(select(PaperEvent)).all() == []
    with pytest.raises(paper_book.PaperError, match="under what the option is worth now"):
        buy_call(db, exit_price=3.35)  # the midpoint: it would sell at once
    with pytest.raises(paper_book.PaperError, match="under what the option is worth now"):
        limit(db, 3.00, exit_price=3.10)


def test_shares_and_spreads_are_not_covered_and_the_switch_turns_the_rules_off(db, market, monkeypatch):  # noqa: F811
    assert paper_book.open_order(db, {"symbol": "NBIS", "instrument": "stock", "quantity": 20, "order_key": key()}, NOW)["filled"]
    market.quotes = {P95: q(P95, 1.80, 1.90), P90: q(P90, 0.60, 0.70), "NBIS": q("NBIS", 98.0, 98.1, last=98.05)}
    spread = {"symbol": "NBIS", "instrument": "spread", "option_type": "put", "expiry": "2026-11-20", "long_strike": 90,
              "short_strike": 95, "quantity": 3}
    assert paper_book.open_order(db, {**spread, "order_key": key()}, NOW)["filled"]
    with pytest.raises(paper_book.PaperError, match="Only a single call or put"):
        paper_book.open_order(db, {**spread, "exit_price": 0.5, "order_key": key()}, NOW)
    monkeypatch.setenv("PAPER_TICKET_RULES", "false")
    quote(market, 3.30, 3.40)
    assert buy_call(db, qty=4)["filled"]


def test_the_cap_counts_what_he_already_has_in_the_contract_open_and_working(db, market, monkeypatch):  # noqa: F811
    with pytest.raises(paper_book.PaperError, match=r"Over your \$1,000.00 cap on one contract: this is \$1,020.00. The most you can buy is 2."):
        buy_call(db, qty=3, exit_price=2.4)
    assert buy_call(db, qty=1, exit_price=2.4)["filled"]["cash"] == -340.0
    limit(db, 3.00, qty=1, exit_price=2.0)  # $300 working
    with pytest.raises(paper_book.PaperError, match=r"on top of the \$640.00 you already have in it. The most you can buy is 1."):
        buy_call(db, qty=2, exit_price=2.4)
    with pytest.raises(paper_book.PaperError, match="The most you can buy is 1."):
        limit(db, 3.20, qty=2, exit_price=2.4)
    shown = paper_book.open_order(db, {"symbol": "NBIS", "instrument": "option", "option_type": "call", "expiry": "2026-11-20",
                                       "strike": 100, "quantity": 2}, NOW, preview=True)["preview"]
    assert shown["ticket"] == {"cap": 1000.0, "held": 640.0}  # a preview shows it and refuses nothing
    monkeypatch.setenv("SIZE_GUARD_CAP", "300")
    with pytest.raises(paper_book.PaperError, match="Not even one fits"):
        buy_call(db, qty=1, exit_price=2.4)


def test_a_spread_holding_the_same_contract_never_makes_room_under_the_cap(db, market):  # noqa: F811
    c105 = "NBIS261120C00105000"
    market.quotes = {CALL: q(CALL, 3.30, 3.40), c105: q(c105, 1.00, 1.10), "NBIS": q("NBIS", 98.0, 98.1, last=98.05)}
    spread = {"symbol": "NBIS", "instrument": "spread", "option_type": "call", "expiry": "2026-11-20", "quantity": 2}
    paper_book.open_order(db, {**spread, "long_strike": 100, "short_strike": 105, "order_key": key()}, NOW)
    paper_book.place_limit(db, {**spread, "action": "open", "long_strike": 100, "short_strike": 105, "limit_price": 1.0, "order_key": key()}, NOW)
    c95 = "NBIS261120C00095000"
    market.quotes[c95] = q(c95, 6.00, 6.10)
    paper_book.open_order(db, {**spread, "long_strike": 100, "short_strike": 95, "order_key": key()}, NOW)  # a credit
    assert buy_call(db, qty=2, exit_price=2.4, now=NOW)["filled"]["ticket"] == {"cap": 1000.0, "held": 0}
    with pytest.raises(paper_book.PaperError, match="Not even one fits"):
        buy_call(db, qty=1, exit_price=2.4)


def test_an_exit_that_rounds_to_nothing_is_no_exit(db, market):  # noqa: F811
    for order in (lambda: buy_call(db, exit_price=0.00001), lambda: buy_call(db, stop=0.00001), lambda: limit(db, 3.2, exit_price=0.00001)):
        with pytest.raises(paper_book.PaperError, match="at least"):
            order()


def test_the_exit_sells_all_that_is_left_at_the_bid_once_the_midpoint_reaches_it(db, market):  # noqa: F811
    position = buy_call(db, exit_price=2.38)["filled"]["position_id"]
    paper_book.close_order(db, {"position_id": position, "quantity": 1, "order_key": key()}, NOW + 10)
    quote(market, 2.35, 2.45, now=NOW + 60)  # the bid is under it, the midpoint (2.40) is not
    assert passes(db, NOW + 60) == []
    quote(market, 2.20, 2.30, now=NOW + 120, age=600)  # stale
    assert passes(db, NOW + 120) == []
    quote(market, 2.20, 2.30, now=NOW + 180)
    [told] = passes(db, NOW + 180)
    assert told["title"] == "PAPER · NBIS sold at your exit"
    assert told["body"].startswith("Paper, not real money. NBIS $100 Call 11/20/26 fell to 2.25; your exit was 2.38. Sold 1 × NBIS $100 Call 11/20/26 at 2.20 (the bid)")
    assert told["body"].endswith("lost $120.00.")
    assert passes(db, NOW + 240) == [] and len(closes(db)) == 2
    [done] = paper_book.view(db, NOW + 241)["closed"]
    assert done["verdict"] == {"kind": "stop", "auto": True, "text": "Auto exit: the option fell to your 2.38; sold at 2.20"}


def test_a_wide_quote_waits_unless_its_ask_is_under_the_exit_and_no_bid_is_no_sale(db, market):  # noqa: F811
    buy_call(db, exit_price=2.38)
    quote(market, 1.00, 3.00, now=NOW + 60)  # a midpoint of 2.00 nobody would trade at
    assert passes(db, NOW + 60) == []
    quote(market, 0.0, 0.05, now=NOW + 120)
    assert passes(db, NOW + 120) == []
    quote(market, 0.05, 0.10, now=NOW + 180)  # wide for its price, but plainly under the exit
    assert [t["filled"]["per_share"] for t in passes(db, NOW + 180)] == [0.05]


def test_not_in_the_first_hour_waits_the_hour_and_the_last_hour_of_expiration_day_does_not(db, market):  # noqa: F811
    buy_call(db, exit_price=2.38, exit_after_hour=True)
    quote(market, 1.90, 2.00, now=NOW + 3000)
    assert passes(db, NOW + 3000) == []
    quote(market, 1.90, 2.00, now=NOW + 3660)
    assert len(passes(db, NOW + 3660)) == 1
    today, late = "NBIS261113C00100000", CLOSE - 1800  # bought half an hour before it expires
    quote(market, 1.00, 1.05, now=late, name=today)
    buy_call(db, qty=1, now=late, expiry="2026-11-13", exit_price=0.7, exit_after_hour=True)
    quote(market, 0.50, 0.55, now=late + 60, name=today)
    assert len(passes(db, late + 60)) == 1


def test_a_limit_carries_its_exit_to_the_fill(db, market):  # noqa: F811
    limit(db, 3.20, exit_price=2.2)
    assert paper_book.view(db, NOW + 1)["orders"][0]["exit_price"] == 2.2
    quote(market, 3.05, 3.15, now=NOW + 60)
    assert passes(db, NOW + 60)[0]["title"] == "PAPER · NBIS limit filled"
    [held] = paper_book.view(db, NOW + 61)["positions"]
    assert (held["exit_price"], held["exit_after_hour"]) == (2.2, False)
    quote(market, 2.05, 2.15, now=NOW + 120)
    assert passes(db, NOW + 120)[0]["filled"]["per_share"] == 2.05


def test_a_stock_exit_is_on_from_the_fill_and_can_move_closer_but_not_away_or_off(db, market):  # noqa: F811
    position = buy_call(db, stop=95, target=105)["filled"]["position_id"]
    assert paper_book.view(db, NOW + 1)["positions"][0]["auto"] is True
    with pytest.raises(paper_book.PaperError, match="so it stays on"):
        paper_book.set_auto(db, {"position_id": position, "on": False, "order_key": key()}, NOW + 2)
    for change in ({"stop": 94}, {"stop": None}):
        with pytest.raises(paper_book.PaperError, match="closer, not further away"):
            paper_book.set_levels(db, {"position_id": position, "order_key": key(), **change}, NOW + 3)
    assert paper_book.set_levels(db, {"position_id": position, "order_key": key(), "stop": 96}, NOW + 4)["stop"] == 96
    touched = bar(NOW + 60, 95.8, 97)
    passes(db, NOW + 125, [touched])
    quote(market, 2.60, 2.70, now=NOW + 190)
    [told] = passes(db, NOW + 190, [touched])
    assert told["title"] == "PAPER · NBIS auto exit at the stop" and closes(db)[0]["cash"] == 520.0


def test_the_order_route_takes_the_exit_and_answers_a_refusal(db, market, monkeypatch):  # noqa: F811
    monkeypatch.setattr(copilot_paper, "_settings", lambda: SimpleNamespace(enabled=True, evidence="live"))
    monkeypatch.setattr(copilot_paper.time, "time", lambda: NOW)
    app = FastAPI()
    app.include_router(copilot_paper.router, prefix="/copilot")
    app.dependency_overrides[get_session] = lambda: db
    body = {"action": "open", "symbol": "NBIS", "instrument": "option", "option_type": "call", "expiry": "2026-11-20", "strike": 100, "quantity": 1}
    with TestClient(app) as client:
        refused = client.post("/copilot/paper/orders", json={**body, "order_key": key()})
        assert refused.status_code == 409 and "Set your exit first" in refused.json()["detail"]
        assert client.post("/copilot/paper/orders", json={**body, "order_key": key(), "exit_price": 2.4, "exit_after_hour": True}).status_code == 200
    [held] = paper_book.view(db, NOW + 1)["positions"]
    assert (held["exit_price"], held["exit_after_hour"]) == (2.4, True)


def test_the_cut_line_ping_is_quiet_when_his_exit_sells_there_first(db, market, monkeypatch):  # noqa: F811
    monkeypatch.setattr(paper_cut_line, "enabled", lambda: True)
    quote(market, 3.30, 3.40, name=MON)
    buy_call(db, qty=1, expiry="2026-11-16", exit_price=2.38)
    buy_call(db, qty=1, expiry="2026-11-16", exit_price=1.00)
    quote(market, 2.00, 2.10, now=NOW + 3660, name=MON)
    told = [t["title"] for t in passes(db, NOW + 3660)]
    assert told == ["PAPER · NBIS $100 Call 11/16/26 under your cut line", "PAPER · NBIS sold at your exit"]


def test_a_stop_that_was_hit_cannot_be_undone_by_an_edit_before_it_sells(db, market):  # noqa: F811
    position = buy_call(db, stop=95, target=105)["filled"]["position_id"]
    hit = bar(NOW + 60, 94.8, 97)
    quote(market, 2.60, 2.70, now=NOW + 150, age=600)  # no live quote to sell at yet
    assert passes(db, NOW + 150, [hit]) == []
    for change in ({"target": 110}, {"stop": 96}):
        with pytest.raises(paper_book.PaperError, match="already hit your exit at 95.00"):
            paper_book.set_levels(db, {"position_id": position, "order_key": key(), **change}, NOW + 155)
    paper_book.set_levels(db, {"position_id": position, "order_key": key(), "note": "oops"}, NOW + 156)
    quote(market, 2.60, 2.70, now=NOW + 190)
    [told] = passes(db, NOW + 190, [hit])
    assert told["title"] == "PAPER · NBIS auto exit at the stop"


def test_moving_the_target_keeps_a_stop_touch_no_pass_had_seen(db, market):  # noqa: F811
    position = buy_call(db, stop=95, target=105)["filled"]["position_id"]
    hit = bar(NOW + 60, 94.8, 97)
    paper_book.set_levels(db, {"position_id": position, "order_key": key(), "target": 110}, NOW + 122)  # before the pass
    quote(market, 2.60, 2.70, now=NOW + 190)
    [told] = passes(db, NOW + 190, [hit, bar(NOW + 120, 96, 98)])
    assert told["title"] == "PAPER · NBIS auto exit at the stop" and closes(db)[0]["cash"] == 520.0
