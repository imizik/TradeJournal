"""The Sunday leak bill (app/engine/leak_bill.py): what breaking the leak rules cost over the week's long option trades."""
from datetime import date, datetime
import uuid

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.engine import leak_bill, notification_policy
from app.engine.chart_math import ET
from app.models import Account, Fill, Trade, TradeFill

ROTH = uuid.UUID("00000000-0000-4000-8000-000000000001")
SUNDAY = datetime(2026, 11, 22, 18, 5, tzinfo=ET).timestamp()
TUE, WED = date(2026, 11, 17), date(2026, 11, 18)


def ny(hour: int, minute: int = 0, day: int = 17) -> datetime:
    return datetime(2026, 11, day, hour, minute)


def bar(hour: int, minute: int, close: float, day: int = 17) -> dict:
    """A minute bar at a New York (EST) time; ``close`` is per share, as the provider sends it."""
    return {"t": f"2026-11-{day}T{hour + 5:02d}:{minute:02d}:00Z", "l": close, "c": close}


def buy(qty, price, at) -> dict:
    return {"id": uuid.uuid4(), "role": "entry", "side": "buy_to_open", "contracts": qty, "price": price, "executed_at": at}


def sell(qty, price, at) -> dict:
    return {"id": uuid.uuid4(), "role": "exit", "side": "sell_to_close", "contracts": qty, "price": price, "executed_at": at}


def test_a_short_dated_option_down_30_percent_after_an_hour_is_cut_there():
    fills = [buy(2, 200, ny(10)), sell(2, 60, ny(14))]
    bars = [bar(10, 30, 1.20), bar(11, 5, 1.41), bar(11, 6, 1.30), bar(11, 7, 0.90)]  # deep red before the hour, -29.5%, then -35%
    found = leak_bill.bill_trade(WED, False, fills, bars)
    assert found["cut"] == {"rule": "deep_red", "at": ny(11, 6), "price": 130.0}
    assert dict(found["saved"]) == {"deep_red": 140.0}  # 2 sold at 130 instead of 60
    assert not leak_bill.bill_trade(date(2026, 11, 21), False, fills, bars)["saved"]  # 4 days to expiry: not short-dated
    assert leak_bill.bill_trade(date(2026, 11, 20), False, fills, bars)["cut"]["rule"] == "deep_red"  # 3 days is


def test_a_holiday_weekend_s_next_session_is_billed_like_any_short_dated_option():
    # Bought Thursday December 24 for Monday the 28th: four calendar days, one session.
    def at(hour, minute=0):
        return datetime(2026, 12, 24, hour, minute)
    monday = date(2026, 12, 28)
    bars = [{"t": "2026-12-24T16:06:00Z", "l": 1.30, "c": 1.30}]  # 11:06 New York, 35% down
    found = leak_bill.bill_trade(monday, False, [buy(2, 200, at(10)), sell(2, 60, at(12))], bars)
    assert found["cut"]["rule"] == "deep_red" and dict(found["saved"]) == {"deep_red": 140.0}
    added = [buy(1, 200, at(10)), buy(1, 100, at(10, 20)), sell(2, 50, at(10, 40))]
    assert dict(leak_bill.bill_trade(monday, False, added, None)["saved"]) == {"add": 50.0}
    assert not leak_bill.bill_trade(date(2026, 12, 29), False, added, None)["saved"]  # the session after next is not


