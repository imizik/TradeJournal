"""Position pings from a provisional Robinhood fill: the cut line, the cut-line cross and the no-exit check, a minute
after the buy instead of after the fill email.

Robinhood's fill email lands 1 to 15 minutes after the trade, and every position ping waits on it: a position is not in
the journal until its email is. The order history (``robinhood_fills``) already sees the execution within about a
minute and keeps it as a provisional fact that never becomes a fill. This module reads those provisional buys and says
three of the owner's own rules early, for a long option's **first** buy that the journal does not hold yet:

- ``cut_line``: the at-entry cut-line ping (``fill_interrupts.cut_line`` and ``cut_lines``: 30% under the buy, for an
  option with 3 calendar days or less to expiry), when ``FILL_INTERRUPTS_ENABLED`` and ``CUT_LINE_PINGS`` are on. With
  ``SIZE_GUARD_ENABLED`` a buy over the cap on the next trading day's expiry (``fill_interrupts.next_day_size``) leads and
  titles it (``cut_details["size"]``), so the email path records the size guard as said too (Dec 14, 2026).
  A late same-day buy still held in regular hours names its original buy minute.
- ``cut_cross``: a usable midpoint, dated last trade or minute-bar low at or under that line, when
  ``POSITION_ALERTS_ENABLED`` and ``POSITION_CUT_LINE_ALERTS`` are on.
- ``no_exit``: no working ``sell_to_close`` for the contract ``position_alerts.NO_EXIT_MINUTES`` after the buy, from
  the same order read and with the same rules, when ``POSITION_ALERTS_ENABLED`` and ``POSITION_NO_EXIT_ALERTS`` are on.

Nothing is written to fills, trades, FIFO or P&L: the email stays the record. Each ping is decided once through the
notification policy (``sender`` ``provisional_fills``, ``source_id`` ``<order id>:<kind>``, ``new_only``: at most once,
never resent) and anchored to ``<account id>:rh-order:<order id>`` until the email arrives.

**When the email arrives** the regular senders judge the journal position as before. Right before they would write the
same ping (``fill_interrupts`` the cut line, ``position_alerts`` the cross and the no-exit check), ``adopt`` looks for
this module's delivered ping of that kind for the same account and contract whose order's first execution is within
``robinhood_fills.WINDOW`` (5 minutes) of the position's first entry fill, the order history's own pairing rule. When
it finds one, the regular row is written as already sent at that ping's delivery time (no second message), and the ping
is re-anchored to the journal position, so the quiet window, the scorecards, the leak bill and the follow-through
judging see one ping on one position. A ping already adopted by one position is never taken by another (a close and
reopen minutes apart). ``reanchor`` (each pass here and in ``position_alerts``) also moves a delivered ping to its
journal position once the email is in, even when the regular sender never fires that ping. A provisional ping the policy held, or whose send failed, is not adopted: the
regular sender sends its own.

What it skips: an order whose email is in (the order history pairs it ``matched``, or the journal holds a fill in that
contract and account from the buy's time on), an add (the journal holds an open position in the contract), a two-leg
order, a buy already sold on Robinhood, and an old buy outside the current session. The cut senders check the provisional claim across concurrent imports. An email that also fires a pattern line sends the pattern separately. The leak bill can read the original cut-line receipt. Webull is not read.

Off unless ``PROVISIONAL_FILL_ALERTS=true``. It needs the order history running (``ROBINHOOD_FILLS_ENABLED`` ``shadow``
or ``true``, and the read feed signed in); without a current read it does nothing. Runs on the level alert monitor's
loop at most every ``RUN_SECONDS``, regular session only. Nothing here places, changes or suggests an order.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
import logging
import os
import time
from types import SimpleNamespace
from typing import Callable
import uuid

from sqlalchemy import and_, or_, update
from sqlmodel import Session, select

from app.engine import cut_coverage, fill_interrupts, notification_policy, phone, position_alerts
from app.engine.chart_journal import contract_label
from app.engine.chart_math import ET, session_windows
from app.engine.occ import occ_symbol
from app.models import Account, Fill, PhonePing, PositionAlert, PositionWatch, CutUnpricedInterval, RobinhoodExecution, RobinhoodReconciliation, Trade, TradeFill

log = logging.getLogger(__name__)

SENDER = "provisional_fills"
PREFIX = "rh-order:"
RUN_SECONDS = 30
MAX_AGE = timedelta(minutes=30)  # robinhood_fills.EMAIL_GRACE: past it the order is "Robinhood only", not waiting
MATCH = timedelta(minutes=5)  # robinhood_fills.WINDOW: the email's minute against the order's executions
KINDS = ("cut_line", "cut_cross", "no_exit")
NOTE = "Seen on Robinhood; the fill email is not in yet."
WAIT_RECEIPT = "Waiting for the provisional send to finish."
EARLY = "Sent {at} from Robinhood's order history, before the fill email arrived, so it was not sent again."


def enabled() -> bool:
    return os.environ.get("PROVISIONAL_FILL_ALERTS", "").lower() == "true"


@dataclass
class Buy:
    """A long option's first buy the order history shows and the journal does not hold yet."""
    account: Account
    order_id: str
    ticker: str
    option_type: str
    strike: float
    expiration: date
    contracts: float  # still held on Robinhood: bought less any sale since
    price: float  # the first buy's dollars per contract, the journal's convention: the cut line's base
    opened_at: datetime  # New York wall clock, the buy that opened this position
    avg_cost: float = 0.0  # what is still held, first in first out, dollars per contract: the P&L's base

    order_filled_at: datetime | None = None  # last execution, the original no-exit timer

    @property
    def contract(self) -> str:
        return contract_label(self.ticker, "option", self.option_type, self.strike, self.expiration)

    @property
    def occ(self) -> str:
        return occ_symbol(self.ticker, self.expiration, self.option_type, self.strike)

    @property
    def anchor(self) -> str:
        return notification_policy.anchor(self.account.id, PREFIX + self.order_id)

    @property
    def fill(self) -> dict:
        """The buy as ``fill_interrupts``' rules read a fill."""
        return {"side": "buy_to_open", "price": self.price, "contracts": self.contracts, "executed_at": self.opened_at,
                "instrument_type": "option", "expiration": self.expiration}


