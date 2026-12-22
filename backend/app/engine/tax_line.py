"""The book's tax line (docs/copilot-lab.md § The desk, the tax line): what he realized this calendar year and how much of
it to set aside at a rate he picks. An estimate from the journal, not a tax form.

A year's figure is the P&L of the exits that happened in it, so a position trimmed in December and closed in January is
split between the two years. Every account counts here, Webull too, but an IRA's trades are not taxed, so they never
reach the set-aside. An account whose type the app does not know counts as taxed and is named.

Through ``FILING`` (April 15) last year leads and this year follows it: that is the bill still to pay.
"""

from datetime import date, datetime
from decimal import Decimal
import json
from uuid import UUID

from sqlmodel import Session, col, func, or_, select

from app.engine.reconstructor import FillInput, reconstruct
from app.models import FILL_LIGHT, Account, ChartSettingsRecord, Fill, Trade, TradeFill, utc_now_naive

SETTINGS_KEY = "tax-set-aside"
DEFAULT_RATE = 30.0  # percent; a starting point until he sets his own
FILING = (4, 15)
UNTAXED = frozenset({"roth_ira", "traditional_ira"})


def read_rate(db: Session) -> float:
    row = db.get(ChartSettingsRecord, SETTINGS_KEY)
    return float(json.loads(row.data_json)["rate"]) if row else DEFAULT_RATE


def save_rate(db: Session, rate: float) -> None:
    row = db.get(ChartSettingsRecord, SETTINGS_KEY) or ChartSettingsRecord(name=SETTINGS_KEY, data_json="{}")
    row.data_json, row.revision, row.updated_at = json.dumps({"rate": rate}), row.revision + 1, utc_now_naive()
    db.add(row)
    db.commit()


def _realized_before(db: Session, end: datetime, today: date) -> dict[UUID, Decimal]:
    """Realized P&L per account over every exit before ``end`` (a New York wall clock, as ``closed_at`` is)."""
    totals = {account: Decimal(usd) for account, usd in db.exec(
        select(Trade.account_id, func.sum(Trade.realized_pnl)).where(col(Trade.closed_at) < end)
        .where(col(Trade.realized_pnl).is_not(None)).group_by(col(Trade.account_id))).all()}
    # Still open at ``end``: the stored figure may hold later exits, so match only the fills there were by then.
    fills = db.exec(select(Fill).join(TradeFill, col(TradeFill.fill_id) == Fill.id).join(Trade, col(Trade.id) == TradeFill.trade_id)
                    .where(Trade.opened_at < end, Fill.executed_at < end)
                    .where(or_(col(Trade.closed_at).is_(None), col(Trade.closed_at) >= end)).options(*FILL_LIGHT)).all()
    held = reconstruct([FillInput(id=f.id, account_id=f.account_id, ticker=f.ticker, instrument_type=f.instrument_type,
                                  side=f.side, contracts=f.contracts, price=f.price, executed_at=f.executed_at,
                                  option_type=f.option_type, strike=f.strike, expiration=f.expiration) for f in fills],
                       today=min(end.date(), today))
    for trade in held.trades:
        if trade.realized_pnl is not None:
            totals[trade.account_id] = totals.get(trade.account_id, Decimal(0)) + trade.realized_pnl
    return totals


def _year(db: Session, year: int, today: date, accounts: dict[UUID, Account], rate: float) -> dict:
    start, end = (_realized_before(db, datetime(y, 1, 1), today) for y in (year, year + 1))
    rows = [{"label": accounts[key].name, "usd": round(float(usd), 2), "taxed": accounts[key].type not in UNTAXED}
            for key in end if (usd := end[key] - start.get(key, Decimal(0)))]
    rows.sort(key=lambda r: (not r["taxed"], -abs(r["usd"])))
    taxable = round(sum(r["usd"] for r in rows if r["taxed"]), 2)
    return {"year": year, "realized": round(sum(r["usd"] for r in rows), 2), "taxable": taxable,
            "set_aside": round(max(0.0, taxable) * rate / 100, 2), "accounts": rows}


def read(db: Session, today: date) -> dict:
    """``years``: the one to show first, then (until filing day) the one after it; a year with nothing realized is left out."""
    rate = read_rate(db)
    accounts = {a.id: a for a in db.exec(select(Account)).all()}
    wanted = [today.year - 1, today.year] if (today.month, today.day) <= FILING else [today.year]
    years = [_year(db, year, today, accounts, rate) for year in wanted]
    return {"rate": rate, "years": [y for y in years if y["accounts"]]}
