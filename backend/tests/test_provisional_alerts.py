"""Position pings from a provisional Robinhood fill: the cut line, the cross and the no-exit check a minute after the buy,
and the email path recording them as already sent instead of sending them again. Phone only; nothing is ordered."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.engine import ntfy, provisional_alerts, reconstructor
from app.engine.chart_math import ET
from app.engine.fill_interrupts import FillInterrupts
from app.engine.position_alerts import PositionAlerts
from app.engine.provisional_alerts import ProvisionalAlerts
from app.engine.tradier import TradierQuote
from app.models import Account, Fill, FillInterrupt, PhonePing, PositionAlert, RobinhoodExecution
from app.routers.fills import _rebuild_trades

ROTH = UUID(int=1)
WED = date(2026, 10, 21)
FRI = date(2026, 10, 23)
OCC = "SNDK261023C00230000"
n = iter(range(100, 10_000))
SWITCHES = ("PROVISIONAL_FILL_ALERTS", "FILL_INTERRUPTS_ENABLED", "CUT_LINE_PINGS", "POSITION_ALERTS_ENABLED",
            "POSITION_CUT_LINE_ALERTS", "POSITION_NO_EXIT_ALERTS")


def at(hhmm: str, day: date = WED) -> float:
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=ET).timestamp()


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class Calendar:
    def hours(self, day):
        return {"status": "open", "open": 570, "close": 960}


class _Wednesday(date):
    @classmethod
    def today(cls):
        return WED


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setattr(reconstructor, "expiry_cutoff", lambda now=None: _Wednesday.today())
    for name in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "ALERT_APP_URL", "COPILOT_ENABLED", "PING_QUIET_MINUTES"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("app.engine.leak_bill._bars", lambda *args, **kwargs: [])
    for name in SWITCHES:
        monkeypatch.setenv(name, "true")
    monkeypatch.setenv("RADAR_ENABLED", "false")
    monkeypatch.setenv("PING_IMAGES_ENABLED", "false")
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example/topic")


@pytest.fixture
def engine():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Account(id=ROTH, name="Roth", type="roth_ira", last4="8267"))  # Robinhood accounts leave broker empty
        db.commit()
    yield engine
    engine.dispose()


@pytest.fixture
def regular_sends(monkeypatch):
    """What the email path's senders hand to ntfy."""
    out = []
    monkeypatch.setattr(ntfy, "publish", lambda title, body, **kw: out.append((title, body)))
    return out


class Book:
    """The order history as the pass in memory holds it: filled lines, working orders, recorded executions."""

    def __init__(self, engine, clock):
        self.engine, self.clock, self.lines, self.working, self.read = engine, clock, [], [], True

    def buy(self, hhmm, qty=2, avg=4.00, order="o-1", pairing="provisional", strike=230, expiry="2026-10-23", action="buy_to_open",
            legs=1, last4="8267"):
        self.lines.append({"order_id": order, "last4": last4, "instrument": "option", "symbol": "SNDK", "action": action,
                           "option_type": "call", "strike": strike, "expiry": expiry, "filled": qty, "avg": avg,
                           "filled_at": at(hhmm), "legs": legs, "pairing": pairing, "working": False})
        with Session(self.engine) as db:
            db.add(RobinhoodExecution(execution_id=f"x-{order}", order_id=order, account_last4=last4, instrument_type="option",
                                      ticker="SNDK", side=action, option_type="call", strike=Decimal(str(strike)),
                                      expiration=date.fromisoformat(expiry), contracts=Decimal(qty), price=Decimal(str(avg * 100)),
                                      executed_at=datetime.fromtimestamp(at(hhmm), ET).replace(tzinfo=None), order_state="filled"))
            db.commit()

    def filled(self, now):
        return list(self.lines)

    def orders(self, now):
        return (list(self.working), now) if self.read else None


class Quotes:
    def __init__(self, clock):
        self.clock, self.bid = clock, None

    def __call__(self, symbols):
        if self.bid is None:
            return {}
        stamp = int((self.clock() - 5) * 1000)
        return {s: TradierQuote(symbol=s, bid=self.bid, ask=round(self.bid + 0.04, 2), bid_date=stamp, ask_date=stamp) for s in symbols}


