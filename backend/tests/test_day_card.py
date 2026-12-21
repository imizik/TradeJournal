"""The day card and the morning glance (engine/day_card.py): today's realized P&L, each cut ping followed or not and what
expires the next trading day; the 9:25 list of what is held with each cut line, off by default, once a day, only on a
trading day with something held. No network."""

from datetime import date, datetime, timedelta
from uuid import UUID

from sqlmodel import Session, select

from app.engine import day_card, day_journal, notification_policy
from app.engine.chart_math import ET
from app.models import Fill, FillInterrupt, PositionAlert, Trade
from app.routers.fills import _rebuild_trades
from tests.test_copilot_plans import ROTH, engine  # noqa: F401  (fixture)
from tests.test_day_replay import Clock, Phone
from tests.test_today import buy

WED, THU, FRI = date(2026, 10, 21), date(2026, 10, 22), date(2026, 10, 23)


class Calendar:
    """Every weekday open 9:30-16:00 but Thursday, a holiday."""

    def hours(self, day):
        return {"status": "closed"} if day.weekday() >= 5 or day == THU else {"status": "open", "open": 570, "close": 960}


def at(hhmm: str, day: date = WED) -> float:
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=ET).timestamp()


def sell(db_engine, n, buy_n, price, minute=30, symbol="NBIS"):
    with Session(db_engine) as db:
        db.add(Fill(id=UUID(int=n), account_id=ROTH, ticker=symbol, instrument_type="option", side="sell_to_close", contracts=2,
                    price=price, executed_at=datetime(2026, 10, 21, 11, minute), raw_email_id=f"gmail:{n}", option_type="call",
                    strike=100, expiration=FRI))
        db.commit()
        _rebuild_trades(db, "test")
        db.commit()


def test_holdings_name_the_cut_line_only_where_the_rule_applies(engine):  # noqa: F811
    buy(engine, 500)  # $3.10 on Wednesday, expiring Friday: short-dated
    buy(engine, 501, "CRWV", expiration=date(2026, 11, 20))  # a month out: no cut line
    with Session(engine) as db:
        held = day_card.holdings(db)
    assert [(h["contract"], h["contracts"], h["expiration"], h["cut"]) for h in held] == [
        ("NBIS 10/23/26 100C", 2, FRI, 217.0), ("CRWV 11/20/26 100C", 2, date(2026, 11, 20), None)]
    assert day_card.glance_lines(held, WED) == ("You hold 2", "NBIS 10/23/26 100C ×2 · expires Fri · cut line $2.17\n"
                                                              "CRWV 11/20/26 100C ×2 · expires Nov 20")
    assert day_card.glance_lines([], WED) is None


def test_the_card_says_the_close_the_cut_pings_and_what_expires_next_session(engine):  # noqa: F811
    buy(engine, 500)
    buy(engine, 502, "APLD")
    sell(engine, 503, 502, 250, symbol="APLD")  # APLD closed today: 2 x ($2.50 - $3.10) = -$120
    with Session(engine) as db:
        nbis = next(h for h in day_card.holdings(db) if h["contract"].startswith("NBIS"))
        for kind, minute in (("hold_hour", 40), ("same_day_1pm", 50), ("giveback", 45)):  # the give-back is not a cut ping
            db.add(PositionAlert(account_id=ROTH, source_key=f"gmail:{kind}", kind=kind, generation=0, trade_id=nbis["trade_id"],
                                 contract="NBIS 10/23/26 100C", contracts=2, avg_cost=310, delivery="sent",
                                 detected_at=datetime(2026, 10, 21, 14, minute)))
        db.commit()
        entry = day_journal.append(db, day=WED, operation_id="cut", kind="decision", text="Exiting. tapped Cut it on the phone.",
                                   symbol="NBIS")
        entry.created_at = datetime(2026, 10, 21, 15, 0)  # 11:00 New York, after both pings
        db.commit()
        card = day_card.card(db, at("16:30"), Calendar(), lambda t: None)
    assert (card["pnl"], card["closed"]) == (-120.0, 1)
    assert card["cut"] == {"pings": 2, "acted": 2}  # an Exiting decision after each counts, as the leak bill reads it
    assert card["next_day"] == "2026-10-23"  # Thursday is a holiday
    assert card["expiring"] == [{"contract": "NBIS 10/23/26 100C", "contracts": 2, "cut": 217.0}]
    assert day_card.card_lines(card) == ("Today -$120", "1 trade closed, -$120 realized.\nCut pings: acted on 2 of 2.\n"
                                                         "· 10:40 NBIS 10/23/26 100C, held an hour: acted.\n"
                                                         "· 10:50 NBIS 10/23/26 100C, same-day option at 1 PM: acted.\n"
                                                         "1 short-dated trade held past an hour had no minute prices: "
                                                         "not in the leak number.\n"  # APLD, no bars here
                                                         "Expires Fri: NBIS 10/23/26 100C ×2, cut line $2.17.")  # Thursday shut: not "tomorrow"


