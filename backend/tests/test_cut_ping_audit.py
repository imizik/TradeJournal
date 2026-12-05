"""Cut-ping fixes from the December 5, 2026 audit: one cut-line price everywhere, one first buy everywhere, no cross
from a quote older than the buy, the /proof week across a daylight-saving change, a phone tap answering only its own
alert, and the act window starting when the ping reached the phone."""
from datetime import UTC, date, datetime
from uuid import UUID
import uuid

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app.engine import alert_scorecard, fill_interrupts, leak_bill, note_digest, position_alerts, reconstructor
from app.engine.chart_math import ET
from app.models import Account, DayJournalEntry, Fill, PositionAlert, Trade, TradeFill
from app.routers.fills import _rebuild_trades

ROTH, CASH = UUID(int=1), UUID(int=2)
WED, FRI = date(2026, 10, 21), date(2026, 10, 23)


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(reconstructor, "expiry_cutoff", lambda now=None: WED)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Account(id=ROTH, name="Roth", type="roth_ira", last4="8267"))
        session.add(Account(id=CASH, name="Cash", type="individual", last4="1111"))
        session.commit()
        yield session
    engine.dispose()


def test_the_cut_line_is_the_cent_the_phone_shows():
    # $0.90 entry: 30% under is $0.63, which floats make 62.99999999999999 per contract unless rounded.
    for entry, shown in ((90.0, "$0.63"), (101.0, "$0.71"), (565.0, "$3.96"), (75.0, "$0.53"), (15.0, "$0.11")):  # half a cent rounds up
        cut = fill_interrupts.cut_line({"side": "buy_to_open", "instrument_type": "option", "expiration": FRI, "price": entry,
                                        "executed_at": datetime(2026, 10, 21, 10, 0)}, [])
        assert fill_interrupts.quoted(cut) == shown and cut == round(cut)
    # A minute at exactly the shown price is a cross in the leak bill too.
    fills = [{"id": 1, "key": "a", "role": "entry", "side": "buy_to_open", "contracts": 1.0, "price": 90.0,
              "executed_at": datetime(2026, 10, 21, 10, 0)}]
    bars = [{"t": "2026-10-21T14:05:00Z", "c": 0.63}]
    assert leak_bill.follow(True, fills, bars)["state"] == "ignored"


def test_the_cross_watches_the_first_buy_the_ping_named(db):
    # Two buys in one minute: the source ID breaks the tie (as the fill ping does), never the fill UUID.
    for fid, key, price in ((UUID(int=10), "gmail:b", 400), (UUID(int=11), "gmail:a", 200)):
        db.add(Fill(id=fid, account_id=ROTH, ticker="SNDK", instrument_type="option", side="buy_to_open", contracts=1, price=price,
                    executed_at=datetime(2026, 10, 21, 10, 0), raw_email_id=key, option_type="call", strike=230, expiration=FRI))
    db.commit()
    _rebuild_trades(db, "test")
    db.commit()
    [position] = position_alerts.open_positions(db)
    assert position["source_key"] == "gmail:a" and position["first_entry"]["price"] == 200
    assert position_alerts.position_cut(position) == 140


def test_a_quote_from_before_the_buy_is_not_a_cross():
    opened = datetime(2026, 10, 21, 10, 0, 30)
    start = datetime(2026, 10, 21, 10, 0, tzinfo=ET).timestamp()
    assert not position_alerts.after_entry({"quoted_at": start - 80, "ask_at": start + 5}, opened)
    assert not position_alerts.after_entry({"quoted_at": start + 5, "ask_at": start - 1}, opened)
    assert position_alerts.after_entry({"quoted_at": start + 5, "ask_at": start + 5}, opened)


def test_the_proof_week_is_sunday_6_pm_to_sunday_6_pm_across_a_clock_change():
    # The week ending Sunday November 1, 2026 starts at 6 PM EDT and ends at 6 PM EST.
    sunday, start, end = note_digest.window(datetime(2026, 11, 2, 12, tzinfo=UTC).timestamp())
    assert (sunday, start, end) == (date(2026, 11, 1), datetime(2026, 10, 25, 22), datetime(2026, 11, 1, 23))
    # Spring: the week ending March 8, 2026 starts at 6 PM EST and ends at 6 PM EDT.
    _, start, end = note_digest.window(datetime(2026, 3, 9, 12, tzinfo=UTC).timestamp())
    assert (start, end) == (datetime(2026, 3, 1, 23), datetime(2026, 3, 8, 22))
    # Back to back, no gap and no overlap.
    _, _, previous_end = note_digest.window(datetime(2026, 10, 26, 12, tzinfo=UTC).timestamp())
    assert previous_end == datetime(2026, 10, 25, 22)