def _key(ticker, option_type, strike, expiration) -> tuple:
    return (str(ticker).upper(), option_type, round(float(strike), 3), str(expiration)[:10])


def _wall(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, ET).replace(tzinfo=None)


def buys(db: Session, lines: list[dict], now: float) -> list[Buy]:
    """The provisional first buys among the order history's filled lines (``robinhood_fills.Poller.filled``)."""
    today = datetime.fromtimestamp(now, ET).date()
    accounts = {a.last4: a for a in db.exec(select(Account)).all() if (a.broker or "robinhood") == "robinhood"}
    events: dict[tuple, list[dict]] = {}
    for o in lines:
        if o.get("instrument") != "option" or not o.get("filled") or o.get("filled_at") is None:
            continue
        if _wall(o["filled_at"]).date() != today or o.get("last4") not in accounts:
            continue
        # A roll's legs still buy and sell the contract; a position a roll opened is never a provisional entry here.
        if o["action"] in ("sell_to_close", "buy_to_open"):
            events.setdefault((o["last4"], *_key(o["symbol"], o["option_type"], o["strike"], o["expiry"])), []).append(o)
    ids = [o["order_id"] for rows in events.values() for o in rows]
    execs: dict[str, list[RobinhoodExecution]] = {}
    for x in db.exec(select(RobinhoodExecution).where(RobinhoodExecution.order_id.in_(ids))).all() if ids else []:
        execs.setdefault(x.order_id, []).append(x)
    out = []
    for rows in events.values():
        # Today's round trips on Robinhood, execution by execution (an order can fill on both sides of a sale): the
        # held position starts at the first buy after it was last flat.
        steps = []
        for o in rows:
            key = _key(o["symbol"], o["option_type"], o["strike"], o["expiry"])
            mine = [x for x in execs.get(o["order_id"], []) if x.side == o["action"] and x.strike is not None
                    and _key(x.ticker, x.option_type, x.strike, x.expiration) == key]  # this leg's executions only
            if mine:
                steps += [(x.executed_at.replace(tzinfo=ET).timestamp(), float(x.contracts), float(x.price), o) for x in mine]
            else:  # not recorded yet: the order line's totals
                steps.append((o["filled_at"], float(o["filled"]), float(o["avg"] or 0) * 100, o))
        lots: list[list[float]] = []  # [contracts, dollars per contract], first in first out
        start = None
        opened = None
        for executed, qty, price, o in sorted(steps, key=lambda e: (e[0], e[3]["action"] != "buy_to_open")):
            if o["action"] == "buy_to_open":
                if not lots:
                    start, opened = o, executed
                lots.append([qty, price])
                continue
            left = qty
            while lots and left > 1e-9:
                take = min(left, lots[0][0])
                lots[0][0] -= take
                left -= take
                if lots[0][0] <= 1e-9:
                    lots.pop(0)
        net = sum(q for q, _ in lots)
        if (net <= 1e-9 or start is None or start.get("pairing") not in (None, "provisional") or start.get("legs", 1) != 1
                or start.get("avg") is None):
            continue  # flat on Robinhood, or the held position's first buy is already paired with its email, or a roll
        if now - start["filled_at"] > MAX_AGE.total_seconds() and not (fill_interrupts.cut_line_enabled() or position_alerts.cut_cross_enabled()):
            continue
        o = start
        account = accounts[o["last4"]]
        buy = Buy(account, o["order_id"], o["symbol"].upper(), o["option_type"], float(o["strike"]),
                  date.fromisoformat(o["expiry"][:10]), net, round(float(o["avg"]) * 100, 4), _wall(opened),
                  round(sum(q * p for q, p in lots) / net, 4), _wall(o["filled_at"]))
        if not _in_journal(db, buy):
            out.append(buy)
    return out


