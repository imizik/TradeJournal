"""The paper ticket's scorecard (``app/engine/paper_ticket_score.py``): only trades bought under the ticket's rules, after
commissions, across resets; whether each automatic exit sold when due, how far from the exit it landed, and what holding
to expiry would have fetched. Driven through the paper book itself. Invented numbers, no network."""

from datetime import date

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.access_manifest import DOMAIN_ROUTES
from app.database import get_session
from app.engine import paper_book, paper_ticket_score as score
from app.routers import exit_habits
from tests.test_paper_book import CALL, CLOSE, NOW, buy_call, db, key, market, q  # noqa: F401 -- fixtures
from tests.test_paper_orders import OPEN, bar, passes
from tests.test_paper_ticket import quote, rules  # noqa: F401 -- the ticket's rules on, a running paper account

EXPIRY = date(2026, 11, 20)
EXPIRED = NOW + 8 * 86400


@pytest.fixture(autouse=True)
def fresh():
    paper_book._not_due.clear()
    score._closes.clear()
    yield
    paper_book._not_due.clear()
    score._closes.clear()


def close(db, position, now):  # noqa: F811
    paper_book.close_order(db, {"position_id": position, "order_key": key()}, now)


def test_nothing_yet_is_an_empty_score_with_or_without_a_paper_account(db):  # noqa: F811
    found = score.summary(db, NOW)
    assert (found["enabled"], found["closed"], found["open"], found["target"], found["net"], found["verdict"]) == (True, 0, 0, 30, None, "too_few")
    assert found["recent"] == [] and found["holding"]["usd"] is None


def test_only_ticket_trades_count_after_commissions_and_a_reset_keeps_them(db, market, monkeypatch):  # noqa: F811
    ticket = buy_call(db, exit_price=2.38)["filled"]["position_id"]  # 2 at 3.40
    paper_book.close_order(db, {"position_id": ticket, "quantity": 1, "order_key": key()}, NOW + 5)
    assert score.summary(db, NOW + 6)["closed"] == 0  # a trim waits for the rest
    monkeypatch.setenv("PAPER_TICKET_RULES", "false")
    close(db, buy_call(db)["filled"]["position_id"], NOW + 10)  # not under the rules
    monkeypatch.delenv("PAPER_TICKET_RULES")
    paper_book.open_order(db, {"symbol": "NBIS", "instrument": "stock", "quantity": 5, "order_key": key()}, NOW)
    close(db, ticket, NOW + 20)  # both sold at 3.30
    buy_call(db, qty=1, exit_price=2.0)
    paper_book.start_run(db, None, True, NOW + 60)
    buy_call(db, qty=1, exit_price=2.0)
    found = score.summary(db, NOW + 70)
    assert (found["closed"], found["open"], found["left_open"]) == (1, 1, 1)
    assert found["net"] == -22.6  # 2 × −$10, less $0.65 on two bought and two sold
    assert found["endings"]["you"] == {"trades": 1, "net": -22.6} and found["timing"]["on_time"] == 0


def test_an_option_price_exit_is_timed_from_the_last_quote_above_it_and_measured_from_the_exit(db, market):  # noqa: F811
    buy_call(db, exit_price=2.38)
    quote(market, 2.90, 3.00, now=NOW + 600)
    assert passes(db, NOW + 600) == []
    quote(market, 2.00, 2.10, now=NOW + 660)
    assert len(passes(db, NOW + 660)) == 1
    found = score.summary(db, NOW + 700)
    assert found["timing"] == {"on_time": 1, "late": 0, "unmeasured": 0, "missed": 0, "slowest_seconds": 60}
    assert found["price_exits"] == {"n": 1, "median_pct": 16.0, "worst_pct": 16.0, "usd": -76.0}  # 2.00 against 2.38, two contracts
    assert found["holding"]["not_expired"] == 1 and found["recent"][0]["timing"] == "on_time"


def test_a_sale_after_stale_minutes_is_late_and_one_after_a_restart_is_unmeasured(db, market):  # noqa: F811
    buy_call(db, qty=1, exit_price=2.38)
    passes(db, NOW)
    quote(market, 2.00, 2.10, now=NOW + 60, age=600)
    assert passes(db, NOW + 60) == []
    quote(market, 2.00, 2.10, now=NOW + 600)
    passes(db, NOW + 600)
    assert score.summary(db, NOW + 601)["timing"] == {"on_time": 0, "late": 1, "unmeasured": 0, "missed": 0, "slowest_seconds": 600}
    quote(market, 3.30, 3.40, now=NOW + 700)
    buy_call(db, qty=1, exit_price=2.38, now=NOW + 700)
    paper_book._not_due.clear()
    quote(market, 2.00, 2.10, now=NOW + 1400)
    passes(db, NOW + 1400)
    timing = score.summary(db, NOW + 1401)["timing"]
    assert (timing["late"], timing["unmeasured"], timing["slowest_seconds"]) == (1, 1, 600)


