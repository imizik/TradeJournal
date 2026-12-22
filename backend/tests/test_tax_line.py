"""The book's tax line (GET/PUT /copilot/desk/tax): the year's exits by account, IRAs never in the set-aside, a position
trimmed one year and closed the next split between them, last year first until filing day. Fixtures only."""

from datetime import date, datetime
import uuid

import pytest
from sqlmodel import Session, select

from app.models import Account, Fill, Trade
from app.routers.fills import _rebuild_trades
from tests.test_browser_access import boundary, signin  # noqa: F401  (the shared access fixture)
from tests.test_copilot_desk import desk  # noqa: F401
from tests.test_copilot_plans import engine, quotes  # noqa: F401  (fixtures)
from tests.test_today import ROTH, clock, marks  # noqa: F401  (fixtures)

CASH, WEBULL = uuid.UUID(int=9001), uuid.UUID(int=9002)


@pytest.fixture
def fills(engine):  # noqa: F811
    """``fills((account, ticker, side, contracts, price, when), ...)``, then a rebuild. The tests' clock is Oct 21, 2026."""
    def add(*rows, expiration=date(2027, 6, 18)):
        with Session(engine) as db:
            for key, name, kind, broker in ((CASH, "Individual", "individual", None), (WEBULL, "Webull", "webull_pending", "webull")):
                if db.get(Account, key) is None:
                    db.add(Account(id=key, name=name, type=kind, last4=str(key.int), broker=broker))
            db.commit()
            for account, ticker, side, contracts, price, when in rows:
                db.add(Fill(account_id=account, ticker=ticker, instrument_type="option", side=side, contracts=contracts, price=price,
                            executed_at=when, raw_email_id=f"t:{uuid.uuid4()}", option_type="call", strike=100, expiration=expiration))
            db.commit()
            _rebuild_trades(db, "test")
            db.commit()
    return add


def read(desk):  # noqa: F811
    response = desk.get("/copilot/desk/tax")
    assert response.status_code == 200, response.text
    return response.json()


def test_only_taxed_accounts_reach_the_set_aside(desk, fills):  # noqa: F811
    assert read(desk) == {"rate": 30.0, "years": []}
    fills(*(row for account, sold in ((ROTH, 900), (CASH, 600), (WEBULL, 300)) for row in (
        (account, "MU", "buy_to_open", 1, 200, datetime(2026, 3, 2, 10)), (account, "MU", "sell_to_close", 1, sold, datetime(2026, 3, 2, 11)))))
    [year] = read(desk)["years"]
    assert (year["year"], year["realized"], year["taxable"], year["set_aside"]) == (2026, 1200, 500, 150)
    assert [(a["usd"], a["taxed"]) for a in year["accounts"]] == [(400, True), (100, True), (700, False)]


def test_a_losing_year_sets_nothing_aside(desk, fills):  # noqa: F811
    fills((CASH, "MU", "buy_to_open", 1, 200, datetime(2026, 3, 2, 10)), (CASH, "MU", "sell_to_close", 1, 50, datetime(2026, 3, 2, 11)))
    [year] = read(desk)["years"]
    assert (year["taxable"], year["set_aside"]) == (-150, 0)


def test_each_exit_counts_in_its_own_year(desk, fills, clock):  # noqa: F811
    """Bought in 2025, trimmed on Dec 31, 2025 and closed in 2026; another trimmed in 2026 and still open."""
    fills((CASH, "MU", "buy_to_open", 3, 100, datetime(2025, 12, 1, 10)), (CASH, "MU", "sell_to_close", 1, 400, datetime(2025, 12, 31, 15, 59)),
          (CASH, "MU", "sell_to_close", 2, 150, datetime(2026, 1, 2, 9, 31)),
          (CASH, "NBIS", "buy_to_open", 2, 100, datetime(2026, 5, 1, 10)), (CASH, "NBIS", "sell_to_close", 1, 120, datetime(2026, 5, 4, 10)),
          (CASH, "OLD", "buy_to_open", 1, 100, datetime(2024, 5, 1, 10)), (CASH, "OLD", "sell_to_close", 1, 1100, datetime(2024, 5, 2, 10)))
    assert [(y["year"], y["taxable"]) for y in read(desk)["years"]] == [(2026, 120)]  # 2 x 50 + 20
    clock["t"] = int(datetime(2026, 4, 15, 16).timestamp())
    assert [(y["year"], y["taxable"]) for y in read(desk)["years"]] == [(2025, 300), (2026, 120)]


def test_an_option_that_expired_worthless_after_a_trim(desk, fills):  # noqa: F811
    """Trimmed in 2025 for +300, the other two left to expire in January: 2026 is only their cost."""
    fills((CASH, "MU", "buy_to_open", 3, 100, datetime(2025, 12, 1, 10)), (CASH, "MU", "sell_to_close", 1, 400, datetime(2025, 12, 31, 10)),
          expiration=date(2026, 1, 16))
    [year] = read(desk)["years"]
    assert (year["realized"], year["set_aside"]) == (-200, 0)


def test_a_december_31_expiry_stays_in_its_year_before_the_rebuild(desk, engine, fills, clock):  # noqa: F811
    """Read on Jan 1 while the journal still has the expired option open: the loss is 2025's."""
    fills((CASH, "MU", "buy_to_open", 2, 100, datetime(2025, 12, 30, 10)), expiration=date(2025, 12, 31))
    with Session(engine) as db:
        trade = db.exec(select(Trade)).one()
        trade.status, trade.closed_at, trade.realized_pnl = "open", None, None
        db.add(trade)
        db.commit()
    clock["t"] = int(datetime(2026, 1, 1, 17).timestamp())
    assert [(y["year"], y["realized"]) for y in read(desk)["years"]] == [(2025, -200)]


def test_his_rate_is_saved(desk, fills):  # noqa: F811
    fills((CASH, "MU", "buy_to_open", 1, 200, datetime(2026, 3, 2, 10)), (CASH, "MU", "sell_to_close", 1, 1200, datetime(2026, 3, 2, 11)))
    for rate in (24.5, 0):
        assert desk.put("/copilot/desk/tax", json={"rate": rate}).json()["years"][0]["set_aside"] == rate * 10
        assert read(desk)["rate"] == rate
    for bad in (-1, 101, None, "x"):
        assert desk.put("/copilot/desk/tax", json={"rate": bad}).status_code == 422
    assert read(desk)["rate"] == 0


def test_owner_only(boundary):  # noqa: F811
    boundary.patch.setenv("COPILOT_ENABLED", "true")
    assert boundary.owner.get("/copilot/desk/tax").status_code == 200
    assert signin(boundary).status_code == 200
    assert boundary.public.get("/copilot/desk/tax").status_code == 403
    assert boundary.public.put("/copilot/desk/tax", json={"rate": 1}).status_code == 403