def test_an_add_below_cost_is_billed_what_it_lost_and_never_twice():
    quick = [buy(1, 200, ny(10)), buy(1, 100, ny(10, 20)), sell(2, 50, ny(10, 40))]
    assert dict(leak_bill.bill_trade(WED, False, quick, None)["saved"]) == {"add": 50.0}  # no bars needed
    above = [buy(1, 200, ny(10)), buy(1, 210, ny(10, 20)), sell(2, 50, ny(10, 40))]
    assert not leak_bill.bill_trade(WED, False, above, None)["saved"]
    # Expired: the add lost its $100; the first contract is cut at $80, an hour in and 47% down on both.
    found = leak_bill.bill_trade(WED, True, quick[:2], [bar(11, 10, 0.80)])
    assert dict(found["saved"]) == {"add": 100.0, "deep_red": 80.0}  # ended -300; by the rules, -120
    # A buy below cost after the cut is no add: by the rules nothing is held then.
    late = [buy(1, 200, ny(10)), buy(1, 100, ny(11, 30)), sell(2, 50, ny(14))]
    assert dict(leak_bill.bill_trade(WED, False, late, [bar(11, 6, 1.30)])["saved"]) == {"deep_red": 80.0}
    # Buys in one minute are taken in the journal's order (fill id), whatever order they are read in.
    one, two = {**buy(1, 200, ny(10)), "id": uuid.UUID(int=1)}, {**buy(1, 100, ny(10)), "id": uuid.UUID(int=2)}
    assert dict(leak_bill.bill_trade(WED, False, [two, one, sell(2, 50, ny(10, 40))], None)["saved"]) == {"add": 50.0}
    # First in, first out: the first sale is the first contract's, the add's is the second.
    split = [buy(1, 200, ny(10)), buy(1, 100, ny(10, 20)), sell(1, 150, ny(10, 30)), sell(1, 120, ny(10, 40))]
    assert dict(leak_bill.bill_trade(WED, False, split, None)["saved"]) == {"add": -20.0}  # the add paid


def test_a_same_day_option_bought_before_noon_is_cut_at_1_pm():
    held = [buy(1, 100, ny(10)), sell(1, 150, ny(15))]
    bars = [bar(12, 59, 0.90), bar(13, 0, 0.95), bar(13, 1, 0.60)]
    found = leak_bill.bill_trade(TUE, False, held, bars)
    assert found["cut"]["rule"] == "past_1pm" and dict(found["saved"]) == {"past_1pm": -55.0}  # holding paid
    assert leak_bill.bill_trade(TUE, False, [buy(1, 100, ny(10)), sell(1, 150, ny(13))], bars)["cut"] is None  # out by one
    assert leak_bill.bill_trade(TUE, False, [buy(1, 100, ny(12, 5)), sell(1, 150, ny(15))], bars)["cut"] is None  # bought after noon
    assert leak_bill.bill_trade(WED, False, held, bars[:2])["cut"] is None  # expires tomorrow
    # A minute holding one of the trade's own fills is not judged; pre-market bars are not either.
    busy = [buy(1, 100, ny(10)), buy(1, 100, ny(13)), sell(2, 150, ny(15))]
    assert leak_bill.bill_trade(TUE, False, busy, [bar(9, 0, 0.1), bar(13, 0, 0.95), bar(13, 1, 0.60)])["cut"]["at"] == ny(13, 1)


def test_a_trade_with_no_price_where_a_rule_could_fire_is_unpriced():
    held = [buy(1, 100, ny(10)), sell(1, 150, ny(15))]
    assert leak_bill.unpriced(TUE, held, ny(15), None)
    assert leak_bill.unpriced(TUE, held, ny(15), [bar(10, 30, 0.9)])  # only a bar before the hour
    assert leak_bill.unpriced(TUE, held, ny(15), [bar(11, 30, 0.9)])  # past the hour, but nothing from 1 PM: that rule broke unpriced
    assert not leak_bill.unpriced(TUE, held, ny(15), [bar(13, 30, 0.9)])
    assert not leak_bill.unpriced(WED, held, ny(15), [bar(11, 30, 0.9)])  # expires tomorrow: the hour rule was judged, and held
    assert leak_bill.unpriced(WED, held, ny(15), [bar(15, 0, 0.9)])  # only its own closing minute


@pytest.fixture
def engine():
    found = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(found)
    with Session(found) as db:
        db.add(Account(id=ROTH, name="Roth", type="roth_ira", last4="8267"))  # Robinhood accounts carry no broker
        db.commit()
    yield found
    found.dispose()