def bar(hhmm: str, close: float) -> dict:
    """A minute bar at a New York (EDT) time on Wednesday; ``close`` per share, as the provider sends it."""
    h, m = map(int, hhmm.split(":"))
    return {"t": f"2026-10-21T{h + 4:02d}:{m:02d}:00Z", "l": close, "c": close}


def test_the_review_names_each_cut_ping_followed_or_not_and_what_ignoring_it_cost(engine):  # noqa: F811
    buy(engine, 500)  # 2 NBIS 100C at $3.10, 10:05, expiring Friday: the cut line is $2.17
    sell(engine, 501, 500, 150)  # sold both at $1.50 at 11:30
    buy(engine, 502, "CRWV")
    sell(engine, 503, 502, 300, symbol="CRWV")  # its line never traded through: not a row
    bars = {"NBIS": [bar("10:06", 3.00), bar("10:10", 2.00), bar("11:10", 1.90), bar("11:20", 1.70)], "CRWV": [bar("10:30", 3.00), bar("11:10", 3.00)]}
    with Session(engine) as db:
        for n, symbol in ((500, "NBIS"), (502, "CRWV")):
            db.add(FillInterrupt(account_id=ROTH, fill_key=f"gmail:{n}", position_key=f"gmail:{n}", trade_id=UUID(int=n), ticker=symbol,
                                 contract=f"{symbol} 10/23/26 100C", kinds="cut_line", title="Cut line", body="",
                                 executed_at=datetime(2026, 10, 21, 10, 5), detected_at=datetime(2026, 10, 21, 14, 6), delivery="sent"))  # 10:06
        nbis = db.exec(select(Trade).where(Trade.ticker == "NBIS")).one()
        db.add(PositionAlert(account_id=ROTH, source_key="gmail:500", kind="hold_hour", generation=0, trade_id=nbis.id,
                             contract="NBIS 10/23/26 100C", contracts=2, avg_cost=310, bid=190, mark=195, delivery="sent",
                             detected_at=datetime(2026, 10, 21, 15, 6)))  # 11:06 New York, sold 24 minutes later: ignored
        db.commit()
        card = day_card.card(db, at("16:30"), Calendar(), lambda t: bars[t.ticker])
    looked = card["review"]
    assert [(r["kind"], r["time"], r["state"], r["usd"]) for r in looked["rows"]] == [
        ("cut_line", "10:10", "ignored", 100.0),  # 2 x $2.00 at the cross, against 2 x $1.50
        ("hold_hour", "11:06", "ignored", 80.0)]  # 2 x $1.90 bid at the ping, against 2 x $1.50
    assert (looked["ignored_cost"], looked["leak"]["broke"], looked["leak"]["saved"]) == (100.0, 1, 80.0)
    assert looked["leak"]["trades"] == 2  # cut at 11:10, $1.90
    assert card["cut"] == {"pings": 2, "acted": 0}
    title, body = day_card.card_lines(card)
    assert title == "Today -$340"
    assert body.splitlines()[1:] == [
        "Cut pings: acted on 0 of 2.",
        "· 10:10 NBIS 10/23/26 100C, cut line: ignored, cost $100.",
        "· 11:06 NBIS 10/23/26 100C, held an hour: ignored, cost $80.",
        "Ignoring them cost $100 today.",  # one position: the cross and the hour ping price the same contracts, counted once
        "Leak rules: 1 of 2 option trades broke one, cost $80 (in Sunday's bill).",
    ]


