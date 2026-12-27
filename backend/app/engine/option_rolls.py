"""Turn a Robinhood two-leg order into the two fills the journal needs.

The email gives the quantity and the net debit, never the contracts or a price for
each leg. The contracts come from the book: the open contract rolled out of, and a
later sale of a contract that was never opened. The split between legs cannot be
known and does not change the total, so the old leg closes at its FIFO cost ($0)
and the new leg opens at that cost plus the debit. ``roll:`` fills are therefore
derived, not broker prices. Anything short of exactly one match stays unresolved.
"""

import uuid
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from sqlmodel import Session, select

from app.models import FILL_LIGHT, Fill, OptionRollOrder

_OPENS = {"buy_to_open", "sell_to_open"}
_PRICE = Decimal("0.000001")
_MAX_SALE_DAYS = 30  # a sale later than this is no evidence about this order


def _derived_id(roll: OptionRollOrder, leg: str) -> str:
    return f"roll:{roll.raw_email_id}:{leg}"


@dataclass(frozen=True)
class _Match:
    account_id: object
    option_type: str
    old: tuple
    new: tuple
    cost: Decimal


def _key(fill: Fill) -> tuple:
    return fill.account_id, fill.option_type, Decimal(str(fill.strike)), fill.expiration


def _order(fill: Fill) -> tuple:
    return fill.executed_at, 0 if fill.side in _OPENS else 1, str(fill.id)


def _open_lots(fills: list[Fill]) -> dict[tuple, deque]:
    """Long lots still open after ``fills``, oldest first: [contracts, price]."""
    lots: dict[tuple, deque] = defaultdict(deque)
    for fill in fills:
        key, remaining = _key(fill), Decimal(str(fill.contracts))
        if fill.side == "buy_to_open":
            lots[key].append([remaining, Decimal(str(fill.price))])
        elif fill.side == "sell_to_close":
            while remaining > 0 and lots[key]:
                used = min(lots[key][0][0], remaining)
                lots[key][0][0] -= used
                remaining -= used
                if not lots[key][0][0]:
                    lots[key].popleft()
    return lots


def _still_held(key: tuple, quantity: Decimal, lots: deque, fills: list[Fill], at) -> bool:
    """The contract can have been rolled only if later real sales leave the rolled quantity unsold."""
    held = sum(r[0] for r in lots)
    for fill in fills:
        if _key(fill) != key or fill.executed_at <= at:
            continue
        if fill.side in _OPENS:
            break
        held -= Decimal(str(fill.contracts))
    return held >= quantity


def _new_leg_sold_at(key: tuple, quantity: Decimal, fills: list[Fill], at):
    """When a never-opened contract's sales first add up to exactly the quantity, with no buy before that; else None."""
    sold = Decimal(0)
    for fill in fills:
        if _key(fill) != key:
            continue
        if fill.executed_at < at or fill.side != "sell_to_close":
            return None
        sold += Decimal(str(fill.contracts))
        if sold >= quantity:
            return fill.executed_at if sold == quantity else None
    return None


def _match(roll: OptionRollOrder, fills: list[Fill], next_roll_at, known: tuple | None = None) -> _Match | None:
    """``next_roll_at``: the ticker's next two-leg order. One before the new leg is fully sold could be a chain, so no match.
    ``known``: the old and new contract of an earlier match, which other possible ones do not make ambiguous."""
    quantity = Decimal(str(roll.contracts))
    at = roll.executed_at
    lots = _open_lots([f for f in fills if f.executed_at <= at])
    shorted = {_key(f) for f in fills if f.side == "sell_to_open"}
    old = [k for k, rows in lots.items() if k not in shorted and k[3] >= at.date() and _still_held(k, quantity, rows, fills, at)]
    first_fill: dict[tuple, Fill] = {}
    for fill in fills:
        first_fill.setdefault(_key(fill), fill)
    # Every sale of something never opened is a candidate, even a part sale that cannot qualify yet: it could be the real leg.
    # One first sold after the next order belongs to that order, so resolving together matches resolving one at a time.
    new = [k for k, f in first_fill.items() if f.executed_at >= at and f.side == "sell_to_close"
           and (next_roll_at is None or f.executed_at < next_roll_at)]
    pairs = [(o, n) for o in old for n in new if o != n and o[:2] == n[:2] and known in (None, (o, n))]
    if len(pairs) != 1:
        return None
    from_key, to_key = pairs[0]
    sold_at = _new_leg_sold_at(to_key, quantity, fills, at)
    if sold_at is None or (next_roll_at is not None and sold_at >= next_roll_at) or (sold_at - at).days > _MAX_SALE_DAYS:
        return None
    return _Match(from_key[0], from_key[1], from_key, to_key, _cost(lots[from_key], quantity))


def _cost(lots: deque, quantity: Decimal) -> Decimal:
    """Per contract, of the oldest ``quantity`` held."""
    remaining, cost = quantity, Decimal(0)
    for contracts, price in lots:
        used = min(contracts, remaining)
        cost += used * price
        remaining -= used
        if not remaining:
            break
    return cost / quantity