def trade(db, ticker, fills, expiration=WED, status="closed", pnl=0.0, closed_at=None, account=ROTH):
    row = Trade(account_id=account, ticker=ticker, instrument_type="option", contracts=1, option_type="call", strike=100,
                expiration=expiration, opened_at=fills[0]["executed_at"], closed_at=closed_at or fills[-1]["executed_at"],
                status=status, realized_pnl=pnl, avg_entry_premium=fills[0]["price"], total_premium_paid=fills[0]["price"], expired_worthless=status == "expired")
    db.add(row)
    db.flush()
    for i, f in enumerate(fills):
        fill = Fill(account_id=account, ticker=ticker, instrument_type="option", side=f["side"], contracts=f["contracts"],
                    price=f["price"], executed_at=f["executed_at"], raw_email_id=f"{ticker}-{i}", option_type="call", strike=100,
                    expiration=expiration)
        db.add(fill)
        db.flush()
        db.add(TradeFill(trade_id=row.id, fill_id=fill.id, role=f["role"]))
    db.commit()
    return row


def week(db):
    trade(db, "MU", [buy(2, 200, ny(10)), sell(2, 60, ny(14))], pnl=-280)  # deep red: cut at 130
    trade(db, "NBIS", [buy(1, 200, ny(10)), buy(1, 100, ny(10, 20))], status="expired", pnl=-300, closed_at=ny(16, day=18))
    trade(db, "AMD", [buy(1, 100, ny(10)), sell(1, 140, ny(10, 30))], pnl=40)  # clean, under the hour: no bars asked
    trade(db, "SNDK", [buy(1, 100, ny(10)), sell(1, 20, ny(15))], pnl=-80)  # short-dated, past the hour, one bar before the hour
    trade(db, "OLD", [buy(1, 100, ny(10, day=10)), sell(1, 20, ny(15, day=10))], expiration=date(2026, 11, 11), pnl=-80)  # last week
    webull = uuid.uuid4()
    db.add(Account(id=webull, name="Webull", type="individual", last4="0001", broker="webull"))
    trade(db, "WB", [buy(1, 200, ny(10)), buy(1, 100, ny(10, 20)), sell(2, 50, ny(10, 40))], pnl=-200, account=webull)
    return {"MU": [bar(11, 6, 1.30)], "NBIS": [bar(11, 10, 0.80)], "SNDK": [bar(10, 30, 0.90)]}


def test_the_week_adds_up_once_and_names_what_it_could_not_price(engine):
    with Session(engine) as db:
        bars = week(db)
        asked = []
        bill = leak_bill.week_bill(db, date(2026, 11, 16), date(2026, 11, 22), lambda t: asked.append(t.ticker) or bars.get(t.ticker))
        assert sorted(asked) == ["MU", "NBIS", "SNDK"]
        assert (bill["trades"], bill["pnl"], bill["broke"], bill["broke_pnl"], bill["saved"], bill["unpriced"]) == (4, -620.0, 2, -580.0, 320.0, 1)
        assert bill["by_rule"] == {"deep_red": {"trades": 2, "saved": 220.0}, "add": {"trades": 1, "saved": 100.0},
                                   "past_1pm": {"trades": 0, "saved": 0.0}}
        title, body = leak_bill.render(bill, "Nov 16")
    assert title == "LEAK BILL · $320"
    assert body.splitlines() == [
        "Week of Nov 16: breaking your leak rules cost $320.",
        "Your week: -$620 on 4 option trades.",
        "2 of 4 option trades broke a rule and ended -$580. Pricing each measured break on the actual position gives -$260.",
        "Held short-dated down 30%+ past an hour: 2 trades, cost $220.",
        "Added below cost: 1 trade, cost $100.",
        "Priced at that minute's last trade, not a quote.",
        "1 trade held short-dated past an hour had no minute prices: not in the number.",
    ]


def test_a_clean_week_and_a_week_the_breaks_paid_say_so():
    rules = {"deep_red": {"trades": 0, "saved": 0.0}, "add": {"trades": 0, "saved": 0.0}, "past_1pm": {"trades": 0, "saved": 0.0}}
    clean = {"trades": 3, "broke": 0, "broke_pnl": 0.0, "saved": 0.0, "unpriced": 0, "by_rule": rules}
    assert leak_bill.render(clean, "Nov 16") == ("LEAK BILL · $0", "Week of Nov 16: none of your 3 option trades broke a leak rule.")
    paid = {**clean, "broke": 1, "broke_pnl": 50.0, "saved": -55.0, "by_rule": {**rules, "past_1pm": {"trades": 1, "saved": -55.0}}}
    title, body = leak_bill.render(paid, "Nov 16")
    assert title == "LEAK BILL · $0" and body.splitlines()[:3] == [
        "Week of Nov 16: the trades that broke a leak rule came out $55 ahead of following it.",
        "1 of 3 option trades broke a rule and ended +$50. Pricing each measured break on the actual position gives -$5.",
        "Same-day option held past 1 PM: 1 trade, paid $55."]