def _in_journal(db: Session, buy: Buy) -> bool:
    """The journal holds this contract in this account as an open position (the buy is an add, or its email is in), or
    holds this order's own fill (``order_fill``)."""
    same = (Trade.account_id == buy.account.id, Trade.ticker == buy.ticker, Trade.instrument_type == "option",
            Trade.option_type == buy.option_type, Trade.expiration == buy.expiration)
    trades = db.exec(select(Trade.strike).where(*same, Trade.status == "open")).all()
    if any(abs(float(s) - buy.strike) < 1e-6 for s in trades if s is not None):
        return True
    return order_fill(db, buy.order_id, buy.account) is not None


def _span(execs) -> tuple[datetime, datetime]:
    return min(x.executed_at for x in execs), max(x.executed_at for x in execs)


def _gap(span: tuple[datetime, datetime], at: datetime) -> timedelta:
    return max(span[0] - at, at - span[1], timedelta(0))


def order_fill(db: Session, order_id: str, account: Account) -> Fill | None:
    """The journal's entry fill for this Robinhood buy order, or None while its email is not in. The order history's own
    pairing when it has made one; else a ``buy_to_open`` fill in the account and contract within ``MATCH`` of the
    order's executions that no other order has paired, and that is not closer to another buy order of the same contract
    (a close and reopen minutes apart is two orders and two emails)."""
    execs = db.exec(select(RobinhoodExecution).where(RobinhoodExecution.order_id == order_id)).all()
    if not execs:
        return None
    e = execs[0]
    if e.account_last4 != account.last4 or e.strike is None:
        return None
    paired = {r.order_id: r.fill_id for r in db.exec(select(RobinhoodReconciliation).where(
        RobinhoodReconciliation.outcome == "matched", RobinhoodReconciliation.fill_id.is_not(None),
        RobinhoodReconciliation.ticker == e.ticker, RobinhoodReconciliation.account_last4 == account.last4)).all()}
    if order_id in paired:
        return db.get(Fill, paired[order_id])
    taken = set(paired.values())
    want = _key(e.ticker, e.option_type, e.strike, e.expiration)
    span = _span(execs)
    others: dict[str, list] = {}
    for x in db.exec(select(RobinhoodExecution).where(
            RobinhoodExecution.account_last4 == account.last4, RobinhoodExecution.ticker == e.ticker,
            RobinhoodExecution.side == "buy_to_open", RobinhoodExecution.order_id != order_id,
            RobinhoodExecution.executed_at >= span[0] - 2 * MATCH, RobinhoodExecution.executed_at <= span[1] + 2 * MATCH)).all():
        if x.strike is not None and _key(x.ticker, x.option_type, x.strike, x.expiration) == want:
            others.setdefault(x.order_id, []).append(x)
    best = None
    for f in db.exec(select(Fill).where(Fill.account_id == account.id, Fill.ticker == e.ticker, Fill.instrument_type == "option",
                                        Fill.side == "buy_to_open", Fill.executed_at >= span[0] - MATCH,
                                        Fill.executed_at <= span[1] + MATCH)).all():
        if f.id in taken or f.strike is None or _key(f.ticker, f.option_type, f.strike, f.expiration) != want:
            continue
        gap = _gap(span, f.executed_at)
        if any(_gap(_span(o), f.executed_at) < gap for o in others.values()):
            continue  # nearer another buy of the same contract: that order's email
        if best is None or gap < _gap(span, best.executed_at):
            best = f
    return best