def test_an_overnight_gap_and_the_first_hour_hold_do_not_make_an_exit_late(db, market, monkeypatch):  # noqa: F811
    buy_call(db, qty=1, exit_price=2.38, exit_after_hour=True)
    quote(market, 1.90, 2.00, now=NOW + 3590)
    assert passes(db, NOW + 3590) == []
    quote(market, 1.90, 2.00, now=NOW + 3650)
    assert len(passes(db, NOW + 3650)) == 1
    quote(market, 3.30, 3.40, now=NOW + 3700)
    buy_call(db, qty=1, exit_price=2.38, now=NOW + 3700)
    passes(db, NOW + 3700)
    monday = OPEN + 3 * 86400
    monkeypatch.setattr(paper_book, "_window", lambda now: ("regular", (int(monday), int(CLOSE + 3 * 86400))))
    quote(market, 1.00, 1.10, now=monday + 90)
    assert len(passes(db, monday + 90)) == 1
    timing = score.summary(db, monday + 91)["timing"]
    assert (timing["on_time"], timing["late"], timing["slowest_seconds"]) == (2, 0, 85)


def test_a_stock_stop_is_timed_from_its_bar_and_measured_on_the_stock(db, market):  # noqa: F811
    buy_call(db, stop=95)
    touched = bar(NOW + 60, 94.8, 97)
    market.quotes = {CALL: q(CALL, 2.60, 2.70, now=NOW + 190), "NBIS": q("NBIS", 94.0, 94.1, last=94.05, now=NOW + 190)}
    assert len(passes(db, NOW + 190, [touched])) == 1
    found = score.summary(db, NOW + 200)
    assert found["timing"]["on_time"] == 1 and found["timing"]["slowest_seconds"] == 65  # the bar ended at +120, the quote is from +185
    assert found["stock_stops"] == {"n": 1, "median_pct": 1.0, "worst_pct": 1.0} and found["price_exits"]["n"] == 0
    assert found["endings"]["stop"]["trades"] == 1


def test_an_exit_that_never_sold_is_missed(db, market):  # noqa: F811
    buy_call(db, qty=1, exit_price=2.38)
    buy_call(db, qty=1, stop=95)
    market.closes[("NBIS", EXPIRY)] = 90.0
    paper_book.view(db, EXPIRED)  # settles both worthless
    quote(market, 3.30, 3.40)
    held = buy_call(db, qty=1, stop=95)["filled"]["position_id"]
    market.quotes = {}
    passes(db, NOW + 190, [bar(NOW + 60, 94.8, 97)])  # touched, no quote to sell at
    quote(market, 2.00, 2.10, now=NOW + 900)
    close(db, held, NOW + 900)
    found = score.summary(db, EXPIRED)
    assert found["timing"]["missed"] == 3 and found["endings"]["expired"] == {"trades": 2, "net": -681.3}  # no commission at expiry


def test_an_expiry_that_never_reached_the_exit_is_not_missed(db, market):  # noqa: F811
    buy_call(db, qty=1, exit_price=2.38)
    buy_call(db, qty=1, stop=95)
    market.closes[("NBIS", EXPIRY)] = 104.0
    paper_book.view(db, EXPIRED)
    found = score.summary(db, EXPIRED)
    assert found["timing"]["missed"] == 0 and found["endings"]["expired"]["trades"] == 2


def test_holding_to_expiry_is_compared_once_the_contract_has_expired(db, market):  # noqa: F811
    buy_call(db, exit_price=2.38)
    quote(market, 2.00, 2.10, now=NOW + 60)
    passes(db, NOW + 60)
    assert score.summary(db, EXPIRED)["holding"] == {"compared": 0, "better": 0, "worse": 0, "usd": None, "not_expired": 0, "no_close": 1}
    market.closes[("NBIS", EXPIRY)] = 103.0
    held = score.summary(db, EXPIRED)["holding"]
    assert (held["compared"], held["better"], held["worse"], held["usd"]) == (1, 0, 1, -201.3)  # $400 less $1.30, against $600


