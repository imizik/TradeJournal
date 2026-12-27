"""Saved fills always reach the trades, and a resync or a restore brings back every fill as it last was."""
import json
import uuid
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.database import get_session
from app.engine import gmail_poller, level_alert_monitor
from app.engine.email_parser import ET, ParsedFill, ParsedRoll
from app.models import Account, Fill, JobRun, OptionRollOrder, RobinhoodReconciliation, Tag, Trade, TradeTag
from app.routers import fills as fills_router
from app.routers import sync

ACCOUNT = uuid.uuid4()


@pytest.fixture
def engine():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Account(id=ACCOUNT, name="Roth", type="roth_ira", last4="0001"))
        db.commit()
    yield engine
    engine.dispose()


def fill(raw_id, side, contracts, price, at, **values):
    return Fill(account_id=ACCOUNT, ticker="NBIS", instrument_type="stock", side=side, contracts=Decimal(str(contracts)),
                price=Decimal(str(price)), executed_at=at, raw_email_id=raw_id, **values)


def rebuild(engine):
    with Session(engine) as db:
        fills_router._rebuild_trades(db, "test")
        db.commit()


def resync(db, path):
    if path == "route":
        fills_router.resync_all(None, db)
        return
    job = JobRun(job_type="resync_all", status="running", params_json=json.dumps({"confirmed_database": "local"}))
    db.add(job)
    db.commit()
    sync._run_resync_all(db, job.id)


@pytest.fixture
def held(engine):
    """Ten shares held, matched; then the sale is saved and nothing rebuilds (a restart, or an import on its own)."""
    with Session(engine) as db:
        db.add(fill("buy", "buy", 10, 100, datetime(2026, 11, 12, 10, 0)))
        db.commit()
    rebuild(engine)
    with Session(engine) as db:
        db.add(fill("sell", "sell", 10, 90, datetime(2026, 11, 12, 11, 0)))
        db.commit()
    return engine


def test_the_monitor_rebuilds_when_a_saved_fill_is_in_no_trade_and_stops_once_it_is(held, monkeypatch):
    monkeypatch.setattr(sync, "submit_job", lambda _id: None)
    clock = [1_000_000.0]
    monitor = level_alert_monitor.LevelAlertMonitor(held, clock=lambda: clock[0])
    monitor.settle_expired()
    with Session(held) as db:
        assert [r.job_type for r in db.exec(select(JobRun)).all()] == ["trade_rebuild"]
        for run in db.exec(select(JobRun)).all():
            db.delete(run)
        db.commit()
    rebuild(held)
    with Session(held) as db:
        trade = db.exec(select(Trade)).one()
        assert (trade.status, float(trade.realized_pnl)) == ("closed", -100.0)
    clock[0] += level_alert_monitor.EXPIRY_REBUILD_SECONDS
    monitor.settle_expired()
    with Session(held) as db:
        assert db.exec(select(JobRun)).all() == []


def test_a_sale_of_something_never_bought_does_not_ask_for_a_rebuild_forever(engine, monkeypatch):
    monkeypatch.setattr(sync, "submit_job", lambda _id: None)
    with Session(engine) as db:
        db.add(fill("orphan", "sell", 5, 90, datetime(2026, 11, 12, 11, 0)))
        db.commit()
        assert sync.queue_expiry_rebuild(db) is None