def test_an_overnight_cross_is_the_earliest_ping_and_unpriced_trades_are_named(engine, monkeypatch):  # noqa: F811
    from app.engine import leak_bill
    tue = datetime(2026, 10, 20, 15, 0)  # yesterday 15:00 New York, before today's 10:00 hour ping
    bill = {"trades": 2, "broke": 0, "saved": 0.0, "unpriced": 1,
            "cut_line": {"rows": [{"position": "p", "contract": "NBIS", "at": tue, "state": "ignored", "usd": 100.0}]},
            "pings": [{"kind": "hold_hour", "kind_label": "Held an hour", "rows": [
                {"position": "p", "contract": "NBIS", "at": at("10:00"), "state": "ignored", "usd": 80.0}]}]}
    monkeypatch.setattr(leak_bill, "week_bill", lambda db, a, b, bars: bill)
    with Session(engine) as db:
        looked = day_card.review(db, WED, lambda t: None)
    assert [r["time"] for r in looked["rows"]] == ["Tue 15:00", "10:00"]
    assert looked["ignored_cost"] == 100.0  # the earliest ping's, not the later one's
    lines = day_card.review_lines({"cut": {"pings": 2, "acted": 0}, "review": looked})
    assert lines[-1] == "1 short-dated trade held past an hour had no minute prices: not in the leak number."


def test_the_review_names_each_size_guard_ping_with_what_holding_over_the_cap_did(engine, monkeypatch):  # noqa: F811
    from app.engine import leak_bill
    ten = datetime(2026, 10, 21, 10, 1)
    bill = {"trades": 1, "broke": 0, "saved": 0.0, "unpriced": 0, "cut_line": {"rows": []}, "pings": [],
            "size_guard": {"rows": [{"position": "p", "fill": "f", "contract": "NBIS 10/22/26 100C", "at": ten, "state": "ignored", "sell": 7, "usd": 910.0},
                                    {"position": "q", "fill": "g", "contract": "MU", "at": ten, "state": "already_closed", "sell": 2, "usd": None}]}}
    monkeypatch.setattr(leak_bill, "week_bill", lambda db, a, b, bars: bill)
    with Session(engine) as db:
        looked = day_card.review(db, WED, lambda t: None)
    assert [(r["kind"], r["label"], r["time"], r["state"], r["usd"]) for r in looked["rows"]] == [
        ("size_guard", "Size guard", "10:01", "ignored", 910.0)]  # closed before the ping: not a row
    assert looked["ignored_cost"] == 910.0


def test_a_positions_size_guards_add_up_each_contract_once(engine, monkeypatch):  # noqa: F811
    # Two guards on different contracts both count (1,050 + 1,050); two over the same contracts count the new ones only.
    from app.engine import leak_bill
    ten, eleven = datetime(2026, 10, 21, 10, 1), datetime(2026, 10, 21, 10, 41)
    row = lambda pos, at, usd, billed: {"position": pos, "fill": f"{pos}{at.minute}", "contract": "NBIS", "at": at, "state": "ignored",  # noqa: E731
                                        "sell": 7, "usd": usd, "billed": billed}
    bill = {"trades": 2, "broke": 0, "saved": 0.0, "unpriced": 0, "cut_line": {"rows": []}, "pings": [],
            "size_guard": {"rows": [row("p", ten, 1050.0, 1050.0), row("p", eleven, 1050.0, 1050.0),
                                    row("q", ten, 1050.0, 1050.0), row("q", eleven, 1350.0, 300.0)]}}
    monkeypatch.setattr(leak_bill, "week_bill", lambda db, a, b, bars: bill)
    with Session(engine) as db:
        looked = day_card.review(db, WED, lambda t: None)
    assert looked["ignored_cost"] == 2100.0 + 1350.0 and looked["ignored_priced"] == 2


