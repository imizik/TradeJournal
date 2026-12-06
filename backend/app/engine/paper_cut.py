"""The paper auto-exit: would selling the measured leak automatically have beaten what the owner did?

The November 24, 2026 edge audit found the real leak in short-dated options held while down: 0-3 days to expiry,
down 20% or more after an hour (``add_check``'s ``SHORT_DATED_DAYS``, ``DEEP_PCT``, ``LONG_HOLD_MINUTES``). The live
one-hour ping and the desk's cut line both use 30%, so this tests the audit's own 20% on paper, against the owner's
real positions, without changing either.

On each pass of the position monitor (``position_alerts.PositionAlerts.run``, regular hours only), an open long
option is recorded once (``PaperCutObservation``) the first time all of these hold:

- its expiry is 0 to ``SHORT_DATED_DAYS`` calendar days away (New York date);
- ``LONG_HOLD_MINUTES`` or more have passed since its first entry fill, overnight included, and the quote is from
  after that minute; adding to it or selling part of it never restarts the clock;
- its judged midpoint (``position_alerts.judged_quote``: fresh bid and ask, spread within ``MAX_SPREAD``) is
  ``DEEP_PCT`` or more under the remaining contracts' first-in-first-out average cost.

The paper sale is that quote's bid times the contracts still held: gross, no fees, no slippage past the bid. It is
scored with the alert scorecard's measure (``alert_scorecard._outcome``) against what those same contracts actually
fetched: the position's sales after the ones already made when it was recorded (``sold_before``), first in first out,
plus nothing for contracts that expired. At scoring time both the holding and sales already booked must reconcile
with the fills now on file. Rolled contracts are excluded from both dollar amounts. Nothing here places,
changes or suggests an order, and nothing is sent to the phone; it is a rule, not a model's call.

Off unless ``PAPER_HOUR_CUT_ENABLED=true`` (the owner's switch), and it rides the position monitor, so
``POSITION_ALERTS_ENABLED`` must be on too; ``POSITION_HOLD_ALERTS`` does not matter. Recorded observations stay
readable on /proof after the switch goes off. A failure here is logged and never touches the alerts.
"""
from __future__ import annotations

from datetime import UTC, datetime
import logging
import os

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.engine import add_check
from app.engine.chart_math import ET
from app.models import PaperCutObservation

log = logging.getLogger(__name__)

SHORT_DATED_DAYS = add_check.SHORT_DATED_DAYS  # 3
DEEP_PCT = add_check.DEEP_PCT / 100  # 0.20
HOLD_MINUTES = add_check.LONG_HOLD_MINUTES  # 60
RECENT = 10
EPSILON = 1e-9


def enabled() -> bool:
    return os.environ.get("PAPER_HOUR_CUT_ENABLED", "").lower() == "true"


def _utc(stamp: float) -> datetime:
    return datetime.fromtimestamp(stamp, UTC).replace(tzinfo=None)


def candidate(position: dict, mark: dict | None, now: float) -> dict | None:
    """The observation's values when this position trips the rule on this quote, else None. ``position`` is one of
    ``position_alerts.open_positions``; ``mark`` its ``judged_quote`` (dollars per contract)."""
    if not mark or mark.get("mark") is None or not mark.get("bid") or mark.get("quoted_at") is None:
        return None  # no midpoint to judge, or nobody bidding: no fair paper sale
    cost = position["avg_cost"]
    if not cost or cost <= 0 or not position["contracts"]:
        return None
    days = (position["expiration"] - datetime.fromtimestamp(now, ET).date()).days
    if not 0 <= days <= SHORT_DATED_DAYS:
        return None
    due = position["opened_at"].replace(tzinfo=ET).timestamp() + HOLD_MINUTES * 60  # fill times are New York wall clock
    if now < due or min(mark["quoted_at"], mark.get("ask_at") or 0) < due:  # bid and ask both from after the hour
        return None
    gain_pct = (mark["mark"] - cost) / cost
    if gain_pct > -DEEP_PCT + EPSILON:  # exactly 20% down counts, whatever the float says
        return None
    return {"account_id": position["account_id"], "source_key": position["source_key"], "trade_id": position["trade"].id,
            "contract": position["contract"], "expiration": position["expiration"], "opened_at": position["opened_at"],
            "contracts": float(position["contracts"]), "avg_cost": round(cost, 4), "mark": mark["mark"], "bid": mark["bid"],
            "gain_pct": gain_pct, "sold_before": float(position.get("sold") or 0.0),  # read with the holding: no race
            "quoted_at": _utc(mark["quoted_at"]), "detected_at": _utc(now)}