@pytest.fixture
def world(engine):
    clock = Clock(at("09:59"))
    book, quotes, sent = Book(engine, clock), Quotes(clock), []
    early = ProvisionalAlerts(engine, Calendar(), clock=clock, filled=book.filled, orders=book.orders, quotes=quotes,
                              send=lambda title, body, **kw: sent.append((title, body, kw)))
    return clock, book, quotes, sent, early


def run_at(clock, watcher, *times):
    for hhmm in times:
        clock.now = at(hhmm)
        watcher.run()


def email_fill(engine, when, qty=2, price=400, strike=230, expiration=FRI):
    """The buy's fill email arriving: the journal's fill, as the email import writes it."""
    i = next(n)
    with Session(engine) as db:
        db.add(Fill(id=UUID(int=i), account_id=ROTH, ticker="SNDK", instrument_type="option", side="buy_to_open", contracts=qty,
                    price=price, executed_at=datetime.fromisoformat(when), raw_email_id=f"gmail:{i}", option_type="call",
                    strike=strike, expiration=expiration))
        db.commit()
        _rebuild_trades(db, "test")
        db.commit()


def pings(engine):
    with Session(engine) as db:
        return db.exec(select(PhonePing).where(PhonePing.sender == provisional_alerts.SENDER).order_by(PhonePing.decided_at)).all()


# ------------------------------------------------------------------ the early pings

def test_a_provisional_short_dated_buy_gets_its_cut_line_a_minute_after_the_fill_once(engine, world):
    clock, book, quotes, sent, early = world
    early.started_at = at("09:00")
    book.buy("10:00")  # 2 SNDK 230C @ $4.00, two days to expiry: cut line $2.80
    run_at(clock, early, "10:01", "10:02", "10:03")
    assert [t for t, _, _ in sent] == ["Cut line $2.80: SNDK 230C"]
    body = sent[0][1]
    assert body.startswith("Cut line $2.80: 30% under your $4.00 entry, −$240 on 2 contracts")
    assert body.endswith(provisional_alerts.NOTE)
    [ping] = pings(engine)
    assert (ping.kind, ping.anchor, ping.source_id) == ("cut_line", f"{ROTH}:rh-order:o-1", "o-1:cut_line")
    assert ping.delivered_at is not None


def test_the_email_path_records_the_early_cut_line_as_sent_and_does_not_send_it_again(engine, world, regular_sends):
    clock, book, quotes, sent, early = world
    early.started_at = at("09:00")
    book.buy("10:00")
    run_at(clock, early, "10:01")
    assert len(sent) == 1
    email_fill(engine, "2026-10-21T10:00")  # the email lands at 10:09
    interrupts = FillInterrupts(engine, Calendar(), clock=clock)
    interrupts.started_at = at("09:00")
    run_at(clock, interrupts, "10:09")
    interrupts.deliver()
    with Session(engine) as db:
        [row] = db.exec(select(FillInterrupt)).all()
    assert (row.kinds, row.delivery) == ("cut_line", "sent")
    assert row.last_error.startswith("Sent 10:01 AM from Robinhood's order history")
    assert regular_sends == []
    [ping] = pings(engine)
    assert ping.anchor == f"{ROTH}:{row.position_key}" and ping.trade_id == row.trade_id  # one ping, on the journal position
    run_at(clock, early, "10:10")  # the journal holds it now: nothing more from the order history
    assert len(sent) == 1


def test_a_next_day_buy_over_the_cap_leads_the_early_ping_and_the_email_path_records_both_as_said(engine, world, regular_sends,
                                                                                                    monkeypatch):
    monkeypatch.setenv("SIZE_GUARD_ENABLED", "true")
    clock, book, quotes, sent, early = world
    early.started_at = at("09:00")
    book.buy("10:00", qty=4, expiry="2026-10-22")  # 4 SNDK 230C @ $4.00 = $1,600 on Thursday's expiry, a Wednesday buy
    run_at(clock, early, "10:01", "10:02")
    assert [t for t, _, _ in sent] == ["Size $1,600 on tomorrow's expiry: SNDK 230C"]
    assert "Your cap is $1,000. Selling 2 of 4 gets you under." in sent[0][1] and "Cut line $2.80" in sent[0][1]
    [ping] = pings(engine)
    assert ping.kind == "cut_line" and ping.cut_details["size"] is True
    email_fill(engine, "2026-10-21T10:00", qty=4, expiration=date(2026, 10, 22))
    interrupts = FillInterrupts(engine, Calendar(), clock=clock)
    interrupts.started_at = at("09:00")
    run_at(clock, interrupts, "10:09")
    interrupts.deliver()
    with Session(engine) as db:
        [row] = db.exec(select(FillInterrupt)).all()
    assert (row.kinds, row.delivery, row.title) == ("next_day_size,cut_line", "sent", sent[0][0])  # the leak bill sees it
    assert regular_sends == []  # one message, a minute after the buy


