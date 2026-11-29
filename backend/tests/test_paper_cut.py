# ruff: noqa: F811  (pytest fixtures imported from test_position_alerts are parameters here)
"""The paper auto-exit: 0-3 DTE long options down 20% or more an hour after the first entry, recorded once and scored
against what the owner actually did. Paper only; nothing is sent or placed."""

from datetime import date

import pytest
from sqlmodel import Session, select

from app.engine import paper_cut, position_alerts
from app.models import PaperCutObservation
from tests.test_position_alerts import FRI, WED, at, engine, fill, on_wednesday, world  # noqa: F401, F811  (shared fixtures)


@pytest.fixture(autouse=True)
def switched_on(monkeypatch):
    monkeypatch.setenv("POSITION_ALERTS_ENABLED", "true")
    monkeypatch.setenv("PAPER_HOUR_CUT_ENABLED", "true")
    monkeypatch.delenv("POSITION_HOLD_ALERTS", raising=False)


def observations(engine):
    with Session(engine) as db:
        return db.exec(select(PaperCutObservation).order_by(PaperCutObservation.detected_at)).all()


def run_at(clock, watcher, hhmm, day=WED):
    clock.now = at(day, hhmm)
    watcher._last_run = 0
    watcher.run()


def score(engine):
    with Session(engine) as db:
        return paper_cut.summary(db)


def test_the_switch_is_off_by_default_and_on_it_records_one_paper_sale_at_the_bid(engine, world, monkeypatch):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 200, "2026-10-21T09:45")  # two at $2.00, expiring Friday
    quotes.set(1.50, 1.70)  # mid $1.60: down exactly 20%
    monkeypatch.delenv("PAPER_HOUR_CUT_ENABLED")
    run_at(clock, watcher, "10:50")
    assert observations(engine) == []
    monkeypatch.setenv("PAPER_HOUR_CUT_ENABLED", "true")
    run_at(clock, watcher, "10:51")
    quotes.set(1.00, 1.10)  # deeper later: still the first moment it tripped
    run_at(clock, watcher, "11:20")
    [obs] = observations(engine)
    assert (obs.contracts, obs.avg_cost, obs.mark, obs.bid, round(obs.gain_pct, 4)) == (2, 200, 160, 150, -0.2)
    body = score(engine)
    assert (body["observed"], body["open"], body["closed"], body["paper_minus_actual_usd"]) == (1, 1, 0, None)
    assert body["rows"][0]["paper_usd"] == 300
    assert quotes.calls == 3  # the monitor's own quote read, nothing extra


@pytest.mark.parametrize("case", ["too_soon", "not_deep", "far_expiry", "quote_before_the_hour", "ask_before_the_hour", "no_midpoint"])
def test_the_rule_needs_short_dated_an_hour_in_deep_red_and_a_judged_quote_from_after_the_hour(engine, world, case):
    clock, quotes, watcher = world
    expiration = date(2026, 10, 26) if case == "far_expiry" else FRI  # 5 days out
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 200, "2026-10-21T09:45", expiration=expiration)
    quotes.set(1.50, 1.70)
    if case == "not_deep":
        quotes.set(1.52, 1.72)  # mid $1.62: down 19%
    if case == "no_midpoint":
        quotes.set(1.20, 2.00)  # spread too wide to judge a midpoint
    if case == "quote_before_the_hour":
        quotes.age = quotes.ask_age = 90  # the quote is from 10:44:30, the hour is 10:45
    if case == "ask_before_the_hour":
        quotes.ask_age = 90  # a fresh bid, but the midpoint's ask is from 10:44:30
    run_at(clock, watcher, "10:44" if case == "too_soon" else "10:46")
    assert observations(engine) == []


def test_the_same_position_at_the_same_minute_does_trip_the_rule(engine, world):
    """The control for the cases above: nothing but the one condition differs."""
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 200, "2026-10-21T09:45")
    quotes.set(1.50, 1.70)
    run_at(clock, watcher, "10:46")
    assert len(observations(engine)) == 1