def test_it_is_sent_once_on_sunday_evening_and_is_off_by_default(engine, monkeypatch):
    monkeypatch.delenv("LEAK_BILL_ENABLED", raising=False)
    assert not leak_bill.enabled()
    sent = []
    send = lambda title, body, path: sent.append((title, path))  # noqa: E731
    empty = leak_bill.LeakBill(engine, clock=lambda: SUNDAY, send=send, bars_for=lambda t: None)
    assert empty.due(SUNDAY) and not empty.due(datetime(2026, 11, 22, 17, 59, tzinfo=ET).timestamp())
    assert not empty.due(datetime(2026, 11, 23, 18, 30, tzinfo=ET).timestamp())
    assert empty.run().startswith("nothing") and not sent and not empty.due(SUNDAY)
    with Session(engine) as db:
        bars = week(db)
    monkeypatch.setattr(notification_policy, "enabled", lambda: False)
    assert leak_bill.LeakBill(engine, clock=lambda: SUNDAY, send=send, bars_for=lambda t: bars.get(t.ticker)).run() == "sent"
    assert sent == [("LEAK BILL · $320", "/proof?week=2026-11-16")]  # the tap opens this week's breakdown
    assert leak_bill.LeakBill(engine, clock=lambda: SUNDAY, send=send, bars_for=lambda t: bars.get(t.ticker)).run().startswith("held")
    assert len(sent) == 1  # once a week, across restarts


def test_a_cut_line_cross_is_acted_on_ignored_or_never_reached():
    # First buy at $2.00: the line is $1.40.
    sold = [buy(2, 200, ny(10)), sell(2, 135, ny(10, 20))]
    bars = [bar(10, 5, 1.60), bar(10, 10, 1.38), bar(10, 30, 1.00)]
    assert leak_bill.follow(False, sold, bars) == {"state": "acted", "at": ny(10, 10), "held": 2, "cost": 6.0}
    held = [buy(2, 200, ny(10)), sell(2, 60, ny(14))]  # sold well past the cross
    assert leak_bill.follow(False, held, bars) == {"state": "ignored", "at": ny(10, 10), "held": 2, "cost": 156.0}
    # Expired: the contracts open at the cross fetched nothing; an add after the cross is not counted with them.
    gone = [buy(1, 200, ny(10)), buy(1, 100, ny(10, 40))]
    assert leak_bill.follow(True, gone, bars) == {"state": "ignored", "at": ny(10, 10), "held": 1, "cost": 138.0}
    assert leak_bill.follow(False, sold, [bar(10, m, 1.60) for m in range(1, 21)]) == {"state": "not_hit"}
    assert leak_bill.follow(False, held, None) == {"state": "unpriced"}
    # A minute bar cannot establish whether its low preceded a sale in that minute.
    same = [buy(1, 200, ny(10)), sell(1, 139, ny(10, 10))]
    assert leak_bill.follow(False, same, bars)["state"] == "same_minute"