def test_a_cross_and_a_missing_exit_order_are_said_early_and_adopted_by_the_open_trade_alerts(engine, world, regular_sends, monkeypatch):
    monkeypatch.setenv("CUT_LINE_PINGS", "false")
    monkeypatch.setenv("PING_QUIET_MINUTES", "0")  # both, as each would go alone
    clock, book, quotes, sent, early = world
    book.buy("10:00")
    quotes.bid = 2.70  # mid $2.72: under the $2.80 line
    run_at(clock, early, "10:01")
    assert [t for t, _, _ in sent] == ["🔴 SNDK 230C -$256 (-32%), past your cut line $2.80. Cut it."]
    run_at(clock, early, "10:05")  # five minutes in and nothing working on Robinhood
    assert sent[-1][0] == "🔴 SNDK 230C: no sell order set, -$256 (-32%)"
    assert sent[-1][1].endswith(provisional_alerts.NOTE)
    assert [p.kind for p in pings(engine)] == ["cut_cross", "no_exit"]

    email_fill(engine, "2026-10-21T10:00")
    watcher = PositionAlerts(engine, Calendar(), clock=clock, quotes=quotes, underlying=lambda s: {}, orders=book.orders)
    run_at(clock, watcher, "10:09")
    watcher.deliver()
    with Session(engine) as db:
        rows = db.exec(select(PositionAlert).order_by(PositionAlert.kind)).all()
    assert [(a.kind, a.delivery) for a in rows] == [("cut_cross", "sent"), ("no_exit", "sent")]
    assert regular_sends == []
    assert {p.anchor for p in pings(engine)} == {f"{ROTH}:{rows[0].source_key}"}


def test_the_quiet_window_holds_an_early_ping_as_it_would_the_email_path_s(engine, world, regular_sends, monkeypatch):
    monkeypatch.setenv("CUT_LINE_PINGS", "false")
    clock, book, quotes, sent, early = world
    book.buy("10:00")
    quotes.bid = 2.70
    run_at(clock, early, "10:01", "10:05")  # the cross goes; the no-exit check minutes later for the same buy waits
    assert [p.kind for p in pings(engine)] == ["cut_cross", "no_exit"] and len(sent) == 1
    assert pings(engine)[1].decision == "suppressed"
    email_fill(engine, "2026-10-21T10:00")
    watcher = PositionAlerts(engine, Calendar(), clock=clock, quotes=quotes, underlying=lambda s: {}, orders=book.orders)
    run_at(clock, watcher, "10:08")
    watcher.deliver()
    with Session(engine) as db:
        rows = {a.kind: a.delivery for a in db.exec(select(PositionAlert)).all()}
    assert rows == {"cut_cross": "sent", "no_exit": "held"}  # the adopted cross keeps the window on the journal position
    assert regular_sends == []


def test_a_working_sell_order_or_no_current_read_keeps_the_no_exit_check_quiet(engine, world, monkeypatch):
    monkeypatch.setenv("CUT_LINE_PINGS", "false")
    clock, book, quotes, sent, early = world
    book.buy("10:00")
    book.working.append({"working": True, "action": "sell_to_close", "last4": "8267", "symbol": "SNDK", "instrument": "option",
                         "option_type": "call", "strike": 230, "expiry": "2026-10-23"})
    run_at(clock, early, "10:05", "10:06")
    book.working.clear()
    book.read = False
    run_at(clock, early, "10:07")
    assert sent == []