def test_thirty_trades_are_called_only_when_the_average_clears_two_errors_over_enough_days():
    days = [date(2026, 11, 2 + i % 6) for i in range(30)]
    assert score._error([5.0] * 30, [days[0]] * 30) is None  # one day is one bet
    steady = score._error([10.0 + (i % 3) for i in range(30)], days)
    assert steady is not None and 11.0 > score.Z * steady
    # Trades that win and lose together by day carry the day's error, well above the one independent trades would show.
    together = score._error([100.0 if d.day % 2 else -100.0 for d in days], days)
    assert together == pytest.approx(100 * (6 * 25 * 6 / 5) ** 0.5 / 30)


def test_the_verdict_waits_for_thirty_then_needs_a_clear_average(db, monkeypatch):  # noqa: F811
    def book(nets):
        folded = [{"id": str(i), "ticket": True, "status": "closed", "quantity": 0, "realized": net, "opened_at": NOW + 86400 * (i % 6),
                   "closed_at": NOW + 86400 * (i % 6) + 60, "label": "x", "exits": [{"kind": "close", "quantity": 0, "at": NOW}]}
                  for i, net in enumerate(nets)]
        monkeypatch.setattr(paper_book, "fold", lambda events: folded)
        return score.summary(db, NOW)["verdict"]
    assert book([10.0] * 29) == "too_few"
    assert book([10.0 + i % 3 for i in range(30)]) == "up"
    assert book([-10.0 - i % 3 for i in range(30)]) == "down"
    assert book([100.0 if i % 2 else -95.0 for i in range(30)]) == "not_clear"


def test_the_proof_route_answers_the_score(db, market, monkeypatch):  # noqa: F811
    buy_call(db, qty=1, exit_price=2.38)
    monkeypatch.setattr(exit_habits.time, "time", lambda: NOW + 1)
    app = FastAPI()
    app.include_router(exit_habits.router, prefix="/analytics")
    app.dependency_overrides[get_session] = lambda: db
    body = TestClient(app).get("/analytics/paper-ticket").json()
    assert (body["open"], body["closed"], body["target"]) == (1, 0, 30)
    assert "GET /analytics/paper-ticket" in DOMAIN_ROUTES


def test_a_wait_the_exit_rule_asks_for_is_not_late(db, market):  # noqa: F811
    buy_call(db, qty=1, exit_price=2.38)
    for minute in range(1, 11):
        quote(market, 1.80, 2.70, now=NOW + 60 * minute)  # too wide to sell on
        assert passes(db, NOW + 60 * minute) == []
    quote(market, 2.00, 2.10, now=NOW + 660)
    passes(db, NOW + 660)
    timing = score.summary(db, NOW + 661)["timing"]
    assert (timing["on_time"], timing["late"], timing["slowest_seconds"]) == (1, 0, 60)


def test_his_own_sale_already_under_his_option_price_is_unmeasured_not_silent(db, market):  # noqa: F811
    above = buy_call(db, qty=1, exit_price=2.38)["filled"]["position_id"]
    close(db, above, NOW + 10)
    under = buy_call(db, qty=1, exit_price=2.38)["filled"]["position_id"]
    held = buy_call(db, qty=1, exit_price=2.38, exit_after_hour=True)["filled"]["position_id"]
    quote(market, 0.50, 0.55, now=NOW + 1800)
    close(db, under, NOW + 1800)
    close(db, held, NOW + 1800)  # still in its first hour: not due
    found = score.summary(db, NOW + 1801)
    assert (found["timing"]["unmeasured"], found["timing"]["missed"], found["endings"]["you"]["trades"]) == (1, 0, 3)


def test_an_expired_trade_waiting_to_settle_is_said_not_called_open(db, market):  # noqa: F811
    buy_call(db, qty=1, exit_price=2.38)
    found = score.summary(db, EXPIRED)
    assert (found["closed"], found["open"], found["unsettled"]) == (0, 0, 1)


def test_the_first_hour_hold_is_off_in_expiration_days_last_hour(db, market):  # noqa: F811
    today, late = "NBIS261113C00100000", CLOSE - 3000
    quote(market, 3.30, 3.40, now=late, name=today)
    held = buy_call(db, qty=1, now=late, expiry="2026-11-13", exit_price=2.38, exit_after_hour=True)["filled"]["position_id"]
    quote(market, 2.00, 2.10, now=late + 1200, name=today)
    close(db, held, late + 1200)
    assert score.summary(db, late + 1201)["timing"]["unmeasured"] == 1
