# ruff: noqa: F811 (shared pytest fixture)
"""December 5 audit shapes, exercised only with journal fills, local calendar data and stubbed bars."""
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest
from sqlmodel import select

from app.engine import alert_scorecard, day_card, leak_bill, paper_cut
from app.models import Fill, FillInterrupt, PaperCutObservation
from tests.test_alert_scorecard import ROTH, alert, db, position  # noqa: F401 (fixture)
from tests.test_leak_bill import buy, sell


def minute(at, low, close):
    return {"t": at.replace(tzinfo=leak_bill.ET).isoformat(), "l": low, "c": close}


def utc(at):
    return at.replace(tzinfo=leak_bill.ET).astimezone(UTC).replace(tzinfo=None)


def line(db, trade, key):
    db.add(FillInterrupt(account_id=ROTH, fill_key=key, position_key=key, trade_id=trade.id, ticker=trade.ticker,
                         contract=trade.ticker, kinds="cut_line", title="Cut line", body="", executed_at=trade.opened_at,
                         detected_at=utc(trade.opened_at), delivery="sent"))
    db.commit()


def test_spy_dip_crosses_but_proceeds_are_priced_at_the_close():
    at = datetime(2026, 6, 3, 11, 30)
    fills = [buy(3, 95, at - timedelta(minutes=1)), sell(2, 150, at + timedelta(minutes=54)),
             sell(1, 151, at + timedelta(minutes=55))]
    bars = [minute(fills[0]["executed_at"], .40, .45), minute(at, .66, .67)]
    # The sent line rounds to $0.67. Use an above-line close as well to separate evidence from price.
    assert leak_bill.follow(False, fills, [bars[0], minute(at, .66, .68)]) == {
        "state": "ignored", "at": at, "held": 3, "cost": -247}
    assert leak_bill.follow(False, fills, bars)["cost"] == -250


def test_same_minute_is_counted_apart_in_bill_and_daily_review(db):
    at = datetime(2026, 6, 3, 11, 30)
    trade, key = position(db, "SPY", [(1, 100, at - timedelta(minutes=10))], [(1, 20, at)], status="closed", closed_at=at)
    line(db, trade, key)
    def bars(_):
        return [minute(at, .50, .60)]
    bill = leak_bill.week_bill(db, at.date(), at.date(), bars)
    row = bill["cut_line"]
    assert (row["pings"], row["acted"], row["ignored"], row.get("same_minute"), row["ignored_priced"]) == (1, 0, 0, 1, 0)
    assert "sale in the same minute" in " ".join(leak_bill.follow_lines(bill))
    [daily] = day_card.review(db, at.date(), bars)["rows"]
    assert (daily["state"], daily["usd"]) == ("same_minute", None)


@pytest.mark.parametrize("real", [0, 4])
def test_rule_bill_and_cut_line_exclude_only_the_rolled_quantity(db, real):
    buy_at = datetime(2026, 10, 27, 10)
    at = buy_at + timedelta(hours=1)
    close = at + timedelta(hours=1)
    sales = [(real, 243, close)] if real else []
    trade, key = position(db, "CRWV", [(real + 2, 110, buy_at)], sales + [(2, 121, close + timedelta(minutes=1))],
                          status="closed", closed_at=close + timedelta(minutes=1))
    trade.expiration = date(2026, 10, 30)
    roll = db.exec(select(Fill).where(Fill.price == 121)).one()
    roll.raw_email_id = "roll:derived-close"
    line(db, trade, key)
    bill = leak_bill.week_bill(db, at.date(), at.date(), lambda _: [minute(at, .68, .70)])
    expected = -692 if real else None
    assert (bill["saved"], bill["by_rule"]["deep_red"]["saved"], bill["broke"]) == (expected, expected, 1)
    assert bill["unmeasured_contracts"] == bill["by_rule"]["deep_red"]["unmeasured_contracts"] == 2
    [row] = bill["cut_line"]["rows"]
    assert (row["usd"], row["unmeasured_contracts"]) == (expected, 2)
    title, body = leak_bill.render(bill, "Oct 26")
    assert "Rolled contracts" in body
    if not real:
        assert "unmeasured" in title and "came out even" not in body


