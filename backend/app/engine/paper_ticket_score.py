"""The paper order ticket's scorecard, for /proof (docs/copilot-lab.md § Paper, the ticket's rules).

The plan is to judge the ticket (a size cap, an exit before the buy, an exit that sells by itself) after about
``TARGET`` closed trades. This folds the paper book's own events and reads nothing else but the stock's close on an
expiration day; it writes nothing.

- **Which trades.** Every live paper position bought under the ticket's rules (``ticket`` in its fill), across every
  run, so a reset never hides or restarts the count. Shares, spreads, replay and buys made while the rules were off are
  out. A position counts once it is fully closed; one still open when its run was reset is counted apart, and so is one
  past its expiration that the paper desk has not settled yet (only opening it settles).
- **After costs.** Fills already buy at the ask and sell at the bid. ``scanner_rules.COMMISSION_PER_SIDE`` a contract
  comes off each buy and each sale (none at expiry), as the other paper records charge it.
- **Luck.** From ``TARGET`` trades on, the average is called up or down only when it is ``Z`` standard errors from zero,
  clustered by entry day over at least ``MIN_DAYS`` of them; otherwise it is not clear yet.
- **Did the exit fire when due.** An option-price exit is due after the last live quote that did not sell it (above it,
  or too wide or bidless to sell on; or the last minute the first-hour hold still applied), the session's open or the buy, whichever is latest; a stock-price one once the bar that
  touched it completed. Sold within ``LATE_SECONDS`` is on time. When a restart lost the last quote seen, a sale not
  otherwise shown to be on time is unmeasured, and so is his own sale on a quote the exit would have sold on: how long it
  had been due is not recorded. Waiting for a live quote counts as late. Missed: the option settled at or under an exit that never sold, or he sold
  it himself more than ``LATE_SECONDS`` after a touch.
- **How far the fill landed.** An option-price exit: the bid it sold at against the exit price. A stock-price stop: the
  stock at the sale against the stop (what that cost in the option is not known).
- **Against holding.** For each exit or stop that sold, once the contract has expired: what it fetched after its
  commission, less what the same contracts were worth at expiration. Holding to the end is a fixed yardstick, not what
  he would have done.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
import json
import logging
from math import sqrt
from statistics import median

from sqlmodel import Session, col, select

from app.engine import paper_book as pb
from app.engine import scanner_rules as rules
from app.models import PaperEvent, PaperRun

log = logging.getLogger(__name__)

TARGET = 30
Z = 2.0
MIN_DAYS = 5
LATE_SECONDS = 180  # the book looks once a minute; past this the sale was late
RECENT = 5
CLOSE_READS = 8  # expiration closes looked up in one read of the page; the rest wait for the next
_closes: dict[tuple[str, str], float] = {}  # a past expiration's close never changes


def _net(position: dict) -> float:
    sides = position["quantity"] + sum(e["quantity"] for e in position["exits"] if e["kind"] == "close")
    return round(position["realized"] - rules.COMMISSION_PER_SIDE * sides, 2)


def _error(nets: list[float], days: list[date]) -> float | None:
    """The mean's standard error, clustered by entry day; None under ``MIN_DAYS`` days."""
    groups: dict[date, float] = defaultdict(float)
    mean = sum(nets) / len(nets)
    for net, day in zip(nets, days, strict=True):
        groups[day] += net - mean
    if len(groups) < MIN_DAYS:
        return None
    return sqrt(sum(v * v for v in groups.values()) * len(groups) / (len(groups) - 1)) / len(nets)


def _waiting_trigger(events: list[PaperEvent], position: dict, switch: dict | None) -> dict | None:
    """The touch that should have sold this position: from its switch as it stands and its newest levels."""
    if not switch or not switch["on"]:
        return None
    for event in events:
        if event.kind == "trigger" and str(event.position_id) == position["id"]:
            found = json.loads(event.data_json)
            if found["auto_id"] == switch["id"] and found.get("levels_id") == position.get("levels_id"):
                return found
    return None