def test_a_sale_that_only_a_roll_explains_asks_for_the_rebuild_and_the_check_writes_nothing(engine):
    """The new leg of a two-leg roll was never bought by email: only the rebuild's own roll step can match its sale."""
    option = {"account_id": ACCOUNT, "ticker": "NBIS", "instrument_type": "option", "option_type": "call", "contracts": Decimal(2)}
    with Session(engine) as db:
        db.add(Fill(**option, side="buy_to_open", price=Decimal(100), executed_at=datetime(2026, 10, 28, 10), raw_email_id="old",
                    strike=Decimal(100), expiration=date(2099, 11, 20)))
        db.add(OptionRollOrder(raw_email_id="roll", ticker="NBIS", contracts=Decimal(2), net_per_contract=Decimal(50),
                               credit_mentioned=False, executed_at=datetime(2026, 10, 29, 11)))
        db.commit()
    rebuild(engine)
    with Session(engine) as db:
        assert sync._rebuild_due(db) is False  # nothing to match the roll with yet
        db.add(Fill(**option, side="sell_to_close", price=Decimal(200), executed_at=datetime(2026, 10, 29, 12), raw_email_id="new",
                    strike=Decimal(110), expiration=date(2099, 11, 27)))
        db.commit()
        assert sync._rebuild_due(db) is True
    with Session(engine) as db:
        assert {f.raw_email_id for f in db.exec(select(Fill)).all()} == {"old", "new"}
    rebuild(engine)
    with Session(engine) as db:
        assert sync._rebuild_due(db) is False
        assert sum(t.realized_pnl for t in db.exec(select(Trade)).all()) == Decimal(100)


@pytest.mark.parametrize("path", ["route", "job"])
def test_a_rebuild_during_a_resync_leaves_no_second_copy_of_a_trade(engine, monkeypatch, path):
    """Gmail takes minutes to read, and the monitor or a fill edit can rebuild meanwhile."""
    with Session(engine) as db:
        db.add(fill("manual:1", "buy", 10, 100, datetime(2026, 11, 12, 10, 0)))
        db.commit()

    def poll(**_kw):
        rebuild(engine)
        return [ParsedFill("NBIS", "buy", Decimal(5), Decimal(90), datetime(2026, 1, 5, 10, tzinfo=ET), "stock", "email", "0001", "roth_ira")]

    monkeypatch.setattr(gmail_poller, "poll_new_fills", poll)
    monkeypatch.setattr(fills_router, "restore_manual_fills_from_backup", lambda _s: 0)
    with Session(engine) as db:
        resync(db, path)
        assert [(t.status, float(t.contracts)) for t in db.exec(select(Trade)).all()] == [("open", 15.0)]


@pytest.mark.parametrize("path", ["route", "job"])
def test_a_roll_matched_during_a_resync_is_matched_again_on_the_whole_book(engine, monkeypatch, path):
    """With the emailed buy of the 110 call missing, its sale looks like a roll's new leg; with it, the roll has no match."""
    option = {"account_id": ACCOUNT, "ticker": "NBIS", "instrument_type": "option", "option_type": "call", "contracts": Decimal(2)}
    with Session(engine) as db:
        db.add(Fill(**option, side="buy_to_open", price=Decimal(100), executed_at=datetime(2026, 10, 26, 10), raw_email_id="manual:1",
                    strike=Decimal(100), expiration=date(2099, 11, 20)))
        db.add(Fill(**option, side="sell_to_close", price=Decimal(200), executed_at=datetime(2026, 10, 29, 12), raw_email_id="manual:2",
                    strike=Decimal(110), expiration=date(2099, 11, 27)))
        db.add(OptionRollOrder(raw_email_id="roll", ticker="NBIS", contracts=Decimal(2), net_per_contract=Decimal(50),
                               credit_mentioned=False, executed_at=datetime(2026, 10, 29, 11)))
        db.commit()

    def poll(**_kw):
        rebuild(engine)
        return [ParsedFill("NBIS", "buy_to_open", Decimal(2), Decimal(150), datetime(2026, 10, 27, 10, tzinfo=ET), "option", "email", "0001",
                           "roth_ira", "call", Decimal(110), date(2099, 11, 27))]

    monkeypatch.setattr(gmail_poller, "poll_new_fills", poll)
    monkeypatch.setattr(fills_router, "restore_manual_fills_from_backup", lambda _s: 0)
    with Session(engine) as db:
        resync(db, path)
        assert {(float(t.strike), t.status, t.realized_pnl and float(t.realized_pnl)) for t in db.exec(select(Trade)).all()} == {
            (100.0, "open", None), (110.0, "closed", 100.0)}
        assert {f.raw_email_id for f in db.exec(select(Fill)).all()} == {"manual:1", "manual:2", "email"}