def test_the_bill_says_whether_the_cut_pings_were_followed(engine):
    from app.models import FillInterrupt, PositionAlert
    with Session(engine) as db:
        bars = week(db)
        cut = trade(db, "CRWV", [buy(1, 200, ny(10)), sell(1, 60, ny(10, 45))], expiration=TUE, pnl=-140)  # through $1.40, held
        bars["CRWV"] = [bar(10, 10, 1.30), bar(10, 40, 0.70)]
        for ticker, row in (("CRWV", cut), ("AMD", None)):
            db.add(FillInterrupt(account_id=ROTH, fill_key=f"{ticker}-0", position_key=f"{ticker}-0", trade_id=uuid.uuid4(),
                                 ticker=ticker, contract=ticker, kinds="cut_line", title="Cut line", body="", executed_at=ny(10),
                                 detected_at=datetime(2026, 11, 17, 15, 0), delivery="sent"))  # 10:00 New York
        mu = next(t for t in db.exec(select(Trade).where(Trade.ticker == "MU")))
        db.add(PositionAlert(account_id=ROTH, source_key="MU-0", kind="hold_hour", generation=0, trade_id=mu.id,
                             contract="MU 11/18/26 100C", contracts=2, avg_cost=200, bid=130, mark=130,
                             detected_at=datetime(2026, 11, 17, 16, 0), delivery="sent"))
        db.commit()
        bill = leak_bill.week_bill(db, date(2026, 11, 16), date(2026, 11, 22), lambda t: bars.get(t.ticker))
        rows = bill["cut_line"].pop("rows")
        assert bill["cut_line"] == {"pings": 2, "acted": 0, "ignored": 1, "not_hit": 0, "unpriced": 1, "ignored_cost": 70.0,
                                    "ignored_priced": 1}
        assert sorted((r["contract"].split(" ")[0], r["state"], r["usd"]) for r in rows) == [
            ("AMD", "unpriced", None), ("CRWV", "ignored", 70.0)]  # each pinged trade named, for the daily review
        assert [(r["kind"], r["acted"], r["ignored_vs_alert_usd"]) for r in bill["pings"]] == [("hold_hour", 0, -140.0)]
        _, body = leak_bill.render(bill, "Nov 16")
    assert body.splitlines()[-3:] == [
        "Did you follow the guards?",
        "Cut line: 2 pinged, 1 traded through it, you sold within 15 min on 0. Holding past it cost $70, separate from the $320"
        " and not added to it. 1 had incomplete minute prices.",
        "Held an hour ping: acted on 0 of 1. Ignoring 1 cost $140.",
    ]


def test_the_cut_line_is_the_pinged_buys_and_a_roll_close_is_not_priced():
    bars = [bar(10, 5, 1.60), bar(10, 10, 1.30)]
    # Two buys in one minute: the ping chose the first by source identity, not fill UUID.
    a = {**buy(1, 200, ny(10)), "id": uuid.UUID(int=2), "key": "a"}
    b = {**buy(1, 100, ny(10)), "id": uuid.UUID(int=1), "key": "b"}
    out = sell(2, 60, ny(14))
    assert leak_bill.follow(False, [a, b, out], bars)["state"] == "ignored"  # $1.40 line, not $0.70
    rolled = {**sell(1, 200, ny(14)), "key": "roll:x"}
    found = leak_bill.follow(False, [buy(1, 200, ny(10)), rolled], bars)
    assert found["state"] == "ignored" and found["cost"] is None


def test_a_cross_before_the_ping_went_out_is_not_judged():
    late = [buy(1, 200, ny(10)), sell(1, 100, ny(10, 20))]
    bars = [bar(10, 1, 1.30), bar(10, 15, 1.20)]
    # Crossed at 10:01, the ping went out at 10:14: the cross he could act on is 10:15, and he sold five minutes later.
    assert leak_bill.follow(False, late, bars, ny(10, 14)) == {"state": "acted", "at": ny(10, 15), "held": 1, "cost": 20.0}
    assert leak_bill.follow(False, late, bars)["at"] == ny(10, 1)
    assert leak_bill.follow(False, late, bars[:1], ny(10, 14)) == {"state": "unpriced"}  # no price after the ping


def test_the_size_guard_is_followed_when_he_sells_down_to_the_cap_within_15_minutes():
    # Monday buy of Tuesday's expiry: 12 at $200 is $2,400 against a $1,000 cap, so the guard asks for 7.
    big = {**buy(12, 200, ny(10, day=16)), "key": "big"}
    bars = [bar(10, 1, 1.80, day=16)]
    acted = leak_bill.size_follow(TUE, False, [big, sell(7, 190, ny(10, 10, day=16)), sell(5, 50, ny(14, day=16))],
                                  bars, "big", ny(10, 1, day=16), 1000)
    assert acted == {"state": "acted", "at": ny(10, 1, day=16), "sell": 7, "cost": None}
    # Held them all: the 7 were worth $180 each at delivery and later sold for $50.
    held = leak_bill.size_follow(TUE, False, [big, sell(12, 50, ny(14, day=16))], bars, "big", ny(10, 1, day=16), 1000)
    assert held == {"state": "ignored", "at": ny(10, 1, day=16), "sell": 7, "cost": 910.0}
    # Selling only some is not following it; expiring worthless prices the rest at nothing.
    some = leak_bill.size_follow(TUE, True, [big, sell(3, 190, ny(10, 5, day=16))], bars, "big", ny(10, 1, day=16), 1000)
    assert some["state"] == "ignored" and some["cost"] == 690.0  # 7 × $180, less the 3 sold at $190
    # Closed before the ping went out: unscored. Under the cap at the bill's cap: not measured.
    gone = leak_bill.size_follow(TUE, False, [big, sell(12, 190, ny(10, 0, day=16))], bars, "big", ny(10, 1, day=16), 1000)
    assert gone["state"] == "already_closed"
    assert leak_bill.size_follow(TUE, False, [big], bars, "big", ny(10, 1, day=16), 5000)["state"] == "not_measured"