def test_the_day_report_reads_bars_once_with_no_waits_inside_a_budget(monkeypatch):
    from types import SimpleNamespace
    from app.engine import leak_bill
    calls = []

    def fetch(trade, fast=False):
        calls.append((trade.id, fast))
        return None if trade.id == "miss" else [{"t": "x", "c": 1}]
    monkeypatch.setattr(leak_bill, "_bars", fetch)
    monkeypatch.setattr(day_card, "_bars_memo", {})
    hit, miss = SimpleNamespace(id="hit", closed_at=1), SimpleNamespace(id="miss", closed_at=1)
    read = day_card.fast_bars()
    assert read(hit) and read(hit) and calls == [("hit", True)]  # kept: the second read is the memo
    assert read(miss) is None and read(miss) is None and calls[1:] == [("miss", True), ("miss", True)]  # a miss is not kept
    monkeypatch.setattr(day_card, "FAST_BUDGET_SECONDS", 0.0)
    assert day_card.fast_bars()(miss) is None and len(calls) == 3  # the budget spent: no read at all
    assert day_card.fast_bars()(hit)  # what was read before still serves


def test_a_quiet_day_has_no_card(engine):  # noqa: F811
    with Session(engine) as db:
        card = day_card.card(db, at("16:30"), Calendar(), lambda t: None)
    assert card["cut"] == {"pings": 0, "acted": 0} and card["expiring"] == [] and card["closed"] == 0
    assert day_card.card_lines(card) is None


def test_the_morning_glance_is_off_by_default_once_a_day_and_only_while_something_is_held(engine, monkeypatch):  # noqa: F811
    monkeypatch.delenv("MORNING_GLANCE_PINGS", raising=False)
    assert not day_card.glance_enabled()
    monkeypatch.setenv("MORNING_GLANCE_PINGS", "true")
    assert day_card.glance_enabled()
    phone = Phone(monkeypatch)
    now = Clock(at("09:24"))
    glance = day_card.MorningGlance(engine, Calendar(), clock=now)
    assert not glance.due(now())
    now.now = at("09:25")
    assert glance.due(now())
    assert glance.run() == "nothing: no option held" and phone.sent == []
    assert not glance.due(now())  # the day is handled here
    buy(engine, 500)
    fresh = day_card.MorningGlance(engine, Calendar(), clock=Clock(at("09:26")))
    assert fresh.run() == "sent"
    (sent,) = phone.sent
    assert (sent["title"], sent["body"]) == ("You hold 1", "NBIS 10/23/26 100C ×2 · expires Fri · cut line $2.17")
    assert sent["path"] == "/copilot-lab" and sent["priority"] <= 2  # silent: a reminder, not a risk
    # A second process (a restart) never sends the day again; the holiday and a later minute are not due.
    assert day_card.MorningGlance(engine, Calendar(), clock=Clock(at("09:30"))).run().startswith("held")
    assert not day_card.MorningGlance(engine, Calendar(), clock=Clock(at("09:25", THU))).due(at("09:25", THU))
    assert not day_card.MorningGlance(engine, Calendar(), clock=Clock(at("09:55"))).due(at("09:55"))
    assert len(phone.sent) == 1
    assert notification_policy.NEVER_HELD.count("morning_glance") == 1
    assert timedelta(minutes=day_card.WINDOW_MINUTES) == timedelta(minutes=30)