@pytest.mark.parametrize("path", ["route", "job"])
def test_a_resync_reads_all_of_gmail_even_when_a_newer_manual_fill_stays(engine, monkeypatch, path):
    """A search from the newest fill would never look at the history before it."""
    with Session(engine) as db:
        db.add(fill("old-email", "buy", 10, 100, datetime(2026, 1, 12, 10, 0)))
        db.add(fill("manual:1", "buy", 1, 100, datetime(2026, 11, 12, 10, 0)))
        db.commit()
    asked = []
    monkeypatch.setattr(gmail_poller, "poll_new_fills", lambda **kw: asked.append(kw.get("since_date")) or [])
    monkeypatch.setattr(fills_router, "restore_manual_fills_from_backup", lambda _s: 0)
    with Session(engine) as db:
        resync(db, path)
        assert asked == [None]
        fills_router._import_fills_from_gmail(db)  # an ordinary import still searches from the newest fill
    assert asked[1] == "2026/11/11"


def email_fill(raw_id, side, contracts, price, at):
    return ParsedFill("NBIS", side, Decimal(str(contracts)), Decimal(str(price)), at.replace(tzinfo=ET), "stock", raw_id, "0001", "roth_ira")


def resync_book(engine):
    """Two email trades, each entry enriched, the first with a review; plus fills no email made. Returns the ids."""
    from app.models import FillMarketContext

    with Session(engine) as db:
        db.add_all([fill("right-buy", "buy", 10, 100, datetime(2026, 1, 12, 10)), fill("right-sell", "sell", 10, 110, datetime(2026, 1, 12, 11)),
                    fill("wrong-buy", "buy", 5, 50, datetime(2026, 2, 12, 10)), fill("wrong-sell", "sell", 5, 60, datetime(2026, 2, 12, 11)),
                    fill("no-email", "buy", 1, 10, datetime(2026, 3, 12, 10)), fill("webull:1", "buy", 1, 10, datetime(2026, 3, 12, 11))])
        db.commit()
        ids = {f.raw_email_id: f.id for f in db.exec(select(Fill)).all()}
        for raw_id in ("right-buy", "wrong-buy"):
            db.add(FillMarketContext(fill_id=ids[raw_id], data_source="alpaca_iex", fetched_at=datetime(2026, 1, 13)))
        db.commit()
    rebuild(engine)
    with Session(engine) as db:
        db.get(Trade, ids["right-buy"]).ai_review = '{"summary": "kept"}'
        db.commit()
    return ids


RESYNC_EMAILS = [email_fill("right-buy", "buy", 10, 100, datetime(2026, 1, 12, 10)), email_fill("right-sell", "sell", 10, 110, datetime(2026, 1, 12, 11)),
                 email_fill("wrong-buy", "buy", 5, 55, datetime(2026, 2, 12, 10)), email_fill("wrong-sell", "sell", 5, 60, datetime(2026, 2, 12, 11)),
                 email_fill("missed", "buy", 2, 20, datetime(2026, 3, 20, 10))]


def check_resynced(engine, ids, result):
    from app.models import FillMarketContext

    with Session(engine) as db:
        assert (result["saved"], result["corrected"], result["kept"]) == (1, 1, 1)
        fills = {f.raw_email_id: f for f in db.exec(select(Fill)).all()}
        assert {k: f.id for k, f in fills.items() if k != "missed"} == ids and float(fills["wrong-buy"].price) == 55
        # A corrected fill is enriched again; a right one keeps its context, its trade and the trade's review.
        assert set(db.exec(select(FillMarketContext.fill_id)).all()) == {ids["right-buy"]}
        trades = {t.id: t for t in db.exec(select(Trade)).all()}
        assert float(trades[ids["right-buy"]].realized_pnl) == 100 and trades[ids["right-buy"]].ai_review == '{"summary": "kept"}'
        assert float(trades[ids["wrong-buy"]].realized_pnl) == 25