@pytest.mark.parametrize("case", ["matched", "two_legs", "sold", "add", "longer_dated", "switch_off", "after_hours"])
def test_what_the_order_history_does_not_speak_for(engine, world, monkeypatch, case):
    clock, book, quotes, sent, early = world
    early.started_at = at("09:00")
    quotes.bid = 2.00
    if case == "add":
        email_fill(engine, "2026-10-21T09:40")  # already held: a second buy is an add, the journal's alerts own it
    book.buy("10:00", pairing="matched" if case == "matched" else "provisional", legs=2 if case == "two_legs" else 1,
             expiry="2026-10-30" if case == "longer_dated" else "2026-10-23")
    if case == "sold":
        book.buy("10:00", order="o-2", action="sell_to_close")
    if case == "switch_off":
        for name in ("FILL_INTERRUPTS_ENABLED", "POSITION_ALERTS_ENABLED"):
            monkeypatch.setenv(name, "false")
    if case == "after_hours":
        run_at(clock, early, "16:01")
    else:
        run_at(clock, early, "10:01")
    assert sent == []  # a longer-dated buy has no cut line; its no-exit check is not due until 10:05


def test_an_early_ping_for_another_contract_or_time_is_not_adopted(engine, world, regular_sends):
    clock, book, quotes, sent, early = world
    early.started_at = at("09:00")
    book.buy("10:00")
    run_at(clock, early, "10:01")
    email_fill(engine, "2026-10-21T10:20")  # a different buy, 20 minutes on
    interrupts = FillInterrupts(engine, Calendar(), clock=clock)
    interrupts.started_at = at("09:00")
    run_at(clock, interrupts, "10:21")
    interrupts.deliver()
    with Session(engine) as db:
        [row] = db.exec(select(FillInterrupt)).all()
    assert row.delivery == "sent" and row.last_error is None
    assert [t for t, _ in regular_sends] == ["Cut line $2.80: SNDK 230C"]
    [ping] = pings(engine)
    assert ping.anchor == f"{ROTH}:rh-order:o-1"


def test_a_held_or_failed_early_ping_is_left_to_the_email_path(engine, world, regular_sends, monkeypatch):
    clock, book, quotes, sent, early = world
    early.started_at = at("09:00")

    def fail(*a, **k):
        raise ntfy.NtfyError("refused")
    early.send = fail
    book.buy("10:00")
    run_at(clock, early, "10:01")
    [ping] = pings(engine)
    assert ping.delivered_at is None and ping.reason.startswith("Not sent")
    email_fill(engine, "2026-10-21T10:00")
    interrupts = FillInterrupts(engine, Calendar(), clock=clock)
    interrupts.started_at = at("09:00")
    run_at(clock, interrupts, "10:03")
    interrupts.deliver()
    assert [t for t, _ in regular_sends] == ["Cut line $2.80: SNDK 230C"]


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("PROVISIONAL_FILL_ALERTS")
    assert not provisional_alerts.enabled()


# ------------------------------------------------------------------ review follow-ups

def sell_fill(engine, when, qty=2, price=380):
    i = next(n)
    with Session(engine) as db:
        db.add(Fill(id=UUID(int=i), account_id=ROTH, ticker="SNDK", instrument_type="option", side="sell_to_close", contracts=qty,
                    price=price, executed_at=datetime.fromisoformat(when), raw_email_id=f"gmail:{i}", option_type="call",
                    strike=230, expiration=FRI))
        db.commit()
        _rebuild_trades(db, "test")
        db.commit()


def test_after_a_round_trip_on_robinhood_the_reopening_is_the_held_buy(engine, world):
    clock, book, quotes, sent, early = world
    book.buy("10:00", order="o-1")
    book.buy("10:02", order="o-2", action="sell_to_close")
    book.buy("10:04", qty=3, avg=3.50, order="o-3")
    with Session(engine) as db:
        [buy] = provisional_alerts.buys(db, book.filled(at("10:05")), at("10:05"))
    assert (buy.order_id, buy.contracts, buy.price) == ("o-3", 3, 350)


def test_a_ping_one_position_adopted_is_not_taken_by_a_reopening_minutes_later(engine, world, regular_sends):
    clock, book, quotes, sent, early = world
    early.started_at = at("09:00")
    book.buy("10:00")
    run_at(clock, early, "10:01")
    email_fill(engine, "2026-10-21T10:00")
    interrupts = FillInterrupts(engine, Calendar(), clock=clock)
    interrupts.started_at = at("09:00")
    run_at(clock, interrupts, "10:02")
    interrupts.deliver()
    sell_fill(engine, "2026-10-21T10:02")
    email_fill(engine, "2026-10-21T10:04")  # reopened, the new buy's email
    run_at(clock, interrupts, "10:05")
    interrupts.deliver()
    with Session(engine) as db:
        rows = db.exec(select(FillInterrupt).order_by(FillInterrupt.executed_at)).all()
    assert [(r.kinds, r.delivery, r.last_error is None) for r in rows] == [("cut_line", "sent", False),
                                                                                ("cut_line,quick_reentry", "sent", True)]
    assert [t for t, _ in regular_sends] == ["Cut line $2.80: SNDK 230C"]  # the reopening got its own
    [ping] = pings(engine)
    assert ping.anchor == f"{ROTH}:{rows[0].position_key}"