def _regular(calendar, day: date):
    hours = calendar.hours(day) if calendar is not None else None
    return next((w for w in session_windows(day, hours) if w[0] == "regular"), None)


def _read_filled(now: float) -> list[dict] | None:
    try:
        from app.engine import robinhood_fills
        return robinhood_fills.poller.filled(now, whole=True)  # holdings need every order of the window
    except Exception:  # noqa: BLE001 - no read means nothing provisional to say
        log.info("Provisional fill pings: order history unreadable", exc_info=True)
        return None


class ProvisionalAlerts:
    def __init__(self, engine, calendar=None, *, clock: Callable[[], float] = time.time, filled=None, orders=None,
                 quotes=None, send=None):
        self.engine = engine
        self.calendar = calendar
        self.clock = clock
        self.filled = filled or _read_filled  # the order history's filled lines, from the pass in memory
        self.orders = orders or position_alerts.read_working_orders  # its working orders, for the no-exit check
        self.quotes = quotes  # Tradier, for the cut-line cross (position_alerts' own reader when None)
        self.send = send or phone.send
        self._last_run = 0.0

    def run(self) -> None:
        """One pass; never raises (a failed pass waits for the next)."""
        try:
            self._run()
        except Exception:  # noqa: BLE001 - an early ping never takes the monitor down
            log.warning("Provisional fill pings pass failed", exc_info=True)

    def _run(self) -> None:
        now = self.clock()
        if now - self._last_run < RUN_SECONDS:
            return
        self._last_run = now
        moment = datetime.fromtimestamp(now, ET)
        today, minute = moment.date(), moment.hour * 60 + moment.minute
        regular = _regular(self.calendar, today)
        if regular is None or not regular[1] <= minute < regular[2]:
            return
        cut_ping, cross, no_exit = (fill_interrupts.cut_line_enabled(), position_alerts.cut_cross_enabled(),
                                    position_alerts.no_exit_enabled())
        if not (cut_ping or cross or no_exit):
            return
        reanchor(self.engine, now)
        lines = self.filled(now)
        if not lines:
            return
        with Session(self.engine) as db:
            found = buys(db, lines, now)
        if not found:
            return
        quotes = self._quotes(found) if cross else {}
        marks = {s: m for s, q in quotes.items() if (m := position_alerts.judged_quote(q, now))}
        working = None
        for buy in found:
            cut = fill_interrupts.cut_line(buy.fill, [])
            if cut_ping and cut is not None:
                label = fill_interrupts.short_label(buy.ticker, "option", buy.option_type, buy.strike)
                lines = fill_interrupts.cut_lines(buy.fill, cut)
                late = fill_interrupts.late_cut_note(buy.opened_at, now)
                if late:
                    lines.append(late)
                title = f"Cut line {fill_interrupts.quoted(cut)}: {label}"
                details = {"late_reason": fill_interrupts.LATE_REASON} if late else None
                size = self._size(buy)
                if size is not None:  # the size guard rides on it, as on the email path: it leads and titles the message
                    head, size_body = fill_interrupts.size_lines(size)
                    title, lines, details = f"{head}: {label}", [*size_body, *lines], {**(details or {}), "size": True}
                self._ping(buy, "cut_line", title, "\n".join([*lines, NOTE]), now, sound=True, details=details)
            mark = marks.get(buy.occ)
            if cross and cut is not None:
                with Session(self.engine) as db:
                    seen = db.exec(select(PhonePing.id).where(PhonePing.sender == SENDER,
                                   PhonePing.source_id == f"{buy.order_id}:cut_cross")).first()
                    if seen is None:
                        key = (buy.account.id, PREFIX + buy.order_id)
                        watch = db.exec(select(PositionWatch).where(PositionWatch.account_id == key[0],
                                                                    PositionWatch.source_key == key[1])).first()
                        if watch is None:
                            watch = PositionWatch(account_id=key[0], source_key=key[1], contracts=buy.contracts, avg_cost=buy.avg_cost)
                            db.add(watch)
                        watch.updated_at = position_alerts._utc(now)
                        cut_coverage.observe(db, *key, quotes.get(buy.occ), mark, buy.opened_at, now)
                        hit = cut_coverage.find_cross(buy, buy.opened_at, cut, quotes.get(buy.occ), mark, now, watch)
                        db.commit()
                        if hit:
                            self._alert_ping(buy, "cut_cross", mark, now, {"cut": cut}, hit)
            due = position_alerts.no_exit_due(buy.order_filled_at or buy.opened_at, today, regular) if no_exit else None
            if due is not None and due <= minute < due + position_alerts.NO_EXIT_GRACE:
                working = working if working is not None else (self.orders(now) or False)
                if not working:
                    continue  # no current, whole read: never guess
                orders, read_at = working
                deadline = datetime.combine(today, datetime.min.time(), ET).timestamp() + due * 60
                trade = SimpleNamespace(ticker=buy.ticker, option_type=buy.option_type, strike=buy.strike, expiration=buy.expiration)
                if read_at >= deadline and not position_alerts.exit_order_working(orders, buy.account.last4, trade):
                    self._alert_ping(buy, "no_exit", marks.get(buy.occ), now, None)

    def _size(self, buy: Buy) -> dict | None:
        """The size guard for this first buy (``fill_interrupts.next_day_size``), or None; never in the cut line's way."""
        if not fill_interrupts.size_guard_enabled() or self.clock() - buy.opened_at.replace(tzinfo=ET).timestamp() > fill_interrupts.SIZE_SECONDS:
            return None  # as on the email path: a buy older than SIZE_SECONDS is not sized
        try:  # priced at what is still held (adds included, first in first out), not the first order's price
            return fill_interrupts.next_day_size({**buy.fill, "id": buy.order_id, "price": buy.avg_cost or buy.price}, [],
                                                 fill_interrupts.size_cap(),
                                                 fill_interrupts.size_same_day(), self.calendar)
        except Exception:  # noqa: BLE001
            log.warning("Provisional size guard for %s not judged", buy.contract, exc_info=True)
            return None

    def _quotes(self, found: list[Buy]) -> dict:
        quotes = self.quotes or position_alerts.get_quotes_once
        try:
            return quotes(sorted({b.occ for b in found}))
        except Exception as exc:  # noqa: BLE001 - no quote, no cross this pass
            log.info("Provisional fill pings: no option quotes this pass: %s", exc)
            return {}

    def _alert_ping(self, buy: Buy, kind: str, mark: dict | None, now: float, facts: dict | None, cross: cut_coverage.Cross | None = None) -> None:
        """The position alert's own words, from a transient (never saved) alert row."""
        price = mark["mark"] if mark else None
        cost = buy.avg_cost or buy.price  # what is still held; the cut line stays on the first buy
        gain = None if price is None else round((price - cost) * buy.contracts, 2)
        alert = PositionAlert(account_id=buy.account.id, source_key=PREFIX + buy.order_id, kind=kind, generation=0,
                              contract=buy.contract, contracts=buy.contracts, avg_cost=round(cost, 2),
                              mark=price, bid=mark["bid"] if mark else None, gain=gain,
                              gain_pct=None if price is None else (price - cost) / cost)
        details = None
        if cross:
            alert.detected_at = position_alerts._utc(now)
            alert.cross_source, alert.crossed_at, alert.cross_price = cross.source, cross.at, cross.price
            details = alert.model_dump(mode="json", include={"contract", "contracts", "avg_cost", "mark", "bid", "gain", "gain_pct",
                                                              "cross_source", "crossed_at", "cross_price"})
        title, body, _ = position_alerts._base_message(alert, facts=facts)
        if gain is not None:
            title = ("🔴 " if gain < 0 else "🟢 ") + title
        self._ping(buy, kind, title, body + "\n" + NOTE, now, sound=True, details=details)

    def _ping(self, buy: Buy, kind: str, title: str, body: str, now: float, *, sound: bool, details: dict | None = None) -> None:
        with Session(self.engine) as db:
            ticket = notification_policy.decide(db, sender=SENDER, source_id=f"{buy.order_id}:{kind}", kind=kind, title=title,
                                                body=body, now=now, anchor=buy.anchor, symbol=buy.ticker, new_only=True)
            if ticket.held:
                db.commit()
                return
            if kind in ("cut_line", "cut_cross") and ticket.id:
                # Publish the claim before checking the journal again. Whichever sender sees the other's
                # claim yields, even if a fill is imported while the provisional transport is in progress.
                row = db.get(PhonePing, ticket.id)
                row.cut_details = {**(details or {}), "in_flight": True}
                db.commit()
                if _in_journal(db, buy):
                    self._failed(db, ticket, "The journal received the fill before this send.")
                    return
            if not phone.configured():
                self._failed(db, ticket, "Phone alerts are not set up on this server.")
                return
            url = position_alerts.robinhood_url(buy.account, SimpleNamespace(
                instrument_type="option", ticker=buy.ticker, option_type=buy.option_type, strike=buy.strike,
                expiration=buy.expiration), buy.ticker)
            try:
                self.send(title, body, kind=kind, priority=4, tags=("warning",), sound=sound,
                          path=phone.desk_link("/", symbol=buy.ticker), direct_click=True,
                          broker_link=("Robinhood", url) if url else None)
            except phone.SendError as exc:
                if position_alerts._surely_unsent(exc):
                    self._failed(db, ticket, f"Not sent: {exc}")  # at most once: the email path sends its own
                    return
                if kind in ("cut_line", "cut_cross") and ticket.id:
                    db.get(PhonePing, ticket.id).cut_details = {**(details or {}), "unconfirmed": True}
                notification_policy.delivered(db, ticket, now)  # may have reached the phone: counts as said
                db.commit()
                log.warning("Provisional %s ping may not have been sent: %s", kind, exc)
                return
            if kind in ("cut_line", "cut_cross") and ticket.id:
                row.cut_details = details
            notification_policy.delivered(db, ticket, self.clock())
            db.commit()
            log.info("Provisional %s ping for %s", kind, buy.contract)

    @staticmethod
    def _failed(db: Session, ticket, reason: str) -> None:
        row = db.get(PhonePing, ticket.id) if ticket.id else None
        if row is not None:
            row.reason = reason[:500]
            if (row.cut_details or {}).get("in_flight"):
                row.cut_details = {**row.cut_details, "in_flight": False}
            db.add(row)
        db.commit()