def _position(db, account, key, buy_at, sells=()):
    trade = Trade(account_id=account, ticker="MU", instrument_type="option", contracts=1, option_type="call", strike=100,
                  expiration=date(2026, 11, 21), avg_entry_premium=400, total_premium_paid=400, opened_at=buy_at,
                  closed_at=sells[-1][1] if sells else None, status="closed" if sells else "open")
    db.add(trade)
    db.flush()
    for role, side, price, at, raw in (("entry", "buy_to_open", 400, buy_at, key),
                                       *(("exit", "sell_to_close", p, t, f"{key}-out") for p, t in sells)):
        fill = Fill(account_id=account, ticker="MU", instrument_type="option", side=side, contracts=1, price=price, executed_at=at,
                    raw_email_id=raw, option_type="call", strike=100, expiration=date(2026, 11, 21))
        db.add(fill)
        db.flush()
        db.add(TradeFill(trade_id=trade.id, fill_id=fill.id, role=role))
    db.commit()
    return trade


def _alert(db, trade, account, key, detected, delivered=None):
    row = PositionAlert(id=uuid.uuid4(), account_id=account, source_key=key, kind="cut_cross", generation=0, trade_id=trade.id,
                        contract="MU 11/21/26 100C", contracts=1, avg_cost=400, mark=300, bid=300, gain_pct=-0.25,
                        detected_at=detected, delivered_at=delivered, delivery="sent")
    db.add(row)
    db.commit()
    return row


def test_a_phone_tap_answers_only_its_own_alert(db):
    # Two MU positions in two accounts, pinged the same minute; one "Cut it" tap on the second.
    roth = _position(db, ROTH, "roth-1", datetime(2026, 10, 21, 10, 0), sells=((240, datetime(2026, 10, 21, 15, 0)),))
    cash = _position(db, CASH, "cash-1", datetime(2026, 10, 21, 10, 0))
    _alert(db, roth, ROTH, "roth-1", datetime(2026, 10, 21, 14, 30))
    tapped = _alert(db, cash, CASH, "cash-1", datetime(2026, 10, 21, 14, 30))
    db.add(DayJournalEntry(operation_id=f"telegram-cut-{tapped.id}", day=WED, kind="decision", symbol="MU",
                           text="Exiting. Crossed the cut line at 10:30; tapped Cut it on the phone.", created_at=datetime(2026, 10, 21, 14, 32)))
    db.commit()
    [row] = alert_scorecard.week_by_kind(db, datetime(2026, 10, 19), datetime(2026, 10, 26))
    assert (row["pings"], row["acted"], row["ignored"], row["ignored_vs_alert_usd"]) == (2, 1, 1, -60.0)


def test_the_act_window_starts_when_the_phone_got_the_ping(db):
    # Detected 10:00, delivered 10:12, sold 10:23: 11 minutes after he was told, so acted.
    trade = _position(db, ROTH, "roth-1", datetime(2026, 10, 21, 9, 45), sells=((240, datetime(2026, 10, 21, 10, 23)),))
    _alert(db, trade, ROTH, "roth-1", datetime(2026, 10, 21, 14, 0), delivered=datetime(2026, 10, 21, 14, 12))
    [row] = alert_scorecard.week_by_kind(db, datetime(2026, 10, 19), datetime(2026, 10, 26))
    assert (row["acted"], row["ignored"]) == (1, 0)


def test_a_phone_tap_on_a_later_ping_answers_the_same_position_s_first_one(db):
    # Pinged twice (two arming generations), tapped on the second, sold after the window: the first is answered too.
    trade = _position(db, ROTH, "roth-1", datetime(2026, 10, 21, 9, 45), sells=((240, datetime(2026, 10, 21, 11, 30)),))
    _alert(db, trade, ROTH, "roth-1", datetime(2026, 10, 21, 14, 0))
    second = PositionAlert(id=uuid.uuid4(), account_id=ROTH, source_key="roth-1", kind="cut_cross", generation=1, trade_id=trade.id,
                           contract="MU 11/21/26 100C", contracts=1, avg_cost=400, mark=280, bid=280, gain_pct=-0.3,
                           detected_at=datetime(2026, 10, 21, 14, 40), delivery="sent")
    db.add(second)
    db.add(DayJournalEntry(operation_id=f"telegram-cut-{second.id}", day=WED, kind="decision", symbol="MU",
                           text="Exiting. tapped Cut it on the phone.", created_at=datetime(2026, 10, 21, 14, 41)))
    db.commit()
    [row] = alert_scorecard.week_by_kind(db, datetime(2026, 10, 19), datetime(2026, 10, 26))
    assert (row["pings"], row["acted"]) == (1, 1)
