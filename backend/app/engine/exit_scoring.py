"""FIFO settlement of the contracts a cut or alert actually saw. Fill times are New York wall time."""
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.engine.fill_interrupts import _order

EPS = 1e-9


@dataclass
class ExitWindow:
    held: float
    exits: list[tuple[dict, float]]
    state: str | None = None

    @property
    def rolled(self) -> float:
        return sum(q for f, q in self.exits if is_roll(f))

    @property
    def left(self) -> float:
        return self.held - sum(q for _, q in self.exits)

    @property
    def proceeds(self) -> float:
        return sum(f["price"] * q for f, q in self.exits if not is_roll(f))

    def acted(self, start: datetime, minutes: int) -> bool:
        minute = start.replace(second=0, microsecond=0)
        for f, _ in self.exits:
            stamp = f["executed_at"]
            since = start if stamp.second or stamp.microsecond else minute
            if since <= stamp <= since + timedelta(minutes=minutes):
                return True
        return False


def is_roll(fill: dict) -> bool:
    return str(fill.get("key") or "").startswith("roll:")


def fifo_exits(fills: list[dict], skip: float, held: float) -> ExitWindow:
    """Skip the quantity already closed, then take at most the observed holding (including derived closes)."""
    remaining = held
    exits = []
    for f in sorted((f for f in fills if f["role"] == "exit"), key=_order):
        skipped = min(skip, f["contracts"])
        skip -= skipped
        used = min(f["contracts"] - skipped, remaining)
        if used > EPS:
            exits.append((f, used))
            remaining -= used
        if remaining <= EPS:
            break
    return ExitWindow(held, exits)


def observed_exits(fills: list[dict], at: datetime, held: float, *, sold_before: float | None = None,
                   delivered: datetime | None = None) -> ExitWindow:
    """Reconcile the snapshot against timed fills. Minute-stamped exits at detection may already be in held.
    Paper observations also record cumulative sales, so both sides of their snapshot can be checked."""
    minute = at.replace(second=0, microsecond=0)
    entries = [f for f in fills if f["role"] == "entry" and f["executed_at"] <= at]
    bought = sum(f["contracts"] for f in entries)
    sales = [f for f in fills if f["role"] == "exit" and f["executed_at"] <= at]
    sold = sum(f["contracts"] for f in sales)
    if sold_before is not None:
        if abs(sold - sold_before) > EPS or abs(bought - sold - held) > EPS:
            return ExitWindow(held, [], "not_measured")
        skip = sold_before
    else:
        # An email stamped with just this minute may have been on either side of the snapshot. When both an
        # add and a trim have that stamp, the net holding alone may not identify which lots were still open.
        known_buys = sum(f["contracts"] for f in entries if f["executed_at"] != minute)
        known_sales = sum(f["contracts"] for f in sales if f["executed_at"] != minute)
        least = max(known_sales, known_buys - held)
        most = min(sold, bought - held)
        if abs(least - most) > EPS:
            return ExitWindow(held, [], "not_measured")
        skip = least
    window = fifo_exits(fills, skip, held)
    # A precise pre-ping sale cannot sit beyond the skipped FIFO prefix, even if the totals could match.
    if any(minute < f["executed_at"] <= at for f, _ in window.exits):
        return ExitWindow(held, [], "not_measured")
    if delivered is None or delivered <= at:
        return window
    receipt_minute = delivered.replace(second=0, microsecond=0)
    for f, qty in window.exits:
        stamp = f["executed_at"]
        if stamp == receipt_minute:
            return ExitWindow(held, [], "same_minute")
        if stamp >= delivered:
            break
        held -= qty
        skip += qty
    if held <= EPS:
        return ExitWindow(0, [], "already_closed")
    return fifo_exits(fills, skip, held)