@pytest.fixture
def keyed(engine):
    """SQLite with its foreign keys enforced, as Postgres does."""
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
    return engine


def test_a_resync_corrects_wrong_fills_adds_missed_ones_and_leaves_the_rest(keyed, monkeypatch):
    ids = resync_book(keyed)
    monkeypatch.setattr(gmail_poller, "poll_new_fills", lambda **_kw: list(RESYNC_EMAILS))
    with Session(keyed) as db:
        result = fills_router.resync_from_gmail(db, "test")
        db.commit()
    check_resynced(keyed, ids, result)


@pytest.mark.parametrize("path", ["route", "job"])
def test_a_resync_gmail_cannot_finish_changes_nothing(keyed, monkeypatch, path):
    ids = resync_book(keyed)

    def broken(**kw):
        assert kw["strict"] is True  # one unreadable message stops it, never a skipped fill
        raise gmail_poller.GmailPollingError("gmail is down")

    monkeypatch.setattr(gmail_poller, "poll_new_fills", broken)
    with Session(keyed) as db, pytest.raises(HTTPException):
        resync(db, path)
    with Session(keyed) as db:
        assert {f.raw_email_id: f.id for f in db.exec(select(Fill)).all()} == ids
        assert len(db.exec(select(Trade)).all()) == 3


def test_a_resync_that_fails_while_writing_changes_nothing(keyed, monkeypatch):
    ids = resync_book(keyed)
    monkeypatch.setattr(gmail_poller, "poll_new_fills", lambda **_kw: list(RESYNC_EMAILS))
    monkeypatch.setattr(fills_router, "_persist_rebuild", lambda *_a, **_k: 1 / 0)
    with Session(keyed) as db, pytest.raises(ZeroDivisionError):
        fills_router.resync_from_gmail(db, "test")
    with Session(keyed) as db:
        assert {f.raw_email_id: (f.id, float(f.price)) for f in db.exec(select(Fill)).all()}["wrong-buy"] == (ids["wrong-buy"], 50.0)
        assert len(db.exec(select(Trade)).all()) == 3


def option_email(raw_id, side, strike, price, at, contracts=2):
    return ParsedFill("NBIS", side, Decimal(contracts), Decimal(price), at.replace(tzinfo=ET), "option", raw_id, "0001", "roth_ira", "call",
                      Decimal(strike), date(2099, 11, 20))


def option_fill(email):
    return Fill(account_id=ACCOUNT, raw_email_id=email.raw_email_id, **fills_router._parsed_values(email))


@pytest.mark.parametrize("change", ["none", "same ticker", "another ticker"])
def test_a_resync_keeps_a_rolled_trades_review_and_tags(keyed, monkeypatch, change):
    emails = [option_email("old", "buy_to_open", 100, 100, datetime(2026, 10, 28, 10)),
              option_email("new", "sell_to_close", 110, 200, datetime(2026, 10, 29, 12))]
    with Session(keyed) as db:
        db.add_all([option_fill(e) for e in emails])
        db.add(OptionRollOrder(raw_email_id="roll", ticker="NBIS", contracts=Decimal(2), net_per_contract=Decimal(50),
                               credit_mentioned=False, executed_at=datetime(2026, 10, 29, 11)))
        db.commit()
    rebuild(keyed)
    with Session(keyed) as db:
        tag = Tag(name="t", source="manual")
        db.add(tag)
        db.flush()
        ids = {t.id for t in db.exec(select(Trade)).all()}
        legs = {f.raw_email_id: f.id for f in db.exec(select(Fill)).all()}
        assert len(ids) == 2 and len(legs) == 4
        for trade in db.exec(select(Trade)).all():
            trade.ai_review = '{"summary": "kept"}'
            db.add(TradeTag(trade_id=trade.id, tag_id=tag.id))
        db.commit()
    if change == "same ticker":
        emails[0] = replace(emails[0], price=Decimal(120))
    elif change == "another ticker":
        emails.append(replace(email_fill("other", "buy", 1, 10, datetime(2026, 11, 2, 10)), ticker="MU"))
    monkeypatch.setattr(gmail_poller, "poll_new_fills", lambda **_kw: emails)
    with Session(keyed) as db:
        fills_router.resync_from_gmail(db, "test")
        db.commit()
    with Session(keyed) as db:
        fills = {f.raw_email_id: f for f in db.exec(select(Fill)).all()}
        assert {k: f.id for k, f in fills.items() if k != "other"} == legs
        # The roll's own legs follow a corrected buy: closed at its cost, opened at that cost plus the net.
        cost = 120 if change == "same ticker" else 100
        assert sorted(float(f.price) for k, f in fills.items() if k.startswith("roll:")) == [cost, cost + 50]
        trades = {t.id: t for t in db.exec(select(Trade)).all()}
        assert ids <= set(trades) and all("kept" in trades[i].ai_review for i in ids)
        assert {t.trade_id for t in db.exec(select(TradeTag)).all()} == ids


