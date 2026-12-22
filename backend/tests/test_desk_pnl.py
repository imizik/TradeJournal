"""The desk's closed P&L by day (GET /copilot/desk/pnl): whole trades on the day they closed, by account. Fixtures only."""

from datetime import datetime
from types import SimpleNamespace

from app.routers import copilot_desk
from tests.test_browser_access import boundary, signin  # noqa: F401  (the shared access fixture)
from tests.test_copilot_desk import desk  # noqa: F401
from tests.test_copilot_plans import engine, quotes  # noqa: F401  (fixtures)
from tests.test_tax_line import CASH, WEBULL, fills  # noqa: F401  (fixture)
from tests.test_today import ROTH, clock, marks  # noqa: F401  (fixtures)


def read(desk):  # noqa: F811
    response = desk.get("/copilot/desk/pnl")
    assert response.status_code == 200, response.text
    return response.json()


def test_each_trade_counts_whole_on_the_day_it_closed(desk, fills):  # noqa: F811
    """Trimmed on Oct 19 and closed on the 20th: all of it on the 20th. Still open or in Webull: not in it."""
    assert read(desk) == {"today": "2026-10-21", "days": []}
    fills((CASH, "MU", "buy_to_open", 2, 100, datetime(2026, 10, 19, 10)), (CASH, "MU", "sell_to_close", 1, 150, datetime(2026, 10, 19, 11)),
          (CASH, "MU", "sell_to_close", 1, 130, datetime(2026, 10, 20, 15, 59)),
          (CASH, "SPY", "buy_to_open", 1, 100, datetime(2026, 10, 20, 10)), (CASH, "SPY", "sell_to_close", 1, 90, datetime(2026, 10, 20, 11)),
          (ROTH, "TSM", "buy_to_open", 1, 100, datetime(2026, 10, 20, 10)), (ROTH, "TSM", "sell_to_close", 1, 105, datetime(2026, 10, 20, 11)),
          (CASH, "META", "buy_to_open", 2, 100, datetime(2026, 10, 20, 10)), (CASH, "META", "sell_to_close", 1, 500, datetime(2026, 10, 20, 11)),
          (WEBULL, "MU", "buy_to_open", 1, 100, datetime(2026, 10, 20, 10)), (WEBULL, "MU", "sell_to_close", 1, 900, datetime(2026, 10, 20, 11)))
    days = read(desk)["days"]
    assert sorted((day, usd, closed, green) for day, _account, usd, closed, green in days) == [("2026-10-20", 5, 1, 1), ("2026-10-20", 70, 2, 1)]
    assert len({account for _day, account, *_ in days}) == 2 and all(account.startswith("••") for _day, account, *_ in days)


def test_owner_only(boundary):  # noqa: F811
    boundary.patch.setenv("COPILOT_ENABLED", "true")
    assert boundary.owner.get("/copilot/desk/pnl").status_code == 200
    assert signin(boundary).status_code == 200
    assert boundary.public.get("/copilot/desk/pnl").status_code == 403


def test_refused_while_the_lab_is_off(desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(copilot_desk.copilot, "settings", lambda: SimpleNamespace(enabled=False))
    assert desk.get("/copilot/desk/pnl").status_code == 503