def test_a_put_held_overnight_counts_from_its_first_entry_and_an_add_does_not_restart_the_clock(engine, world):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 300, "2026-10-20T15:30", option_type="put")  # Tuesday afternoon
        fill(db, "buy_to_open", 1, 100, "2026-10-21T09:50", option_type="put")  # added Wednesday: cost $2.00
    quotes.set(1.50, 1.70)
    run_at(clock, watcher, "09:55")  # minutes after the add, a day after the first entry
    [obs] = observations(engine)
    assert (obs.contracts, obs.avg_cost, obs.mark) == (2, 200, 160)


def test_the_score_is_the_paper_sale_against_what_the_same_contracts_fetched(engine, world):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 200, "2026-10-21T09:45")
    quotes.set(1.50, 1.70)
    run_at(clock, watcher, "10:50")
    with Session(engine) as db:
        fill(db, "sell_to_close", 2, 120, "2026-10-21T11:30")  # held and sold lower
    body = score(engine)
    assert (body["closed"], body["paper_better"], body["paper_minus_actual_usd"]) == (1, 1, 60.0)
    assert (body["rows"][0]["actual_usd"], body["rows"][0]["paper_minus_actual_usd"]) == (240.0, 60.0)


def test_a_recovery_scores_against_the_paper_exit(engine, world):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 200, "2026-10-21T09:45")
    quotes.set(1.50, 1.70)
    run_at(clock, watcher, "10:50")
    with Session(engine) as db:
        fill(db, "sell_to_close", 1, 180, "2026-10-21T11:30")
        fill(db, "sell_to_close", 1, 180, "2026-10-21T12:30")
    body = score(engine)
    assert (body["closed"], body["paper_worse"], body["paper_minus_actual_usd"]) == (1, 1, -60.0)


def test_a_paper_failure_never_takes_the_alerts_down(engine, world, monkeypatch):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T09:45")

    def broken(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(paper_cut, "record_pass", broken)
    quotes.set(4.50)  # +13%: arms the give-back
    run_at(clock, watcher, "10:00")
    quotes.set(4.10)  # back to +3%: the give-back fires
    run_at(clock, watcher, "10:01")
    with Session(engine) as db:
        assert [a.kind for a in db.exec(select(position_alerts.PositionAlert)).all()] == ["giveback"]


def test_the_ping_week_route_carries_the_score(engine, world, monkeypatch):
    from app.routers import copilot_desk, today
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 200, "2026-10-21T09:45")
    quotes.set(1.50, 1.70)
    run_at(clock, watcher, "10:50")
    monkeypatch.setattr(today, "_now", lambda: at(WED, "12:00"))
    with Session(engine) as db:
        body = copilot_desk.desk_ping_week(db)
    assert body["paper_cut"]["observed"] == 1 and body["paper_cut"]["rule"] == {"days": 3, "down_pct": 20, "minutes": 60}


def test_a_sale_in_the_observation_s_own_minute_is_not_scored_again(engine, world):
    """Fill times carry minutes only: a partial sale already reflected in the observation's holding must not count as
    selling the contract it still held (Codex review of #943)."""
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 200, "2026-10-21T09:45")
        fill(db, "sell_to_close", 1, 180, "2026-10-21T10:50")
    quotes.set(1.50, 1.70)
    run_at(clock, watcher, "10:50")
    [obs] = observations(engine)
    assert (obs.contracts, obs.sold_before) == (1, 1)
    assert score(engine)["open"] == 1  # the one still held has not been sold
    with Session(engine) as db:
        fill(db, "sell_to_close", 1, 120, "2026-10-21T11:30")
    body = score(engine)
    assert (body["closed"], body["paper_minus_actual_usd"], body["rows"][0]["actual_usd"]) == (1, 30.0, 120.0)