def _is_resolved(roll: OptionRollOrder, known: set[str]) -> bool:
    return _derived_id(roll, "open") in known


def _ticker_fills(session: Session, ticker: str) -> list[Fill]:
    return sorted(session.exec(select(Fill).options(*FILL_LIGHT).where(
        Fill.ticker == ticker, Fill.instrument_type == "option", Fill.option_type.is_not(None),
        Fill.strike.is_not(None), Fill.expiration.is_not(None))).all(), key=_order)


def _legs(roll: OptionRollOrder, found: _Match, ids: dict[str, uuid.UUID]) -> list[Fill]:
    net = Decimal(str(roll.net_per_contract))
    legs = (("close", "sell_to_close", found.old, found.cost),
            ("open", "buy_to_open", found.new, found.cost + net))
    return [Fill(id=ids.get(_derived_id(roll, leg)) or uuid.uuid4(), account_id=found.account_id, ticker=roll.ticker,
                 instrument_type="option", side=side, contracts=roll.contracts,
                 price=price.quantize(_PRICE, rounding=ROUND_HALF_UP), executed_at=roll.executed_at,
                 raw_email_id=_derived_id(roll, leg), option_type=found.option_type, strike=key[2], expiration=key[3],
                 email_subject="Derived from a two-leg roll email") for leg, side, key, price in legs]


def _terms(leg: Fill) -> tuple:
    return (leg.ticker, leg.instrument_type, leg.side, Decimal(str(leg.contracts)), Decimal(str(leg.price)), leg.executed_at,
            *(_key(leg) if leg.strike is not None else ()))  # a leg can have been edited into a stock fill


def resync_rolls(session: Session, delete_fills: Callable[[list[uuid.UUID]], None]) -> None:
    """After a resync changed the fills: match every roll again, oldest first, as a fresh import would.

    Each sees the book without the legs of later rolls, which follow from it. When the whole book no longer gives
    exactly one match, a roll keeps the contracts it had if they are still a possible one, so an unrelated later fill
    does not undo it. Legs keep their ids: a trade's id is its first entry fill's, and carries its review and tags."""
    rolls = session.exec(select(OptionRollOrder).order_by(OptionRollOrder.executed_at)).all()
    pending = {_derived_id(roll, leg) for roll in rolls for leg in ("close", "open")}
    blocked: set[str] = set()
    for index, roll in enumerate(rolls):
        names = [_derived_id(roll, leg) for leg in ("close", "open")]
        had = {f.raw_email_id: f for f in session.exec(select(Fill).options(*FILL_LIGHT).where(Fill.raw_email_id.in_(names))).all()}
        fills = [f for f in _ticker_fills(session, roll.ticker) if f.raw_email_id not in pending]
        pending -= set(names)
        next_roll_at = next((r.executed_at for r in rolls[index + 1:] if r.ticker == roll.ticker), None)
        found = None
        if not roll.credit_mentioned and roll.ticker not in blocked:
            found = _match(roll, fills, next_roll_at)
        if found is None and len(had) == 2 and all(f.strike is not None for f in had.values()):
            found = _match(roll, fills, next_roll_at, known=tuple(_key(had[name]) for name in names))
        if found is None:
            blocked.add(roll.ticker)
        legs = _legs(roll, found, {name: leg.id for name, leg in had.items()}) if found else []
        if [_terms(leg) for leg in legs] != [_terms(had[name]) for name in names if name in had]:
            delete_fills([leg.id for leg in had.values()])
            session.add_all(legs)
            session.flush()


def resolve_rolls(session: Session) -> int:
    """Add the derived fills for each roll that now has exactly one match, oldest first. Never edits a fill.

    One that turns up after a later roll on its ticker was resolved waits for a resync: that later roll was matched and
    priced without it."""
    rolls = session.exec(select(OptionRollOrder).order_by(OptionRollOrder.executed_at)).all()
    known = set(session.exec(select(Fill.raw_email_id).where(Fill.raw_email_id.like("roll:%"))).all())
    added = 0
    blocked: set[str] = set()  # an unresolved order may have moved contracts, so nothing later on that ticker can be trusted
    for index, roll in enumerate(rolls):
        if _is_resolved(roll, known):
            continue
        if roll.credit_mentioned or roll.ticker in blocked or any(
                later.ticker == roll.ticker and _is_resolved(later, known) for later in rolls[index + 1:]):
            blocked.add(roll.ticker)
            continue
        fills = _ticker_fills(session, roll.ticker)
        next_roll_at = next((r.executed_at for r in rolls[index + 1:] if r.ticker == roll.ticker), None)
        found = _match(roll, fills, next_roll_at)
        if found is None:
            blocked.add(roll.ticker)
            continue
        session.add_all(_legs(roll, found, {}))
        session.flush()
        known.add(_derived_id(roll, "open"))
        added += 1
    return added


def unresolved_rolls(session: Session) -> list[OptionRollOrder]:
    known = set(session.exec(select(Fill.raw_email_id).where(Fill.raw_email_id.like("roll:%"))).all())
    return [r for r in session.exec(select(OptionRollOrder).order_by(OptionRollOrder.executed_at)).all()
            if not _is_resolved(r, known)]