def record_pass(engine, positions: list[dict], marks: dict, now: float) -> int:
    """Record every position that trips the rule on this pass and has no observation yet; returns how many were new.
    Uses the monitor's own positions and quotes: no extra quote request."""
    found = [c for p in positions if (c := candidate(p, marks.get(p["occ"]), now)) is not None]
    if not found:
        return 0
    added = 0
    with Session(engine) as db:
        for values in found:
            if db.exec(select(PaperCutObservation.id).where(PaperCutObservation.account_id == values["account_id"],
                                                            PaperCutObservation.source_key == values["source_key"])).first():
                continue  # once per position: the first time it tripped
            db.add(PaperCutObservation(**values))
            try:
                db.commit()
                added += 1
                log.info("Paper auto-exit recorded for %s at bid %.2f", values["contract"], values["bid"] / 100)
            except IntegrityError:  # another process recorded it first
                db.rollback()
    return added


def summary(db: Session) -> dict:
    """Every observation scored against what the owner did, for /proof. ``paper_minus_actual_usd`` sums the resolved
    ones: positive means the paper exit would have fetched that much more than he did; None until one resolves."""
    from app.engine import alert_scorecard  # it imports position_alerts, which imports this module
    rows, found = [], {}
    for obs in db.exec(select(PaperCutObservation).order_by(PaperCutObservation.detected_at)).all():
        symbol = obs.contract.split(" ")[0]
        key = (obs.account_id, obs.source_key)
        if key not in found:
            found[key] = alert_scorecard.position_trade(db, obs.account_id, symbol, obs.source_key, obs.trade_id)
        # Same fields as a position alert (bid, mark, contracts, detected_at): the scorecard's measure reads either.
        outcome = alert_scorecard._outcome(db, obs, found[key], sold_before=obs.sold_before)
        rows.append({"contract": obs.contract, "at": int(obs.detected_at.replace(tzinfo=UTC).timestamp()),
                     "pnl_pct": round(obs.gain_pct * 100, 1), "contracts": obs.contracts,
                     "paper_usd": outcome.get("sell_at_alert_usd"), "state": outcome["state"],
                     "unmeasured_contracts": outcome.get("unmeasured_contracts", 0),
                     "actual_usd": outcome.get("actual_usd"), "how": outcome.get("how"), "why": outcome.get("why"),
                     "paper_minus_actual_usd": None if outcome["state"] != "closed" else round(-outcome["vs_alert_usd"], 2)})
    closed = [r["paper_minus_actual_usd"] for r in rows if r["state"] == "closed"]
    rows.reverse()
    return {"enabled": enabled(), "rule": {"days": SHORT_DATED_DAYS, "down_pct": round(DEEP_PCT * 100), "minutes": HOLD_MINUTES},
            "observed": len(rows), "closed": len(closed), "open": sum(1 for r in rows if r["state"] == "open"),
            "not_measured": sum(1 for r in rows if r["state"] == "not_measured"),
            "unmeasured_contracts": sum(r["unmeasured_contracts"] for r in rows),
            "paper_better": sum(1 for v in closed if v > 0), "paper_worse": sum(1 for v in closed if v < 0),
            "paper_minus_actual_usd": round(sum(closed), 2) if closed else None, "rows": rows[:RECENT]}