def test_the_size_guard_receipt_reads_the_holiday_and_the_count_the_ping_named():
    # Monday buy of Wednesday's expiry over a Tuesday holiday: the sender saw the next session, so the bill does too.
    wed = date(2026, 11, 18)
    big = {**buy(12, 200, ny(10, day=16)), "key": "big"}
    bars = [bar(10, 1, 1.80, day=16)]
    class Calendar:
        @staticmethod
        def hours(day):
            return {"status": "closed"} if day == date(2026, 11, 17) else {"status": "open", "open": 570, "close": 960}
    fills = [big, sell(12, 50, ny(14, day=16))]
    assert leak_bill.size_follow(wed, False, fills, bars, "big", ny(10, 1, day=16), 1000)["state"] == "not_measured"
    held = leak_bill.size_follow(wed, False, fills, bars, "big", ny(10, 1, day=16), 1000, calendar=Calendar())
    assert held["state"] == "ignored" and held["sell"] == 7
    # The ping's own count stands over the replay's (it counted a sale imported before it went out).
    asked = leak_bill.size_follow(TUE, False, fills, bars, "big", ny(10, 1, day=16), 1000, asked=8)
    assert asked["sell"] == 8 and asked["cost"] == 1040.0  # 8 × $180, less 8 sold at $50
    # Bought 12, trimmed 2 before the ping was judged: it said "Selling 5 of 10". Selling three after is not following it.
    trimmed = [big, sell(2, 190, ny(10, 0, day=16)), sell(3, 190, ny(10, 5, day=16)), sell(7, 50, ny(14, day=16))]
    assert leak_bill.size_follow(TUE, False, trimmed, bars, "big", ny(10, 1, day=16), 1000, asked=5)["state"] == "ignored"
    # Two sold early in the delivery minute (the ping already took them), three after: still not followed.
    early = [big, sell(2, 190, ny(10, 1, day=16).replace(second=10)), sell(3, 190, ny(10, 5, day=16)), sell(7, 50, ny(14, day=16))]
    assert leak_bill.size_follow(TUE, False, early, bars, "big", ny(10, 1, day=16).replace(second=30), 1000, asked=5)["state"] == "ignored"
    assert leak_bill.asked_to_sell("$2,600 on tomorrow's expiry. Your cap is $1,000. Selling 8 of 13 gets you under.") == 8
    assert leak_bill.asked_to_sell("$1,500 on tomorrow's expiry. Your cap is $1,000. Selling it all gets you under.") is None


def test_overlapping_size_guards_on_one_position_bill_its_contracts_once(engine):
    # 12 at $200, then 2 more: both pings asked for a sale and both were ignored; all 14 went for $50. The second ping's
    # contracts include the first's, so the week counts the larger, never the sum (which would pass the $2,100 lost).
    from app.models import FillInterrupt
    with Session(engine) as db:
        fills = [buy(12, 200, ny(10, day=16)), buy(2, 200, ny(10, 5, day=16)), sell(14, 50, ny(14, day=16))]
        trade(db, "SIZE", fills, expiration=TUE, pnl=-2100)
        for i, minute in ((0, 1), (1, 6)):
            db.add(FillInterrupt(account_id=ROTH, fill_key=f"SIZE-{i}", position_key="SIZE-0", trade_id=uuid.uuid4(), ticker="SIZE",
                                 contract="SIZE", kinds="next_day_size", title="Size", body="", executed_at=ny(10, day=16),
                                 detected_at=datetime(2026, 11, 16, 15, minute), delivery="sent"))  # 10:01 and 10:06 New York
        db.commit()
        bars = {"SIZE": [bar(10, 1, 2.00, day=16), bar(10, 6, 2.00, day=16)]}
        bill = leak_bill.week_bill(db, date(2026, 11, 16), date(2026, 11, 22), lambda t: bars.get(t.ticker))
        guard = bill["size_guard"]
        costs = sorted(r["usd"] for r in guard["rows"])
        assert guard["ignored"] == 2 and len(costs) == 2 and all(c is not None for c in costs)
        assert costs == [1050.0, 1350.0] and guard["ignored_cost"] == 1350.0  # 1,050 for the first 7, then 300 for 2 more