@pytest.mark.parametrize("change", ["none", "a stock buy", "the old contract's price"])
def test_a_resync_leaves_a_resolved_roll_alone_despite_a_later_orphan_sale(keyed, monkeypatch, change):
    """The orphan sale would make the match ambiguous; a resolved roll is not matched again for it."""
    emails = [option_email("old", "buy_to_open", 100, 100, datetime(2026, 10, 28, 10)),
              option_email("new", "sell_to_close", 110, 200, datetime(2026, 10, 29, 12))]
    orphan = option_email("orphan", "sell_to_close", 130, 90, datetime(2026, 10, 30, 12))
    with Session(keyed) as db:
        db.add_all([option_fill(e) for e in emails])
        db.add(OptionRollOrder(raw_email_id="roll", ticker="NBIS", contracts=Decimal(2), net_per_contract=Decimal(50),
                               credit_mentioned=False, executed_at=datetime(2026, 10, 29, 11)))
        db.commit()
    rebuild(keyed)
    with Session(keyed) as db:
        db.add(option_fill(orphan))
        db.commit()
    if change == "a stock buy":
        emails.append(email_fill("stock", "buy", 1, 10, datetime(2026, 11, 2, 10)))
    elif change == "the old contract's price":
        emails[0] = replace(emails[0], price=Decimal(120))
    monkeypatch.setattr(gmail_poller, "poll_new_fills", lambda **_kw: [*emails, orphan])
    with Session(keyed) as db:
        fills_router.resync_from_gmail(db, "test")
        db.commit()
        legs = db.exec(select(Fill).where(Fill.raw_email_id.like("roll:%"))).all()
        cost = 120 if change == "the old contract's price" else 100
        assert sorted(float(f.price) for f in legs) == [cost, cost + 50]


def test_a_resync_reprices_a_chain_of_rolls_and_keeps_its_trades(keyed, monkeypatch):
    """100 rolls to 110; 110 is sold, bought back and rolled to 120. A corrected first buy moves only the first roll's cost."""
    emails = [option_email("a", "buy_to_open", 100, 100, datetime(2026, 10, 1, 10)),
              option_email("b", "sell_to_close", 110, 200, datetime(2026, 10, 3, 10)),
              option_email("c", "buy_to_open", 110, 80, datetime(2026, 10, 5, 10)),
              option_email("d", "sell_to_close", 120, 300, datetime(2026, 10, 7, 10))]
    with Session(keyed) as db:
        db.add_all([option_fill(e) for e in emails])
        db.add_all([OptionRollOrder(raw_email_id=f"roll{day}", ticker="NBIS", contracts=Decimal(2), net_per_contract=Decimal(50),
                                    credit_mentioned=False, executed_at=datetime(2026, 10, day, 10)) for day in (2, 6)])
        db.commit()
    rebuild(keyed)
    with Session(keyed) as db:
        before = {f.raw_email_id: f.id for f in db.exec(select(Fill)).all()}
        trades = {t.id for t in db.exec(select(Trade)).all()}
        assert len(before) == 8
    monkeypatch.setattr(gmail_poller, "poll_new_fills", lambda **_kw: [replace(emails[0], price=Decimal(120)), *emails[1:]])
    with Session(keyed) as db:
        fills_router.resync_from_gmail(db, "test")
        db.commit()
    with Session(keyed) as db:
        fills = {f.raw_email_id: f for f in db.exec(select(Fill)).all()}
        assert {k: f.id for k, f in fills.items()} == before and {t.id for t in db.exec(select(Trade)).all()} == trades
        assert [float(fills[k].price) for k in ("roll:roll2:close", "roll:roll2:open", "roll:roll6:close", "roll:roll6:open")] == [120, 170, 80, 130]