# ------------------------------------------------------------------ adoption by the email path

def adopt(engine, kind: str, account_id: uuid.UUID, source_key: str, trade_id: uuid.UUID | None) -> PhonePing | None:
    """This module's delivered ``kind`` ping for the position whose first entry fill is ``source_key`` in the account, or
    None. Found, it is re-anchored to that position (and its trade) and returned: the caller records its own row as
    already sent instead of sending again. Never raises: a failed look sends the regular ping."""
    try:
        with Session(engine) as db:
            first = db.exec(select(Fill).where(Fill.account_id == account_id, Fill.raw_email_id == source_key)).first()
            if first is None:
                try:
                    first = db.get(Fill, uuid.UUID(source_key))
                except ValueError:
                    first = None
            account = db.get(Account, account_id)
            if first is None or account is None or first.instrument_type != "option" or first.strike is None:
                return None
            pings = db.exec(select(PhonePing).where(PhonePing.sender == SENDER, PhonePing.kind == kind, PhonePing.symbol == first.ticker,
                                                    PhonePing.decision == "sent", or_(PhonePing.delivered_at.is_not(None),
                                                    PhonePing.cut_details["in_flight"].as_boolean().is_(True)))).all()
            target = notification_policy.anchor(account_id, source_key)
            for ping in sorted(pings, key=lambda p: p.decided_at):
                # Unclaimed, or already this position's: a ping another position adopted (a close and reopen minutes
                # apart) stays with it.
                if ping.anchor != target and f":{PREFIX}" not in (ping.anchor or ""):
                    continue
                if not _same_buy(db, ping, account, first):
                    continue
                if ping.delivered_at is None:
                    db.expunge(ping)
                    return ping  # caller waits for a receipt or a definitely-unsent result
                _attach(ping, target, trade_id)
                db.add(ping)
                db.commit()
                db.refresh(ping)
                db.expunge(ping)
                return ping
    except Exception:  # noqa: BLE001
        log.warning("Provisional fill ping adoption failed for %s", kind, exc_info=True)
    return None