def test_size_guards_over_different_contracts_on_one_position_both_count(engine):
    # Trimmed after the first ping's window, added again, ignored again: the two pings were about different contracts.
    from app.models import FillInterrupt
    with Session(engine) as db:
        fills = [buy(12, 200, ny(10, day=16)), sell(7, 50, ny(10, 30, day=16)), buy(7, 200, ny(10, 40, day=16)),
                 sell(7, 50, ny(11, day=16)), sell(5, 50, ny(14, day=16))]
        trade(db, "TWO", fills, expiration=TUE, pnl=-2850)
        for i, minute in ((0, 1), (2, 41)):
            db.add(FillInterrupt(account_id=ROTH, fill_key=f"TWO-{i}", position_key="TWO-0", trade_id=uuid.uuid4(), ticker="TWO",
                                 contract="TWO", kinds="next_day_size", title="Size", body="", executed_at=ny(10, day=16),
                                 detected_at=datetime(2026, 11, 16, 15, minute), delivery="sent"))
        db.commit()
        bars = {"TWO": [bar(10, 1, 2.00, day=16), bar(10, 41, 2.00, day=16)]}
        guard = leak_bill.week_bill(db, date(2026, 11, 16), date(2026, 11, 22), lambda t: bars.get(t.ticker))["size_guard"]
        assert sorted(r["usd"] for r in guard["rows"]) == [1050.0, 1050.0]
        assert guard["ignored_cost"] == 2100.0


def test_the_tap_destination_names_the_same_week_number_contributors_and_exclusions(engine, monkeypatch):
    """The breakdown /proof opens from the ping: its own bill for the week holding the date asked, the ping's own text,
    each rule-breaking trade with its dollars, each unpriced trade by name, and the ping it sent (if any)."""
    with Session(engine) as db:
        bars = week(db)
    stub = lambda t: bars.get(t.ticker)  # noqa: E731
    with Session(engine) as db:
        before = leak_bill.breakdown(db, date(2026, 11, 19), stub)  # any day of the week reads that week
    assert (before["week"], before["sunday"], before["title"], before["sent"]) == ("2026-11-16", "2026-11-22", "LEAK BILL · $320", None)
    assert before["lines"][0] == "Week of Nov 16: breaking your leak rules cost $320."
    bill = before["bill"]
    assert sorted((b["contract"].split(" ")[0], b["pnl"], b["rules"]) for b in bill["breaks"]) == [
        ("MU", -280.0, {"deep_red": 140.0}), ("NBIS", -300.0, {"deep_red": 80.0, "add": 100.0})]
    assert sum(d for b in bill["breaks"] for d in b["rules"].values()) == bill["saved"] == 320.0  # the contributors add up to the number
    assert sum(b["pnl"] for b in bill["breaks"]) == bill["broke_pnl"]
    assert [r["contract"].split(" ")[0] for r in bill["unpriced_rows"]] == ["SNDK"]
    monkeypatch.setattr(notification_policy, "enabled", lambda: False)
    sent = []
    leak_bill.LeakBill(engine, clock=lambda: SUNDAY, send=lambda title, body, path: sent.append((title, body, path)), bars_for=stub).run()
    with Session(engine) as db:
        after = leak_bill.breakdown(db, date(2026, 11, 16), stub)
    assert after["sent"]["title"] == sent[0][0] == after["title"]
    assert "\n".join(after["lines"]) == sent[0][1]  # the destination repeats the ping it was opened from