def roll_order(raw_id, day):
    return OptionRollOrder(raw_email_id=raw_id, ticker="NBIS", contracts=Decimal(2), net_per_contract=Decimal(50), credit_mentioned=False,
                           executed_at=datetime(2026, 10, day, 10))


def test_a_resync_undoes_a_roll_when_a_missed_email_shows_the_old_contract_sold_later(keyed, monkeypatch):
    emails = [option_email("a", "buy_to_open", 100, 100, datetime(2026, 10, 1, 10)),
              option_email("b", "sell_to_close", 110, 200, datetime(2026, 10, 3, 10))]
    with Session(keyed) as db:
        db.add_all([*(option_fill(e) for e in emails), roll_order("roll", 2)])
        db.commit()
    rebuild(keyed)
    missed = [option_email("c", "buy_to_open", 90, 300, datetime(2026, 9, 30, 10)),
              option_email("d", "sell_to_close", 100, 180, datetime(2026, 10, 4, 10))]
    monkeypatch.setattr(gmail_poller, "poll_new_fills", lambda **_kw: [*emails, *missed])
    with Session(keyed) as db:
        fills_router.resync_from_gmail(db, "test")
        db.commit()
        pnl = {float(t.strike): float(t.realized_pnl) for t in db.exec(select(Trade)).all()}
    assert pnl == {90.0: 0.0, 100.0: 160.0, 110.0: -300.0}  # the 90 call was the one rolled


def test_a_resync_that_adds_an_earlier_roll_reprices_the_later_one_and_undoes_a_leg_edit(keyed, monkeypatch):
    emails = [option_email("a", "buy_to_open", 100, 100, datetime(2026, 10, 1, 10)),
              option_email("b", "buy_to_open", 100, 300, datetime(2026, 10, 1, 11)),
              option_email("d", "sell_to_close", 120, 400, datetime(2026, 10, 7, 10))]
    with Session(keyed) as db:
        db.add_all([*(option_fill(e) for e in emails), roll_order("later", 6)])
        db.commit()
    rebuild(keyed)
    with Session(keyed) as db:
        leg = db.exec(select(Fill).where(Fill.raw_email_id == "roll:later:open")).one()
        assert float(leg.price) == 150
        leg.contracts = Decimal(1)
        db.commit()
    missed = [ParsedRoll("NBIS", Decimal(2), Decimal(50), False, datetime(2026, 10, 2, 10, tzinfo=ET), "earlier"),
              option_email("c", "sell_to_close", 110, 200, datetime(2026, 10, 3, 10))]
    monkeypatch.setattr(gmail_poller, "poll_new_fills", lambda **_kw: [*emails, *missed])
    with Session(keyed) as db:
        fills_router.resync_from_gmail(db, "test")
        db.commit()
        legs = {f.raw_email_id: (float(f.contracts), float(f.price)) for f in db.exec(select(Fill)).all() if f.raw_email_id.startswith("roll:")}
    assert legs == {"roll:earlier:close": (2, 100), "roll:earlier:open": (2, 150), "roll:later:close": (2, 300), "roll:later:open": (2, 350)}


def _buy(day, strike, price, contracts=2):
    return option_email(f"buy{day}", "buy_to_open", strike, price, datetime(2026, 10, day, 10), contracts)


def _sell(day, strike, price, contracts=2):
    return option_email(f"sell{day}", "sell_to_close", strike, price, datetime(2026, 10, day, 10), contracts)