def _same_buy(db: Session, ping: PhonePing, account: Account, first: Fill) -> bool:
    """The ping's order is this journal fill's (``order_fill``)."""
    found = order_fill(db, ping.source_id.rsplit(":", 1)[0], account)
    return found is not None and found.id == first.id


def _attach(ping: PhonePing, anchor: str, trade_id: uuid.UUID | None) -> None:
    """Move the ping to its journal position. A follow-up judged ``unmatched`` while it could not find a trade (the
    order's anchor) is cleared, so ``notification_policy.FollowUps`` judges what he did against the real position."""
    ping.anchor, ping.trade_id = anchor, trade_id
    if ping.then == "unmatched":
        ping.then = ping.then_minutes = ping.judged_at = None


def waiting(ping: PhonePing, now: float) -> bool:
    return ping.delivered_at is None and now - position_alerts._epoch(ping.decided_at) < position_alerts.CLAIM_SECONDS


def unconfirmed(ping: PhonePing) -> bool:
    return ping.delivered_at is None or bool((ping.cut_details or {}).get("unconfirmed"))


def apply_receipt(alert: PositionAlert, ping: PhonePing) -> None:
    """Adopt the original observation and delivery even when the journal sees a different price later."""
    details = ping.cut_details or {}
    if alert.kind == "cut_cross":
        for name in ("contract", "contracts", "avg_cost", "mark", "bid", "gain", "gain_pct", "cross_source", "cross_price"):
            if name in details:
                setattr(alert, name, details[name])
        if details.get("crossed_at"):
            alert.crossed_at = datetime.fromisoformat(details["crossed_at"])
        else:  # legacy provisional crosses were midpoint-only and have no price snapshot
            alert.cross_source, alert.crossed_at, alert.cross_price = "quote", ping.decided_at, None
            alert.mark = alert.bid = alert.gain = alert.gain_pct = None
        alert.detected_at = ping.decided_at
    alert.delivery = "unknown" if unconfirmed(ping) else "sent"
    alert.delivered_at = None if unconfirmed(ping) else ping.delivered_at
    alert.last_error = early_note(ping)