@pytest.mark.parametrize("held,excluded,actual", [(1, 0, 10), (2, 1, 10)])
def test_scorecard_only_excludes_rolls_that_close_observed_contracts(db, held, excluded, actual):
    at = datetime(2026, 10, 27, 10)
    trade, key = position(db, "MU", [(held, 100, at - timedelta(minutes=5)), (1, 100, at + timedelta(minutes=20))],
                          [(1, 10, at + timedelta(hours=1)), (held, 121, at + timedelta(hours=2))],
                          status="closed", closed_at=at + timedelta(hours=2))
    db.exec(select(Fill).where(Fill.price == 121)).one().raw_email_id = "roll:close"
    row = alert(db, trade, key, utc(at), contracts=held, bid=70)
    result = alert_scorecard._outcome(db, row, trade)
    assert result["state"] == "closed"
    assert (result["actual_usd"], result["sell_at_alert_usd"], result.get("unmeasured_contracts", 0)) == (actual, 70, excluded)
    [weekly] = alert_scorecard.week_by_kind(db, utc(at), utc(at + timedelta(days=1)))
    assert (weekly["ignored_closed"], weekly["ignored_vs_alert_usd"], weekly.get("unmeasured_contracts", 0)) == (1, -60, excluded)
    cost = alert_scorecard.week_cost(db, utc(at), utc(at + timedelta(days=1)))
    assert (cost["vs_alert_usd"], cost.get("unmeasured_contracts", 0)) == (-60, excluded)


def test_sale_already_in_ping_holding_is_excluded_everywhere(db):
    at = datetime(2026, 10, 21, 10)
    trade, key = position(db, "MU", [(2, 100, at - timedelta(minutes=15))],
                          [(1, 180, at), (1, 10, at + timedelta(hours=1))], status="closed", closed_at=at + timedelta(hours=1))
    line(db, trade, key)
    row = alert(db, trade, key, utc(at), contracts=1, bid=70, kind="cut_cross")
    row.cross_source, row.crossed_at, row.cross_price, row.delivered_at = "quote", utc(at), 70, utc(at)
    db.commit()
    [weekly] = alert_scorecard.week_by_kind(db, utc(at), utc(at + timedelta(days=1)))
    assert (weekly["acted"], weekly["ignored"], weekly["ignored_vs_alert_usd"]) == (0, 1, -60)
    assert alert_scorecard.week_cost(db, utc(at), utc(at + timedelta(days=1)))["vs_alert_usd"] == -60
    [daily] = day_card.review(db, at.date(), lambda _: [])["rows"]
    assert (daily["state"], daily["usd"]) == ("ignored", 60)


def test_same_minute_mu_exits_use_source_order_for_bill_alert_and_paper(db):
    at = datetime(2026, 10, 9, 11)
    sale = at.replace(hour=12, minute=18)
    fills = [buy(3, 100, at - timedelta(hours=1)), buy(1, 80, at + timedelta(minutes=10)),
             {**sell(1, 89, sale), "key": "a", "id": UUID(int=4)},
             {**sell(2, 87, sale), "key": "b", "id": UUID(int=3)},
             {**sell(1, 75, sale), "key": "c", "id": UUID(int=2)}]
    assert leak_bill.follow(False, fills, [minute(at, .65, .66)])["cost"] == -65  # inverse UUID order gives -51
    trade, key = position(db, "MU", [(f["contracts"], f["price"], f["executed_at"]) for f in fills[:2]],
                          [(f["contracts"], f["price"], sale) for f in reversed(fills[2:])], status="closed", closed_at=sale)
    for f in db.exec(select(Fill).where(Fill.side == "sell_to_close")).all():
        f.raw_email_id = next(x["key"] for x in fills[2:] if x["price"] == f.price)
    row = alert(db, trade, key, utc(at), contracts=3, bid=66)
    assert alert_scorecard._outcome(db, row, trade)["vs_alert_usd"] == 65
    observe(db, trade, key, at, 3, 66)
    assert paper_cut.summary(db)["paper_minus_actual_usd"] == -65