def _roll(day, contracts=2):
    return ParsedRoll("NBIS", Decimal(contracts), Decimal(50), False, datetime(2026, 10, day, 10, tzinfo=ET), f"roll{day}")


# Each book resolves its rolls differently while the emails of the days in the second value are missing.
ROLL_BOOKS = {
    "a later roll took the contract an earlier one needs": (
        [_buy(1, 100, 100), _roll(2), _sell(3, 110, 200), _buy(4, 90, 300), _roll(6), _sell(7, 120, 400)], {2, 3, 4}),
    "each roll changes the cost of the next": (
        [_buy(1, 100, 100), _roll(2), _sell(3, 120, 80), _buy(4, 100, 100, 1), _buy(5, 110, 100, 3), _roll(6, 3), _sell(7, 130, 80, 3),
         _buy(8, 110, 300, 3), _roll(9, 3), _sell(10, 140, 80, 3)], {2, 5}),
    "a missed roll comes before the new contract is sold": (
        [_buy(1, 100, 162), _roll(2, 1), _sell(3, 120, 189, 1), _roll(4, 1), _sell(5, 110, 67, 1)], {3, 4}),
    "one missed buy changes both rolls": (
        [_buy(1, 105, 50), _buy(2, 104, 50), _buy(3, 105, 50), _buy(4, 104, 50), _roll(5, 4), _sell(6, 101, 80, 4), _roll(10, 1),
         _sell(11, 103, 80, 1), _sell(12, 104, 120, 3)], {3}),
}


@pytest.mark.parametrize("book", ROLL_BOOKS)
def test_a_resync_pairs_rolls_as_a_fresh_import_would_and_a_second_one_changes_nothing(keyed, monkeypatch, book):
    emails, missing = ROLL_BOOKS[book]

    def contents(db):
        return {f.raw_email_id: (f.id, f.side, float(f.strike), float(f.contracts), float(f.price)) for f in db.exec(select(Fill)).all()}

    def load(emails):
        monkeypatch.setattr(gmail_poller, "poll_new_fills", lambda **_kw: emails)
        with Session(keyed) as db:
            fills_router.resync_from_gmail(db, "test")
            db.commit()
            return contents(db)

    def without_ids(book):
        return {raw_id: values[1:] for raw_id, values in book.items()}

    fresh = without_ids(load(emails))
    assert sum(raw_id.startswith("roll:") for raw_id in fresh) == 2 * sum(isinstance(e, ParsedRoll) for e in emails)
    with Session(keyed) as db:
        fills_router._clear_derived_trade_data(db)
        for row in [*db.exec(select(Fill)).all(), *db.exec(select(OptionRollOrder)).all()]:
            db.delete(row)
        db.commit()
    before = load([e for e in emails if e.executed_at.day not in missing])
    after = load(emails)
    assert without_ids(after) == fresh != without_ids(before)
    assert all(after[raw_id][0] == values[0] for raw_id, values in before.items())
    assert load(emails) == after


def test_a_missed_roll_the_resync_cannot_place_does_not_change_the_later_ones(keyed, monkeypatch):
    """Two contracts could be the missed roll's. Its later match must not lean on legs that were priced without it."""
    emails = [_buy(1, 100, 100, 1), _buy(2, 100, 200, 3), _buy(3, 90, 50, 2), _roll(4, 1), _sell(5, 110, 200, 1), _roll(6, 3), _sell(7, 120, 400, 3),
              _roll(8, 2), _sell(9, 130, 500, 2)]

    def load(emails):
        monkeypatch.setattr(gmail_poller, "poll_new_fills", lambda **_kw: emails)
        with Session(keyed) as db:
            fills_router.resync_from_gmail(db, "test")
            db.commit()
            return {f.raw_email_id: (f.id, f.strike, f.price) for f in db.exec(select(Fill)).all()}

    before = load([e for e in emails if e.raw_email_id != "roll4"])
    assert sum(raw_id.startswith("roll:") for raw_id in before) == 4
    after = load(emails)
    assert load(emails) == after
    assert not any(raw_id.startswith("roll:roll4") for raw_id in after)
    assert {k: v[0] for k, v in after.items() if k.startswith("roll:")} == {k: v[0] for k, v in before.items() if k.startswith("roll:")}