def _attach_watches(db: Session, now: float) -> None:
    """Carry the interval and last bar check across the order-to-journal handoff, including buys with no ping yet."""
    watches = db.exec(select(PositionWatch).where(PositionWatch.source_key.startswith(PREFIX),
                      PositionWatch.updated_at >= position_alerts._utc(now - 4 * 86400))).all()
    for watch in watches:
        account = db.get(Account, watch.account_id)
        fill = order_fill(db, watch.source_key[len(PREFIX):], account) if account else None
        if fill is None:
            continue
        trade = db.exec(select(TradeFill.trade_id).where(TradeFill.fill_id == fill.id)).first()
        anchor = notification_policy.position_anchor(db, trade) if trade else None
        if anchor is None:
            continue
        key = anchor.split(":", 1)[1]
        db.exec(update(CutUnpricedInterval).where(CutUnpricedInterval.account_id == watch.account_id,
                CutUnpricedInterval.source_key == watch.source_key).values(source_key=key))
        existing = db.exec(select(PositionWatch).where(PositionWatch.account_id == watch.account_id, PositionWatch.source_key == key)).first()
        if existing is None:
            watch.source_key = key
        else:
            if watch.cut_bars_checked_at and (not existing.cut_bars_checked_at or existing.cut_bars_checked_at < watch.cut_bars_checked_at):
                existing.cut_bars_checked_at, existing.cut_bars_issue = watch.cut_bars_checked_at, watch.cut_bars_issue
            db.delete(watch)  # this transient watch has no journal peak or arming


