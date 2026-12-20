"""Invented prices only. No deck, provider, calendar or database reads."""
from datetime import date, timedelta

import pytest

from app.engine import level_score as score


def scene(i=1):
    return {"id": i, "day": str(date(2024, 1, 1) + timedelta(days=i * 4)),
            "bars": [[100, 101, 99, 100] for _ in range(62)]}


def trade(i=1, level=101, side=-1):
    return dict(id=i, kind="trade", level=level, side=side)


def test_rebreak_clock_and_fade_costs():
    d = scene()
    bars = d["bars"]
    # A wick and exact close on the level cannot trigger.
    bars[15] = [100, 103, 100, 101]
    bars[16] = [101, 103, 100, 102]
    bars[18] = [103, 105, 100, 102]
    bars[33] = [99, 107, 98, 105]  # exit opening print only
    row = score.outcome(d, trade())
    own, auto = row["a"], row["b"]
    assert [own[k] for k in ("confirm", "entry", "exit")] == [17, 18, 33]
    assert own["best"] == pytest.approx(100 * (1 - 99 / 103))
    assert own["worst"] == pytest.approx(100 * (1 - 105 / 103))
    assert own["net"] == pytest.approx(1000 * 3.94 / 103)
    assert own["stress"] == pytest.approx(1000 * 3.88 / 103)
    assert auto["net"] == pytest.approx(-1000 * 4.06 / 103)
    assert row["parts"] == {"pass": 0, "level": 0, "bias": row["delta"]}
    # The high wins an exact tie. If we pass we still pay for skipping Auto.
    skip = score.outcome(d, {"kind": "pass"})
    assert skip["parts"]["pass"] == -auto["net"]
    assert skip["a"]["net"] == 0
    assert score.outcome(d, {"kind": "known"})["delta"] is None
    assert score.outcome(d, trade(level=110))["parts"]["level"] == -auto["net"]
    assert score.crossing(d, 100) is None
    bars[14][3] = 99
    assert score.crossing(d, 99) == -1


def test_deadline_and_uncertain_prices():
    d = scene()
    bars = d["bars"]
    bars[45] = [100, 100, 96, 98]
    assert score.outcome(d, trade(level=99))["a"]["status"] == "No trigger"
    bars[44] = [100, 100, 97, 98]
    bars[46] = [98, 100, 97, 99]
    bars[61] = [96, 100, 95, 97]
    leg = score.outcome(d, trade(level=99))["a"]
    assert leg["entry"] == 46 and leg["exit"] == 61
    assert leg["net"] == pytest.approx(1000 * 1.94 / 98)
    bars[50] = None
    leg = score.outcome(d, trade(level=99))["a"]
    assert "best" not in leg and leg["net"] is not None
    bars[61] = None
    assert score.outcome(d, trade(level=99))["delta"] is None
    bars[15] = None
    assert score.outcome(d, {"kind": "pass"})["b"]["status"] == "Missing"


def test_only_complete_robust_advantage_can_qualify():
    rows = []
    for i in range(1, 101):
        d = scene(i)
        d["bars"][15] = [100, 103, 100, 102]
        d["bars"][17] = [103, 104, 102, 103]
        d["bars"][32] = [101, 102, 100, 101]
        rows.append(score.outcome(d, trade(i)))
    assert not score.summary([])["qualifies"]
    assert score.summary(rows[:-1])["ci"] is None
    summary = score.summary(rows)
    assert summary["qualifies"] and summary["ci"][1][0] > 0
    assert summary["bias"] == pytest.approx(summary["diff"])
    assert not score.summary([dict(row, delta6=-1) for row in rows])["qualifies"]
    assert not score.summary([dict(r, delta=0) for r in rows])["qualifies"]
    assert not score.summary([dict(r, parts=None) if i < 11 else r
                              for i, r in enumerate(rows)])["qualifies"]