def _delay(position: dict, sale: dict) -> float | None:
    """Seconds from when the automatic exit was due to its sale; None when that is not known."""
    if sale["auto"] != "exit":
        return max(0.0, sale["at"] - sale["condition_at"])
    seen = sale.get("not_due_at")
    since = max(position["opened_at"], sale.get("session_open") or 0.0, seen or 0.0)
    delay = max(0.0, sale["at"] - since)
    return delay if seen is not None or delay <= LATE_SECONDS else None


def _missed(position: dict, trigger: dict | None) -> bool:
    last = position["exits"][-1]
    if position["status"] != "expired":
        return trigger is not None and last["at"] - trigger["condition_at"] > LATE_SECONDS
    exit_price, stop, close = position.get("exit_price"), position.get("stop"), last["stock"]
    if trigger is not None or (exit_price is not None and last["per_share"] <= exit_price + pb.EPS):
        return True
    return pb._stop_is_the_exit(position) and (close <= stop if position["bias"] == "long" else close >= stop)


def _sold_first_when_due(position: dict) -> bool:
    """He sold it himself on a quote its option-price exit would have sold on, outside the first-hour hold."""
    last = position["exits"][-1]
    if position["status"] == "expired" or position.get("exit_price") is None:
        return False
    last_hour = last["at"] >= pb._close_moment(date.fromisoformat(position["expiry"])) - 3600  # the hold is off then
    if position.get("exit_after_hour") and not last_hour and last["at"] - position["opened_at"] < 3600:
        return False
    leg = next(iter(last["legs_filled"].values()))
    return pb._price_exit_due(leg["bid"], leg["ask"], position["exit_price"])


def _ending(position: dict) -> str:
    if position["status"] == "expired":
        return "expired"
    return {"exit": "exit", "stop": "stop", "target": "target"}.get(position["exits"][-1].get("auto"), "you")


def _past(position: dict, sale: dict) -> float | None:
    """How far past the exit the sale landed, percent of the exit: positive is worse for him."""
    reference = sale["reference"]
    if sale["auto"] == "exit":
        return (reference - sale["per_share"]) / reference * 100
    if sale.get("stock") is None:
        return None
    return (reference - sale["stock"]) / reference * 100 * (1 if position["bias"] == "long" else -1)


def _expiry_close(symbol: str, expiry: str, now: float, reads: list[int]) -> float | None:
    key = (symbol, expiry)
    if key not in _closes and reads[0] > 0:
        reads[0] -= 1
        try:
            found = pb._close_for(symbol, date.fromisoformat(expiry), now)
        except Exception as exc:  # noqa: BLE001 -- the next read of the page tries again
            log.warning("paper ticket score: no close for %s %s: %s", symbol, expiry, type(exc).__name__)
            found = None
        if found is not None:
            _closes[key] = found
    return _closes.get(key)


def _against_holding(sold: list[tuple[dict, dict]], now: float) -> dict:
    out = {"compared": 0, "better": 0, "worse": 0, "usd": None, "not_expired": 0, "no_close": 0}
    total, reads = 0.0, [CLOSE_READS]
    for position, sale in sold:
        if now < pb._close_moment(date.fromisoformat(position["expiry"])) + pb.SETTLE_AFTER_SECONDS:
            out["not_expired"] += 1
            continue
        close = _expiry_close(position["symbol"], position["expiry"], now, reads)
        if close is None:
            out["no_close"] += 1
            continue
        held = pb.intrinsic(position["option_type"], position["legs"][0]["strike"], close) * position["multiplier"] * sale["quantity"]
        saved = round(sale["cash"] - rules.COMMISSION_PER_SIDE * sale["quantity"] - held, 2)
        total += saved
        out["compared"] += 1
        out["better"] += saved > 0
        out["worse"] += saved < 0
    if out["compared"]:
        out["usd"] = round(total, 2)
    return out