def reanchor(engine, now: float) -> None:
    """Move every delivered early ping still on its order's anchor to its journal position once the email is in, whether
    or not the regular sender fires the same ping, so the quiet window and the follow-through judging see one position.
    Never raises."""
    try:
        with Session(engine) as db:
            pending = and_(PhonePing.anchor.contains(f":{PREFIX}"), PhonePing.decided_at >= notification_policy._utc(now - 2 * 86400))
            if position_alerts.cut_cross_enabled():
                _attach_watches(db, now)
                # A delivered cross may have been attached while the cross switch was off, or its email arrived days later.
                pending = or_(pending, and_(PhonePing.kind == "cut_cross", PhonePing.cut_details["cross_source"].as_string().is_not(None),
                                            PhonePing.cut_details["recorded"].as_boolean().is_not(True)))
            pings = db.exec(select(PhonePing).where(PhonePing.sender == SENDER, PhonePing.decision == "sent",
                                                   PhonePing.delivered_at.is_not(None), pending)).all()
            for ping in pings:
                account = db.get(Account, uuid.UUID(ping.anchor.split(":", 1)[0]))
                if account is None:
                    continue
                found = order_fill(db, ping.source_id.rsplit(":", 1)[0], account)
                if found is None:
                    continue
                link = db.exec(select(TradeFill.trade_id).where(TradeFill.fill_id == found.id)).first()
                anchor = notification_policy.position_anchor(db, link) if link else None
                if anchor is None:
                    continue
                if ping.kind == "cut_cross" and ping.cut_details and position_alerts.cut_cross_enabled():
                    key = anchor.split(":", 1)[1]
                    recorded = db.exec(select(PositionAlert.id).where(PositionAlert.account_id == account.id,
                                       PositionAlert.source_key == key, PositionAlert.kind == "cut_cross")).first()
                    if recorded is None:
                        alert = PositionAlert(kind="cut_cross", generation=0, account_id=account.id, source_key=key, trade_id=link)
                        apply_receipt(alert, ping)
                        db.add(alert)
                    else:
                        alert = db.get(PositionAlert, recorded)
                        if alert.last_error == WAIT_RECEIPT:
                            apply_receipt(alert, ping)
                    ping.cut_details = {**ping.cut_details, "recorded": True}
                _attach(ping, anchor, link)
                db.add(ping)
            db.commit()
    except Exception:  # noqa: BLE001
        log.warning("Provisional fill ping re-anchoring failed", exc_info=True)


def early_note(ping: PhonePing) -> str:
    clock = (ping.delivered_at or ping.decided_at).replace(tzinfo=UTC).astimezone(ET)
    if unconfirmed(ping):
        return f"Robinhood order ping attempted at {clock:%H:%M} ET. Delivery unconfirmed."
    return EARLY.format(at=f"{clock.hour % 12 or 12}:{clock.minute:02d} {'AM' if clock.hour < 12 else 'PM'}")