def test_crwd_truncated_bars_cannot_prove_no_cross():
    at = datetime(2025, 10, 29, 13, 32)
    fills = [buy(2, 100, at - timedelta(minutes=1)), sell(1, 120, at.replace(hour=14, minute=41)),
             sell(1, 125, at.replace(hour=14, minute=45))]
    assert leak_bill.follow(False, fills, [minute(at, .81, .85)])["state"] == "unpriced"


def test_half_day_ends_with_1259_bar_and_cannot_bill_the_1pm_rule():
    at = datetime(2026, 11, 27, 11, 59)
    fills = [buy(1, 100, at), sell(1, 110, at.replace(hour=13, minute=10))]
    bars = [minute(at + timedelta(minutes=i), .99, 1) for i in range(1, 61)]
    bars.append(minute(at.replace(hour=13, minute=3), .65, .95))
    found = leak_bill.bill_trade(at.date(), False, fills, bars)
    assert found["cut"] is None and not found["saved"]
    assert leak_bill.follow(False, fills, bars)["state"] == "not_hit"
    assert not leak_bill.unpriced(at.date(), fills, fills[-1]["executed_at"], bars)


def observe(db, trade, key, at, held, bid):
    db.add(PaperCutObservation(account_id=trade.account_id, source_key=key, trade_id=trade.id, contract=f"{trade.ticker} call",
                              expiration=trade.expiration, opened_at=trade.opened_at, contracts=held, avg_cost=100,
                              mark=bid, bid=bid, gain_pct=-.3, sold_before=0, detected_at=utc(at)))
    db.commit()


def test_stale_paper_holding_is_unmeasured_after_earlier_sale_arrives(db):
    at = datetime(2026, 10, 21, 11)
    trade, key = position(db, "SPY", [(2, 100, at - timedelta(hours=1))],
                          [(1, 160, at - timedelta(minutes=2))], status="expired", closed_at=at.replace(hour=16))
    observe(db, trade, key, at, 2, 70)  # sale was missing from the snapshot, now in the journal
    summary = paper_cut.summary(db)
    assert (summary["closed"], summary["not_measured"], summary["paper_minus_actual_usd"]) == (0, 1, None)
    [row] = summary["rows"]
    assert row["paper_usd"] is row["actual_usd"] is None and "holding" in row["why"]


def test_combined_rule_bill_names_what_the_number_prices():
    rules = {"deep_red": {"trades": 1, "saved": 540}, "add": {"trades": 1, "saved": 930},
             "past_1pm": {"trades": 0, "saved": 0}}
    title, body = leak_bill.render({"saved": 1470, "trades": 1, "broke": 1, "broke_pnl": -1500,
                                    "unpriced": 0, "by_rule": rules}, "Aug 31")
    assert title == "LEAK BILL · $1,470" and "Pricing each measured break on the actual position" in body


def test_ambiguous_minute_with_both_a_buy_and_a_sale_cannot_be_scored(db):
    at = datetime(2026, 10, 21, 11)
    # A held count of one fits both orders: neither of these minute-stamped fills booked yet, or both booked.
    trade, key = position(db, "MU", [(1, 100, at - timedelta(hours=1)), (1, 110, at)],
                          [(1, 180, at), (1, 10, at + timedelta(hours=1))], status="closed", closed_at=at + timedelta(hours=1))
    row = alert(db, trade, key, utc(at), contracts=1, bid=70)
    assert alert_scorecard._outcome(db, row, trade)["state"] == "not_measured"
    [kind] = alert_scorecard.week_by_kind(db, utc(at), utc(at + timedelta(days=1)))
    assert (kind["pings"], kind["acted"], kind["ignored"], kind["unscored"]) == (1, 0, 0, 1)


def test_sale_in_delivery_minute_can_fall_between_detection_and_receipt(db):
    at = datetime(2026, 10, 21, 11)
    trade, key = position(db, "MU", [(1, 100, at - timedelta(hours=1))],
                          [(1, 180, at)], status="closed", closed_at=at)
    row = alert(db, trade, key, utc(at), contracts=1, bid=70, kind="cut_cross")
    row.crossed_at, row.cross_source, row.cross_price = utc(at), "quote", 70
    row.delivered_at = utc(at) + timedelta(seconds=8)
    line(db, trade, key)
    [kind] = alert_scorecard.week_by_kind(db, utc(at), utc(at + timedelta(days=1)))
    assert (kind["acted"], kind["ignored"], kind["rows"][0]["state"]) == (0, 0, "same_minute")
    [day] = day_card.review(db, at.date(), lambda _: [])["rows"]
    assert (day["state"], day["usd"]) == ("same_minute", None)