def test_an_early_cross_joins_the_journal_position_even_when_the_cross_does_not_fire_again(engine, world, regular_sends, monkeypatch):
    monkeypatch.setenv("CUT_LINE_PINGS", "false")
    clock, book, quotes, sent, early = world
    book.buy("10:00")
    quotes.bid = 2.70
    run_at(clock, early, "10:01")
    assert [p.kind for p in pings(engine)] == ["cut_cross"]
    with Session(engine) as db:  # the follow-up pass found no trade for the order's anchor
        row = db.get(PhonePing, pings(engine)[0].id)
        row.then, row.judged_at = "unmatched", datetime(2026, 10, 21, 14, 2)
        db.add(row)
        db.commit()
    email_fill(engine, "2026-10-21T10:00")  # in at 10:04, the quote back above the line
    quotes.bid = 3.50
    watcher = PositionAlerts(engine, Calendar(), clock=clock, quotes=quotes, underlying=lambda s: {}, orders=book.orders)
    run_at(clock, watcher, "10:05")
    watcher.deliver()
    with Session(engine) as db:
        rows = {a.kind: (a.delivery, a.source_key) for a in db.exec(select(PositionAlert)).all()}
    assert rows["no_exit"][0] == "held"  # the quiet window sees the early cross on the same position
    assert rows["cut_cross"] == ("sent", rows["no_exit"][1]) and regular_sends == []
    assert pings(engine)[0].anchor == f"{ROTH}:{rows['no_exit'][1]}"
    assert (pings(engine)[0].then, pings(engine)[0].judged_at) == (None, None)  # judged again on the journal position


def test_a_reopening_is_provisional_while_only_the_earlier_round_trip_s_emails_are_in(engine, world):
    clock, book, quotes, sent, early = world
    book.buy("10:00", order="o-1", pairing="matched")
    book.buy("10:02", order="o-2", action="sell_to_close")
    book.buy("10:04", order="o-3")
    email_fill(engine, "2026-10-21T10:00")
    sell_fill(engine, "2026-10-21T10:02")  # that position is closed in the journal; the reopening's email is not in
    with Session(engine) as db:
        [buy] = provisional_alerts.buys(db, book.filled(at("10:05")), at("10:05"))
    assert buy.order_id == "o-3"


def test_an_early_ping_joins_the_reopening_not_the_round_trip_before_it(engine, world, regular_sends, monkeypatch):
    monkeypatch.setenv("CUT_LINE_PINGS", "false")
    monkeypatch.setenv("POSITION_NO_EXIT_ALERTS", "false")
    clock, book, quotes, sent, early = world
    book.buy("10:00", order="o-1")
    book.buy("10:02", order="o-2", action="sell_to_close")
    book.buy("10:04", order="o-3")
    quotes.bid = 2.70
    run_at(clock, early, "10:05")
    [ping] = pings(engine)
    assert ping.source_id == "o-3:cut_cross"
    email_fill(engine, "2026-10-21T10:00")  # all three emails land together
    sell_fill(engine, "2026-10-21T10:02")
    email_fill(engine, "2026-10-21T10:04")
    watcher = PositionAlerts(engine, Calendar(), clock=clock, quotes=quotes, underlying=lambda s: {}, orders=book.orders)
    run_at(clock, watcher, "10:08")
    watcher.deliver()
    with Session(engine) as db:
        [alert] = db.exec(select(PositionAlert)).all()
        reopened = db.exec(select(Fill).where(Fill.executed_at == datetime(2026, 10, 21, 10, 4))).one()
    assert (alert.kind, alert.delivery, alert.source_key) == ("cut_cross", "sent", reopened.raw_email_id)
    assert regular_sends == []
    assert pings(engine)[0].anchor == f"{ROTH}:{reopened.raw_email_id}"