def _spread_of(values: list[float]) -> dict:
    return {"n": len(values), "median_pct": round(median(values), 1) if values else None,
            "worst_pct": round(max(values), 1) if values else None}


def summary(db: Session, now: float) -> dict:
    runs = db.exec(select(PaperRun).where(PaperRun.kind == "live").order_by(col(PaperRun.started_at), col(PaperRun.id))).all()
    current = pb.current_run(db)
    closed: list[tuple[dict, dict | None]] = []  # a finished position and the touch that should have sold it, if any
    still_open = left_open = unsettled = 0
    for run in runs:
        events = pb._events(db, run)
        switches = pb.switches(events)
        for position in pb.fold(events):
            if not position.get("ticket"):
                continue
            if position["status"] == "open":
                if run.id != current.id:
                    left_open += 1
                elif now >= pb._close_moment(date.fromisoformat(position["expiry"])) + pb.SETTLE_AFTER_SECONDS:
                    unsettled += 1
                else:
                    still_open += 1
                continue
            closed.append((position, _waiting_trigger(events, position, switches.get(position["id"]))))
    closed.sort(key=lambda found: found[0]["closed_at"])

    nets = [_net(p) for p, _ in closed]
    average = sum(nets) / len(nets) if nets else None
    error = _error(nets, [pb._ny_day(p["opened_at"]) for p, _ in closed]) if nets else None
    if len(nets) < TARGET:
        verdict = "too_few"
    elif error is None or abs(average) <= Z * error:
        verdict = "not_clear"
    else:
        verdict = "up" if average > 0 else "down"

    endings = {k: {"trades": 0, "net": 0.0} for k in ("exit", "stop", "target", "you", "expired")}
    timing = {"on_time": 0, "late": 0, "unmeasured": 0, "missed": 0, "slowest_seconds": None}
    price_past, stock_past, price_usd, protective, rows = [], [], 0.0, [], []
    for (position, trigger), net in zip(closed, nets, strict=True):
        ending = _ending(position)
        endings[ending]["trades"] += 1
        endings[ending]["net"] = round(endings[ending]["net"] + net, 2)
        sale = position["exits"][-1]
        state = past = None
        if sale.get("auto"):
            delay = _delay(position, sale)
            state = "unmeasured" if delay is None else "on_time" if delay <= LATE_SECONDS else "late"
            if delay is not None:
                timing["slowest_seconds"] = max(timing["slowest_seconds"] or 0, round(delay))
            if ending != "target":
                protective.append((position, sale))
                past = _past(position, sale)
            if past is not None:
                (price_past if ending == "exit" else stock_past).append(past)
            if ending == "exit":
                price_usd += (sale["per_share"] - sale["reference"]) * position["multiplier"] * sale["quantity"]
        elif _missed(position, trigger):
            state = "missed"
        elif _sold_first_when_due(position):
            state = "unmeasured"
        if state is not None:
            timing[state] += 1
        rows.append({"label": position["label"], "closed_at": position["closed_at"], "net": net, "ending": ending, "timing": state,
                     "past_pct": None if past is None else round(past, 1)})
    return {
        "enabled": pb.ticket_rules_on(), "target": TARGET, "commission": rules.COMMISSION_PER_SIDE, "late_seconds": LATE_SECONDS,
        "closed": len(nets), "open": still_open, "left_open": left_open, "unsettled": unsettled, "verdict": verdict,
        "net": round(sum(nets), 2) if nets else None, "average": None if average is None else round(average, 2),
        "error": None if error is None else round(error, 2), "wins": sum(1 for n in nets if n > 0),
        "endings": endings, "timing": timing,
        "price_exits": {**_spread_of(price_past), "usd": round(price_usd, 2) if price_past else None},
        "stock_stops": _spread_of(stock_past), "holding": _against_holding(protective, now),
        "recent": rows[:-RECENT - 1:-1]}
