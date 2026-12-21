"""Quick-entry study: the robot exit ignores what the owner did, features use only what was known at entry."""
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import random

import numpy as np

from scripts import exit_counterfactual_study as x
from scripts import quick_entry_study as q


def _fill(side, at, price, contracts=1):
    return {"side": side, "contracts": Decimal(contracts), "price": Decimal(str(price)), "at": x.et(at)}


def _bars(day, prices):
    """Option bars from 09:30, one a minute."""
    start = x.et(f"{day}T09:30:00")
    return [{"t": start + timedelta(minutes=i), "o": Decimal(str(p)), "c": Decimal(str(p))} for i, p in enumerate(prices)]


def _trade(i, day, ticker="AMD", option_type="call", strike=100, status="closed"):
    return {"id": f"t{i}", "ticker": ticker, "option_type": option_type, "strike": strike,
            "expiration": date.fromisoformat(day), "status": status}


def test_robot_marks_the_first_lot_at_the_hour_whatever_the_exit_was():
    day = "2026-03-02"
    first = x.et(f"{day}T10:00:00")
    bars = _bars(day, [1.00] * 30 + [2.00] * 60 + [3.00] * 300)  # 2.00 from 10:00, 3.00 from 11:00
    got = q.robot(bars, first, x.session_close(date.fromisoformat(day)), Decimal("200"), Decimal(2), 60)
    assert got["base"]["ret"] == -3.0  # the 10:59 bar closes 2.00; 3% haircut
    assert got["base"]["dollars"] == -12.0
    assert got["stress"]["ret"] == -9.0
    assert q.robot(bars[:35], first, x.session_close(date.fromisoformat(day)), Decimal("200"), Decimal(2), 60) is None  # stale


def test_robot_uses_the_close_for_a_late_entry_and_skips_the_last_minutes():
    day = date(2026, 3, 2)
    bars = _bars(day.isoformat(), [1.00] * 390)
    late = x.et("2026-03-02T15:30:00")
    assert q.robot(bars, late, x.session_close(day), Decimal("100"), Decimal(1), 60)["base"]["ret"] == -3.0
    assert q.robot(bars, x.et("2026-03-02T15:57:00"), x.session_close(day), Decimal("100"), Decimal(1), 60) is None


def test_rows_carry_entry_features_and_the_hold_group():
    day = "2026-03-02"
    trades = [_trade(1, day), _trade(2, day, option_type="put", strike=95)]
    fills = {"t1": [_fill(x.ENTRY, f"{day}T10:00:00", 200), _fill(x.ENTRY, f"{day}T10:20:00", 150), _fill(x.EXIT, f"{day}T10:30:00", 100, 2)],
             "t2": [_fill(x.ENTRY, f"{day}T11:00:00", 100), _fill(x.EXIT, f"{day}T14:00:00", 200)]}
    stock = [(570 + i, 100.0, 100.0 + (1.0 if i >= 10 else 0.0), 100.5, 1000.0) for i in range(390)]
    rows, excluded = q.build_rows(trades, fills, {"t1": {"trade_id": "t1", "setup": "breakout", "primary_mistake": "none", "grade": "B"}},
                                  lambda t, a, b: _bars(day, [2.0] * 390), lambda t, d: stock)
    assert excluded == {}
    one, two = rows
    assert one["held"] == "under 60 minutes" and two["held"] == "later that session"
    assert one["lot_premium"] == 200.0  # the 10:20 add is not part of the first lot
    assert one["actual_pnl"] == -150.0 and one["marks"]["60"]["base"]["ret"] == -3.0
    assert one["features"] == {"time_of_day": "10:00-11:30", "dte": "0", "side": "call", "ticker_class": "single stock",
                               "vwap": "with", "from_open": "with", "moneyness": "in the money", "size": None,
                               "sequence": "first of day"}
    assert two["features"]["sequence"] == "later, day down" and two["features"]["vwap"] == "against"
    assert two["features"]["moneyness"] == "over 3% out"
    assert one["tags"]["setup"] == "breakout" and two["tags"]["setup"] is None


def test_the_whole_run_holds_together_on_made_up_trades(tmp_path, monkeypatch):
    rng = random.Random(1)
    trades, fills = [], []
    day = date(2026, 5, 1)
    for i in range(400):
        while day.weekday() >= 5:
            day += timedelta(days=1)
        hour = rng.choice((9, 10, 12, 14))
        opened = datetime.combine(day, datetime.min.time()).replace(hour=hour, minute=35)
        trades.append({"id": f"t{i}", "ticker": rng.choice(("AMD", "SPY")), "option_type": rng.choice(("call", "put")), "strike": 100,
                       "expiration": (day + timedelta(days=rng.choice((0, 2, 7)))).isoformat(), "status": "closed",
                       "opened_at": opened.isoformat(), "closed_at": opened.isoformat(), "realized_pnl": 0, "total_premium_paid": 100})
        fills += [{"trade_id": f"t{i}", "fill_id": f"a{i}", "role": "entry", "side": x.ENTRY, "contracts": 1, "price": 100,
                   "executed_at": opened.isoformat()},
                  {"trade_id": f"t{i}", "fill_id": f"b{i}", "role": "exit", "side": x.EXIT, "contracts": 1,
                   "price": round(rng.uniform(50, 160), 0), "executed_at": (opened + timedelta(minutes=rng.choice((10, 90)))).isoformat()}]
        if i % 3 == 2:
            day += timedelta(days=1)
    path = tmp_path / "trades.json"
    path.write_text(json.dumps({"protocol_id": q.PROTOCOL_ID, "trades": trades, "fills": fills, "tags": []}))

    def option_reader(cache, fetch):
        def read(trade, start, end):
            return [{"t": start + timedelta(minutes=i), "o": Decimal(1), "c": Decimal(str(round(rng.uniform(0.6, 1.5), 2)))}
                    for i in range(int((end - start).total_seconds() // 60))]
        return read
    monkeypatch.setattr(q, "option_reader", option_reader)
    monkeypatch.setattr(q, "stock_reader", lambda cache: lambda ticker, d: [(570 + i, 100.0, 100.0 + (i % 7) * 0.2, 100.3, 500.0) for i in range(390)])
    monkeypatch.setattr(q, "BOOTSTRAP", 400)
    results = q.run(path, tmp_path, tmp_path)
    assert results["scored"] == 400
    assert sum(g["n"] for g in results["part_1_what_he_did"].values()) == 400
    assert results["part_3_entry_features"]["contrasts"] == 28
    assert results["part_3_entry_features"]["act_on"] == []  # noise marks nothing
    assert results["part_3_entry_features"]["omnibus"]["ran"]
    assert np.isfinite(results["part_2_entries_without_exits"]["all"]["ret_60"]["mean"])