def test_the_cross_states_p_and_l_on_what_is_still_held_while_the_line_stays_on_the_first_buy(engine, world, monkeypatch):
    monkeypatch.setenv("CUT_LINE_PINGS", "false")
    monkeypatch.setenv("POSITION_NO_EXIT_ALERTS", "false")
    clock, book, quotes, sent, early = world
    book.buy("10:00", qty=1, avg=4.00, order="o-1")
    book.buy("10:01", qty=1, avg=2.00, order="o-2")
    book.buy("10:02", qty=1, avg=2.80, order="o-3", action="sell_to_close")  # first in, first out: the $4 lot goes
    quotes.bid = 2.70  # mid $2.72: under the first buy's $2.80 line
    run_at(clock, early, "10:03")
    assert [t for t, _, _ in sent] == ["🟢 SNDK 230C +$72 (+36%), past your cut line $2.80. Cut it."]
    assert sent[0][1].startswith("1 contract, bid $2.70 vs your $2.00.")


def test_a_sale_between_one_order_s_executions_is_replayed_in_order(engine, world):
    clock, book, quotes, sent, early = world
    book.buy("10:04", qty=2, order="o-1")  # the order line: 2 filled, last at 10:04
    with Session(engine) as db:  # ...from two executions, 10:00 and 10:04, around a one-contract sale at 10:02
        db.exec(RobinhoodExecution.__table__.delete().where(RobinhoodExecution.order_id == "o-1"))
        for i, hhmm in enumerate(("10:00", "10:04")):
            db.add(RobinhoodExecution(execution_id=f"x-o-1-{i}", order_id="o-1", account_last4="8267", instrument_type="option",
                                      ticker="SNDK", side="buy_to_open", option_type="call", strike=Decimal(230), expiration=FRI,
                                      contracts=Decimal(1), price=Decimal(400),
                                      executed_at=datetime.fromtimestamp(at(hhmm), ET).replace(tzinfo=None), order_state="filled"))
        db.commit()
    book.buy("10:02", qty=1, order="o-2", action="sell_to_close")
    with Session(engine) as db:
        [buy] = provisional_alerts.buys(db, book.filled(at("10:05")), at("10:05"))
    assert (buy.order_id, buy.contracts) == ("o-1", 1)


def test_a_roll_s_closing_leg_closes_the_provisional_position(engine, world):
    clock, book, quotes, sent, early = world
    book.buy("10:00", order="o-1")
    book.buy("10:03", order="roll", action="sell_to_close", legs=2)  # rolled out: this contract sold as one leg of two
    book.lines.append({**book.lines[-1], "action": "buy_to_open", "strike": 235})  # the roll's new leg, another contract
    quotes.bid = 2.70
    run_at(clock, early, "10:04", "10:05")
    with Session(engine) as db:
        assert provisional_alerts.buys(db, book.filled(at("10:05")), at("10:05")) == []
    assert [t for t, _, _ in sent] == []


def test_an_add_to_a_position_a_roll_opened_is_not_a_first_buy(engine, world):
    clock, book, quotes, sent, early = world
    book.buy("10:00", order="roll", legs=2)  # rolled into this contract
    book.buy("10:02", qty=1, avg=3.00, order="o-2")  # then added one
    quotes.bid = 2.00
    run_at(clock, early, "10:03")
    with Session(engine) as db:
        assert provisional_alerts.buys(db, book.filled(at("10:03")), at("10:03")) == []
    assert sent == []


def test_a_partial_order_history_read_gives_no_provisional_lines(monkeypatch):
    """Holdings inferred from a read that missed an account or kind can miss an earlier order (a roll's entry), so the
    provisional pass reads only a whole pass."""
    from app.engine import robinhood_fills

    poller = robinhood_fills.Poller(None, None, now=lambda: 1_000.0, mode_fn=lambda: "true")
    line = {"filled_at": 990.0, "working": False}
    monkeypatch.setattr(robinhood_fills, "poller", poller)

    poller._desk = {"at": 995.0, "orders": [line], "whole": False}
    assert poller.filled(1_000.0) == [line]  # the desk still shows what it read
    assert provisional_alerts._read_filled(1_000.0) is None

    poller._desk = {"at": 995.0, "orders": [line], "whole": True}
    assert provisional_alerts._read_filled(1_000.0) == [line]