def test_a_skipped_minute_is_tolerated_but_an_expiry_needs_the_last_session():
    at = datetime(2026, 11, 27, 12, 55)  # a 13:00 half day
    fills = [buy(1, 100, at)]
    bars = [minute(at + timedelta(minutes=i), .80, .90) for i in [1, 2, 4]]  # 12:58 skipped (thin contracts do)
    assert leak_bill.follow(False, [*fills, sell(1, 100, at + timedelta(minutes=4))], bars)["state"] == "not_hit"
    assert leak_bill.follow(True, fills, bars, closed=at.replace(hour=16))["state"] == "not_hit"
    assert leak_bill.follow(True, fills, bars, closed=datetime(2026, 11, 30, 16))["state"] == "unpriced"


def test_rule_bill_source_order_for_same_minute_buys():
    at = datetime(2026, 10, 9, 10)
    first = {**buy(1, 100, at), "key": "a", "id": UUID(int=2)}
    add = {**buy(1, 80, at), "key": "b", "id": UUID(int=1)}
    out = sell(2, 50, at + timedelta(minutes=20))
    assert leak_bill.bill_trade(at.date(), False, [add, out, first], [])["saved"] == {"add": 30}


def test_a_few_skipped_minutes_still_read_not_hit_but_a_long_silence_is_unpriced():
    from datetime import datetime, timedelta
    from app.engine import leak_bill
    start, end = datetime(2026, 12, 2, 10, 0), datetime(2026, 12, 2, 11, 0)
    full = {start + timedelta(minutes=m): 50.0 for m in range(61)}
    thin = {k: v for k, v in full.items() if k.minute not in (10, 11, 30)}
    silent = {k: v for k, v in full.items() if not 10 <= k.minute <= 40}
    assert leak_bill._covered(start, end, full) and leak_bill._covered(start, end, thin)
    assert not leak_bill._covered(start, end, silent)
    assert not leak_bill._covered(start, end, {})


def test_a_month_the_calendar_has_not_loaded_still_uses_regular_hours(monkeypatch):
    from datetime import date
    from app.engine import leak_bill
    monkeypatch.setattr(leak_bill.chart_calendar, "stored", lambda day: None)
    assert leak_bill._session(date(2027, 1, 6)) == (leak_bill.OPEN_MINUTE, leak_bill.CLOSE_MINUTE)
    assert leak_bill._session(date(2027, 1, 9)) == (0, 0)  # Saturday


def test_the_review_names_an_ignored_ping_with_no_price_and_a_mismatch_apart():
    from app.engine import day_card
    assert day_card._what({"state": "ignored", "usd": None}) == "ignored, cost unmeasured"
    assert day_card._what({"state": "unreconciled", "usd": None}) == "fills don't match the ping, unscored"


def test_the_review_never_shows_a_bare_not_measured(monkeypatch):
    from datetime import date
    from app.engine import day_card, leak_bill
    bill = {"cut_line": {"rows": [{"position": "a", "contract": "X", "at": None, "state": "not_measured", "usd": None}], "unpriced": 0},
            "pings": [{"kind": "hold_hour", "kind_label": "Held an hour", "rows": [
                {"position": "b", "contract": "Y", "at": None, "state": "not_measured", "usd": None}]}],
            "trades": 0, "broke": 0, "saved": {}, "unpriced": 0}
    monkeypatch.setattr(leak_bill, "week_bill", lambda *a, **k: bill)
    rows = day_card.review(None, date(2026, 12, 2), bars_for=lambda t: [])["rows"]
    assert sorted((r["kind"], r["state"]) for r in rows) == [("cut_line", "unreconciled"), ("hold_hour", "ignored")]
    assert {day_card._what(r) for r in rows} == {"fills don't match the ping, unscored", "ignored, cost unmeasured"}