def test_a_resync_undoes_an_edit_that_made_a_roll_leg_a_stock_fill(keyed, monkeypatch):
    emails = [_buy(1, 100, 100), _roll(2), _sell(3, 110, 200)]
    monkeypatch.setattr(gmail_poller, "poll_new_fills", lambda **_kw: emails)
    with Session(keyed) as db:
        fills_router.resync_from_gmail(db, "test")
        db.commit()
        leg = db.exec(select(Fill).where(Fill.raw_email_id == "roll:roll2:open")).one()
        leg_id = leg.id
        leg.instrument_type, leg.option_type, leg.strike, leg.expiration, leg.side = "stock", None, None, None, "buy"
        db.commit()
        fills_router.resync_from_gmail(db, "test")
        db.commit()
        leg = db.get(Fill, leg_id)
        assert (leg.instrument_type, leg.side, float(leg.strike)) == ("option", "buy_to_open", 110)


def test_a_corrected_fill_keeps_its_account_when_the_email_names_none_and_stays_paired_as_a_mismatch(keyed, monkeypatch):
    with Session(keyed) as db:
        bought = fill("buy", "buy", 1, 193, datetime(2026, 1, 12, 10))
        db.add_all([bought, fill("sell", "sell", 1, 500, datetime(2026, 1, 12, 11))])
        db.flush()
        db.add(RobinhoodReconciliation(key="order:1", order_id="1", fill_id=bought.id, outcome="matched", mode="on", account_last4="0001",
                                       instrument_type="stock", ticker="NBIS", side="buy"))
        db.commit()
        bought_id = bought.id
    monkeypatch.setattr(gmail_poller, "poll_new_fills", lambda **_kw: [
        replace(email_fill("buy", "buy", 1, 150, datetime(2026, 1, 12, 10)), account_last4=""),
        replace(email_fill("sell", "sell", 1, 500, datetime(2026, 1, 12, 11)), account_last4="")])
    with Session(keyed) as db:
        assert fills_router.resync_from_gmail(db, "test")["corrected"] == 1
        db.commit()
    with Session(keyed) as db:
        assert float(db.exec(select(Trade)).one().realized_pnl) == 350
        assert {f.account_id for f in db.exec(select(Fill)).all()} == {ACCOUNT}
        row = db.exec(select(RobinhoodReconciliation)).one()  # still paired, so no other order can call it a duplicate
        assert (row.fill_id, row.outcome, float(row.journal_price)) == (bought_id, "mismatch", 150)


def test_an_edited_manual_fill_is_what_the_backup_restores(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("TJ_MANUAL_FILLS_BACKUP", str(tmp_path / "manual.json"))
    monkeypatch.setattr("app.engine.enricher.enrich_fills", lambda *_a, **_k: None)
    app = FastAPI()
    app.include_router(fills_router.router, prefix="/fills")

    def session():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_session] = session
    body = {"account_id": str(ACCOUNT), "ticker": "NBIS", "instrument_type": "option", "option_type": "call", "strike": "100",
            "expiration": str(date(2099, 1, 16)), "side": "buy_to_open", "contracts": "1", "price": "330",
            "executed_at": "2026-11-12T10:00:00"}
    with TestClient(app) as client:
        made = client.post("/fills", json=body).json()["fill"]
        assert client.put(f"/fills/{made['id']}", json={**body, "price": "250", "contracts": "2"}).status_code == 200
    with Session(engine) as db:
        fills_router._clear_derived_trade_data(db)
        db.delete(db.get(Fill, uuid.UUID(made["id"])))
        db.commit()
        assert fills_router.restore_manual_fills_from_backup(db) == 1
        restored = db.get(Fill, uuid.UUID(made["id"]))
        assert (float(restored.price), float(restored.contracts)) == (250.0, 2.0)