def test_a_restart_recovers_a_late_provisional_buy_and_its_bar_cross(engine, world, monkeypatch, regular_sends):
    from app.engine import cut_coverage
    clock, book, quotes, sent, early = world
    book.buy("10:00")
    clock.now = at("10:40")
    quotes.bid = 3.80
    early = ProvisionalAlerts(engine, Calendar(), clock=clock, filled=book.filled, orders=book.orders, quotes=quotes,
                              send=lambda title, body, **kw: sent.append((title, body, kw)))
    monkeypatch.setattr("app.engine.leak_bill._bars", lambda *args, **kw: [{"t": "2026-10-21T14:04:00Z", "l": 2.75, "c": 3.20}])
    early.run()
    assert [kwargs["kind"] for _, _, kwargs in sent] == ["cut_line", "cut_cross"]
    assert "late: bought at 10:00" in sent[0][1] and "10:04" in sent[1][0] and "Minute bar" in sent[1][1]
    email_fill(engine, "2026-10-21T10:00")
    clock.now = at("10:42")
    watcher = PositionAlerts(engine, Calendar(), clock=clock, quotes=quotes, orders=book.orders)
    watcher.run()
    watcher.deliver()
    interrupts = FillInterrupts(engine, Calendar(), clock=clock)
    interrupts.run()
    interrupts.deliver()
    assert regular_sends == []
    with Session(engine) as db:
        cross = db.exec(select(PositionAlert).where(PositionAlert.kind == "cut_cross")).one()
        assert (cross.cross_source, cross.crossed_at, cross.delivered_at) == (
            "minute_bar", datetime(2026, 10, 21, 14, 4), datetime(2026, 10, 21, 14, 40))
        coverage = cut_coverage.week(db, datetime(2026, 10, 20), datetime(2026, 10, 22))
        assert (coverage["late"], coverage["minute_bar"]) == (1, 1)


def test_switch_off_at_email_handoff_preserves_the_original_cross_when_reenabled(engine, world, monkeypatch, regular_sends):
    clock, book, quotes, sent, early = world
    monkeypatch.setenv("CUT_LINE_PINGS", "false")
    monkeypatch.setenv("POSITION_NO_EXIT_ALERTS", "false")
    book.buy("10:00")
    quotes.bid = 2.70
    run_at(clock, early, "10:01")
    email_fill(engine, "2026-10-21T10:00")
    monkeypatch.setenv("POSITION_CUT_LINE_ALERTS", "false")
    watcher = PositionAlerts(engine, Calendar(), clock=clock, quotes=quotes)
    run_at(clock, watcher, "10:03")
    with Session(engine) as db:
        assert db.exec(select(PositionAlert)).all() == []
    monkeypatch.setenv("POSITION_CUT_LINE_ALERTS", "true")
    quotes.bid = 3.90
    run_at(clock, watcher, "10:10")
    watcher.deliver()
    with Session(engine) as db:
        row = db.exec(select(PositionAlert)).one()
        assert (row.cross_source, row.cross_price, row.bid, row.detected_at, row.delivered_at) == (
            "quote", 272, 270, datetime(2026, 10, 21, 14, 1), datetime(2026, 10, 21, 14, 1))
    assert len(sent) == 1 and regular_sends == []


def test_email_arriving_during_a_provisional_cross_send_waits_for_its_receipt(engine, world, regular_sends, monkeypatch):
    clock, book, quotes, sent, early = world
    monkeypatch.setenv("CUT_LINE_PINGS", "false")
    monkeypatch.setenv("POSITION_NO_EXIT_ALERTS", "false")
    book.buy("10:00")
    quotes.bid = 2.70
    watcher = PositionAlerts(engine, Calendar(), clock=clock, quotes=quotes)
    def arrive_during_send(title, body, **kwargs):
        sent.append(title)
        email_fill(engine, "2026-10-21T10:00")
        watcher.run()
        watcher.deliver()
    early.send = arrive_during_send
    run_at(clock, early, "10:01")
    quotes.bid = 3.80
    run_at(clock, watcher, "10:02")
    watcher.deliver()
    with Session(engine) as db:
        row = db.exec(select(PositionAlert)).one()
        assert (row.delivery, row.cross_price, row.delivered_at) == ("sent", 272, datetime(2026, 10, 21, 14, 1))
    assert len(sent) == 1 and regular_sends == []
