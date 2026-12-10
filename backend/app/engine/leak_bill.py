"""The Sunday leak bill: one ping with one dollar number, what breaking the leak rules cost that week.

The November 24, 2026 edge audit found the money leaking in three habits on long options, not in size or late buys.
For each long option trade (every entry a ``buy_to_open``, Webull left out) that closed in the New York week (Monday to
Sunday, by close date), this replays the trade's own fills first in, first out against the contract's minute bars and
prices what each rule would have done instead:

- ``add``: a buy below the open lots' average cost (``fill_interrupts.adds_to_loser``) with at most ``BUILT_DAYS``
  calendar days to expiry. The rule: do not buy it. Its cost is what those contracts lost (their price minus what they
  later sold for, nothing for any that expired). Needs no bars.
- ``deep_red``: the first regular-session minute, ``HOLD_MINUTES`` or more after the first entry and with at most
  ``SHORT_DATED_DAYS`` calendar days to expiry, where the open contracts are worth ``DEEP_RED_PCT`` or less against
  their cost. The rule: sell there.
- ``past_1pm``: an option that expires the day it was first bought, bought before noon and still open at 13:00 (the
  1 PM alert's own test, ``position_alerts.same_day_due``). The rule: sell there.

A trade is cut once, at whichever of the last two comes first (a minute that meets both reads ``deep_red``). The cut's
cost is that minute's price times the contracts open then, minus what those contracts later sold for. Contracts from an
``add`` are billed as the add only, so no dollar is counted twice, and a buy after the cut is left as it happened
(by the rules nothing is held then, so it is no add).
Each break is priced on the actual position. Derived roll closes leave only their FIFO quantity unmeasured; a week where the breaks paid says so.

Did the cut pings get followed (``follow``). The bill above prices the rules on the actual position whether or not a ping fired; this part asks
whether he acted when one did. Each week's trade whose first buy sent a cut-line ping (``FillInterrupt`` with kind
``cut_line``, reached the phone or may have) uses the recorded crossing minute where available. A sale within
the 15 minutes after delivery is acted on. A position already closed at delivery or an unconfirmed cross is unscored.
Cost uses a bid or mark from the delivery minute. Without a recorded cross, the replay checks minute lows after the buy minute and after the entry line was sent,
pricing at the crossing bar’s close. A same-minute sale is counted apart. Incomplete held-session lows are unpriced. The held-an-hour (the
short-dated, deep-red case is the only one sent) and 1 PM same-day pings come from ``alert_scorecard.week_by_kind``:
acted is a sale within the same minutes or an Exiting decision logged after it. Together they read how often the cut
pings change an exit, the evidence for or against an automatic exit.

Did the size guard get followed (``size_follow``). Each week's trade with a size-guard ping (``FillInterrupt`` with kind
``next_day_size`` that reached the phone or may have) asked him to sell the oldest contracts until the open cost was at
the cap or under. Acted is selling that many (less any sold between the buy and the ping) within ``ACT_MINUTES`` of
delivery. Ignoring it is priced like the cut line: those contracts at the delivery minute's close, minus what they
later sold for (nothing when they expired). A position closed before the ping went out is unscored.

What he said against what he did (``said``): the week's trades with a voice journal note that has been tagged
(``engine/voice_journal.py``) are read against the rules their own fills broke here, so the bill says how often he said
he stuck to the cut and the fills agree, the breaks his note left out, and the mistakes he named. Nothing when no trade
has a tagged note.

The price is the minute bar's last trade (``alpaca.fetch_option_bars``, the window the path metrics cache), not a
quote that could surely have been sold at. A minute holding one of the trade's own fills is not judged, as the path
metrics read it. A short-dated trade held past the hour that no rule cut, with no bar where one could have (none
past the hour, or none from 13:00 for a same-day option still open then), cannot be priced: it is counted apart
(``unpriced``) and named in the message, never billed as zero.

Off unless ``LEAK_BILL_ENABLED=true`` (the owner's switch). Sunday at or after ``note_digest.AT`` (18:00 New York), at
most once a week through the notification policy (``new_only``, kind ``leak_bill``, its own budget of one a day), a
failed send never retried. A week with no closed long option trade sends nothing. A tap opens /proof on that
week's breakdown (``breakdown``, ``GET /analytics/leak-bill``): the same bill, its contributors and exclusions. Read-only: nothing here writes a
trade, fill or stored money value.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from collections import defaultdict, deque
from datetime import UTC, date, datetime, timedelta
from typing import Callable

from sqlalchemy import or_
from sqlmodel import Session, select

from app.engine import note_digest
from app.engine.analytics import wall_time
from app.engine.chart_math import ET
from app.engine.chart_journal import contract_label
from app.engine.chart_calendar import chart_calendar
from app.engine.exit_scoring import fifo_exits, is_roll, observed_exits
from app.engine.factory_data import NYSE_EARLY_CLOSES
from app.engine.alert_scorecard import ACT_MINUTES, priced_at_delivery
from app.engine.fill_interrupts import BUILT_DAYS, _order, cut_price, next_day_size, size_cap
from app.engine.position_alerts import AFTERNOON_MINUTE, DEEP_RED_PCT, HOLD_MINUTES, MORNING_END, SHORT_DATED_DAYS

log = logging.getLogger(__name__)

KIND = "leak_bill"
LOOP_SECONDS = 300
OPEN_MINUTE, CLOSE_MINUTE = 9 * 60 + 30, 16 * 60
EPS = 1e-9
RULES = (("deep_red", f"Held short-dated down {-DEEP_RED_PCT:.0%}+ past an hour"), ("add", "Added below cost"),
         ("past_1pm", "Same-day option held past 1 PM"))

PING_KINDS = ("hold_hour", "same_day_1pm", "deep_red")  # the position alerts that ask for the cut (the hour one is sent only deep red)


def enabled() -> bool:
    return os.environ.get("LEAK_BILL_ENABLED", "false").strip().lower() == "true"


def _minute(moment: datetime) -> int:
    return moment.hour * 60 + moment.minute


def marks(bars: list[dict] | None, field: str = "c") -> list[tuple[datetime, float]]:
    """Clock-filtered minute fields as (New York minute, dollars per contract), oldest first."""
    out = []
    for bar in bars or ():
        try:
            at = datetime.fromisoformat(str(bar["t"]).replace("Z", "+00:00"))
            close = float(bar[field]) * 100
        except (KeyError, TypeError, ValueError):
            continue
        at = (at if at.tzinfo else at.replace(tzinfo=UTC)).astimezone(ET).replace(tzinfo=None, second=0, microsecond=0)
        if OPEN_MINUTE <= _minute(at) < CLOSE_MINUTE and close > 0:
            out.append((at, close))
    return sorted(out)


def _session(day: date) -> tuple[int, int] | None:
    """Use the local market calendar, then the journal's published early-close dates for the years it covers."""
    hours = chart_calendar.stored(day)
    if hours:
        return (hours["open"], hours["close"]) if hours["status"] == "open" else (0, 0)
    if day.weekday() >= 5:
        return (0, 0)
    # Past the published list (or a month the calendar has not loaded in this process): the clock's regular hours,
    # so the bill never goes blind on a restart; a holiday then simply has no bars.
    return (OPEN_MINUTE, NYSE_EARLY_CLOSES.get(day, CLOSE_MINUTE))


def _regular(prices):
    sessions = {day: _session(day) for day in {at.date() for at, _ in prices}}
    return [(at, price) for at, price in prices if (hours := sessions[at.date()])
            and hours[0] <= _minute(at) < hours[1]]


def bill_trade(expiration: date, expired: bool, fills: list[dict], bars: list[dict] | None) -> dict:
    """One long option trade against the rules: ``saved`` per rule (dollars the rule would have kept; negative when
    breaking it paid) and ``cut``, the rule and minute a hold rule fired at, if any. ``fills`` hold role, side,
    contracts, price (dollars per contract), executed_at (naive New York) and id."""
    ordered = sorted(fills, key=_order)
    entries = [f for f in ordered if f["role"] == "entry"]
    saved: dict[str, float] = defaultdict(float)
    out = {"saved": saved, "cut": None, "unmeasured_contracts": defaultdict(float)}
    if not entries:
        return out
    first = entries[0]["executed_at"]
    busy = {f["executed_at"].replace(second=0, microsecond=0) for f in ordered}
    lots: deque[list] = deque()  # [contracts, price, an add below cost, open at the cut, derived entry price]
    cut_price = None

    def settle(lot: list, used: float, price: float | None) -> None:
        rule = "add" if lot[2] else out["cut"]["rule"] if lot[3] else None
        if rule is None:
            return
        if price is None or (rule == "add" and lot[4]):
            out["unmeasured_contracts"][rule] += used
        else:
            basis = lot[1] if rule == "add" else cut_price
            saved[rule] += (basis - price) * used

    def apply(fill: dict) -> None:
        qty, price = float(fill["contracts"]), float(fill["price"])
        if fill["role"] == "entry":
            held = sum(lot[0] for lot in lots)
            # After the cut the rules hold nothing, so a later buy averages nothing down: it is left as it happened.
            below = out["cut"] is None and held > EPS and price < sum(lot[0] * lot[1] for lot in lots) / held - EPS
            lots.append([qty, price, below and 0 <= (expiration - fill["executed_at"].date()).days <= BUILT_DAYS, False, is_roll(fill)])
            return
        while qty > EPS and lots:
            used = min(qty, lots[0][0])
            settle(lots[0], used, None if is_roll(fill) else price)
            lots[0][0] -= used
            qty -= used
            if lots[0][0] <= EPS:
                lots.popleft()

    pointer = 0
    for at, price in _regular(marks(bars)):
        while pointer < len(ordered) and ordered[pointer]["executed_at"] <= at:
            apply(ordered[pointer])
            pointer += 1
        if out["cut"] is not None or not lots or at in busy:
            continue
        days = (expiration - at.date()).days
        held = sum(lot[0] for lot in lots)
        cost = sum(lot[0] * lot[1] for lot in lots)
        rule = None
        if 0 <= days <= SHORT_DATED_DAYS and at >= first + timedelta(minutes=HOLD_MINUTES) and cost > EPS \
                and price * held <= cost * (1 + DEEP_RED_PCT) + EPS:
            rule = "deep_red"
        elif days == 0 and first.date() == at.date() and _minute(first) < MORNING_END and _minute(at) >= AFTERNOON_MINUTE:
            rule = "past_1pm"
        if rule is not None:
            out["cut"], cut_price = {"rule": rule, "at": at, "price": price}, price
            for lot in lots:
                lot[3] = True
    for fill in ordered[pointer:]:
        apply(fill)
    if expired:
        for lot in lots:
            settle(lot, lot[0], 0.0)
    return out


def unpriced(expiration: date, fills: list[dict], closed: datetime, bars: list[dict] | None) -> bool:
    """Whether a trade no hold rule cut had no price where one could have: no judged minute (regular session, not one
    of its own fills) while it was short-dated and past the hour, or, for a same-day option bought before noon and
    still open after 13:00 (which broke that rule whatever the price), none from 13:00 on."""
    first = min(f["executed_at"] for f in fills if f["role"] == "entry")
    busy = {f["executed_at"].replace(second=0, microsecond=0) for f in fills}
    usable = [at for at, _ in _regular(marks(bars)) if first + timedelta(minutes=HOLD_MINUTES) <= at < closed and at not in busy
              and 0 <= (expiration - at.date()).days <= SHORT_DATED_DAYS]
    past_one = expiration == first.date() == closed.date() and _minute(first) < MORNING_END and _minute(closed) > AFTERNOON_MINUTE
    hours = _session(first.date())
    return not usable or bool(past_one and hours and hours[1] > AFTERNOON_MINUTE
                              and not any(_minute(at) >= AFTERNOON_MINUTE for at in usable))


MAX_BAR_GAP = 15  # minutes: thin contracts skip minutes; a longer silence (or none near the end) leaves it unpriced


def _covered(start: datetime, end: datetime | None, lows: dict) -> bool:
    """A negative verdict needs lows through every held session up to the exit minute or the session's last bar, with
    no gap longer than ``MAX_BAR_GAP`` minutes (the start, the stop and each bar count as points)."""
    if end is None:
        return False
    gap = timedelta(minutes=MAX_BAR_GAP)
    day = start.date()
    while day <= end.date():
        hours = _session(day)
        if hours is None:
            return False
        midnight = datetime.combine(day, datetime.min.time())
        first = max(start, midnight + timedelta(minutes=hours[0]))
        stop = min(end, midnight + timedelta(minutes=hours[1] - 1))
        if first <= stop:
            points = [first, *sorted(at for at in lows if first <= at <= stop), stop]
            if len(points) == 2 or any(b - a > gap for a, b in zip(points, points[1:])):
                return False
        day += timedelta(days=1)
    return True


def follow(expired: bool, fills: list[dict], bars: list[dict] | None, sent: datetime | None = None, *, cross=None,
           pinged_key: str | None = None, closed: datetime | None = None) -> dict:
    """Replay the first minute low through the pinged line, after the buy minute. Price it at that minute's close.
    A sale in that bar has unknown order (same_minute). A negative verdict needs lows through exit or session close.
    Recorded crosses use the observed holding and the confirmed delivery's action window and price."""
    if cross is not None:
        at = wall_time(cross.crossed_at.replace(tzinfo=UTC)).replace(second=0, microsecond=0)
        if not cross.delivered_at:
            state = "unconfirmed" if cross.delivery in ("sent", "unknown", "sending") else "not_delivered"
            return {"state": state, "at": at}
        detected = wall_time(cross.detected_at.replace(tzinfo=UTC))
        delivered = wall_time(cross.delivered_at.replace(tzinfo=UTC))
        if closed and closed < delivered.replace(second=0, microsecond=0):
            return {"state": "already_closed", "at": at}
        window = observed_exits(fills, detected, cross.contracts, delivered=delivered)
        if window.state:
            return {"state": window.state, "at": at}
        act_from = delivered
        price = cross.bid if cross.bid is not None else cross.mark
        if not priced_at_delivery(cross.detected_at, cross.delivered_at):
            price = None
    else:
        entries = sorted((f for f in fills if f["role"] == "entry"), key=_order)
        if not entries:
            return {"state": "unpriced"}
        buy = next((f for f in entries if pinged_key and f.get("key") == pinged_key), entries[0])
        start = (buy["executed_at"] + timedelta(minutes=1)).replace(second=0, microsecond=0)
        if sent is not None:
            sent_minute = sent.replace(second=0, microsecond=0)
            start = max(start, sent_minute + timedelta(minutes=int(sent > sent_minute)))
        line = cut_price(buy["price"])
        lows = dict(_regular(marks(bars, "l")))
        if closed is None and not expired:
            closed = max((f["executed_at"] for f in fills if f["role"] == "exit"), default=None)
        end = closed.replace(second=0, microsecond=0) if closed else None
        judged = False
        for at, low in lows.items():
            if at < start or (end and at > end):
                continue
            judged = True
            if low > line + EPS:
                continue
            bought = sum(f["contracts"] for f in entries if f["executed_at"] < at)
            sold = sum(f["contracts"] for f in fills if f["role"] == "exit" and f["executed_at"] < at)
            if bought - sold <= EPS:
                continue
            if any(f["role"] == "exit" and f["executed_at"].replace(second=0, microsecond=0) == at for f in fills):
                return {"state": "same_minute", "at": at, "held": None, "cost": None}
            window = fifo_exits(fills, sold, bought - sold)
            act_from = at
            price = dict(marks(bars)).get(at)
            break
        else:
            return {"state": "not_hit" if judged and _covered(start, end, lows) else "unpriced"}
    rolled = window.rolled
    measured = window.held - rolled
    cost = price * measured - window.proceeds if price is not None and measured > EPS and (window.left <= EPS or expired) else None
    return {"state": "acted" if window.acted(act_from, ACT_MINUTES) else "ignored", "at": at, "held": window.held,
            "cost": None if cost is None else round(cost, 2), **({"unmeasured_contracts": rolled} if rolled else {})}


class _StoredCalendar:
    """The market calendar's known sessions, without a provider request: ``trading_days_after`` reads ``hours``."""

    @staticmethod
    def hours(day: date) -> dict | None:
        return chart_calendar.stored(day)


def asked_to_sell(body: str) -> int | None:
    """How many contracts the sent size guard asked him to sell, from its own words (``fill_interrupts.size_lines``):
    None for "it all" or words this does not know, so the replay's count stands."""
    found = re.search(r"Selling (\d+) of [\d.]+ gets you under", body or "")
    return int(found.group(1)) if found else None


def size_follow(expiration: date, expired: bool, fills: list[dict], bars: list[dict] | None, pinged_key: str,
                delivered: datetime, cap: float, calendar=None, asked: int | None = None,
                counted: list[tuple[float, float]] | None = None) -> dict:
    """Whether the size guard's sale happened: ``state`` acted, ignored, already_closed or not_measured (the buy is
    gone, or it is no longer over ``cap``); ``sell`` the contracts it asked for; ``cost`` what holding them cost
    (positive) or paid, None when not priced. ``delivered`` is the naive New York moment the ping went out. The replay
    reads the market ``calendar`` as the sender did (a holiday between the buy and the expiry), and ``asked``, the
    count the sent ping named, stands over the replay's when given, so a receipt is scored on what he was told.
    ``counted``: the stretches of this position's sales (first in, first out, as ``[from, to)`` in contracts sold)
    an earlier ignored ping already billed; ``new_cost`` is this ping's cost on the contracts no earlier one billed,
    and its own stretch is added, so two pings over the same contracts bill them once and disjoint ones both count."""
    ordered = sorted(fills, key=_order)
    buy = next((f for f in ordered if f["role"] == "entry" and f.get("key") == pinged_key), None)
    if buy is None:
        return {"state": "not_measured"}
    prior = [{**f, "side": f.get("side") or ("buy_to_open" if f["role"] == "entry" else "sell_to_close")}
             for f in ordered if _order(f) < _order(buy)]
    size = next_day_size({**buy, "side": "buy_to_open", "instrument_type": "option", "expiration": expiration}, prior, cap,
                         same_day=True, calendar=calendar)
    if size is None and asked is None:
        return {"state": "not_measured"}
    size = {**(size or {}), "sell": asked if asked is not None else size["sell"]}
    at = delivered.replace(second=0, microsecond=0)  # the minute bar it is priced at; fills compare to the exact moment
    bought = sum(f["contracts"] for f in ordered if f["role"] == "entry" and _order(f) <= _order(buy))
    sold_before = sum(f["contracts"] for f in ordered if f["role"] == "exit" and f["executed_at"] < delivered)
    if bought - sold_before <= EPS:
        return {"state": "already_closed", "at": at, "sell": size["sell"]}
    sold_since_buy = sum(f["contracts"] for f in ordered if f["role"] == "exit" and _order(f) > _order(buy) and f["executed_at"] < delivered)
    # The ping's own count already took the sales imported before it was judged; only the replay's needs them off.
    need = float(asked) if asked is not None else max(0.0, size["sell"] - sold_since_buy)
    window = fifo_exits(fills, sold_before, need) if need > EPS else None
    in_time = sum(f["contracts"] for f in ordered if f["role"] == "exit" and delivered <= f["executed_at"] <= delivered + timedelta(minutes=ACT_MINUTES))
    acted = need <= EPS or in_time >= need - EPS
    cost = new_cost = None
    if not acted and window is not None:
        price = dict(marks(bars)).get(at)

        def priced(part) -> float | None:
            measured = part.held - part.rolled
            if price is not None and measured > EPS and (window.left <= EPS or expired):
                return price * measured - part.proceeds
            return None
        whole = priced(window)
        if whole is not None:
            cost = round(whole, 2)
            spans = [(sold_before, sold_before + need)]
            for lo, hi in sorted(counted or []):  # cut out what an earlier ping billed
                spans = [piece for a, b in spans for piece in ((a, min(b, lo)), (max(a, hi), b)) if piece[1] - piece[0] > EPS]
            new_cost = round(sum(priced(fifo_exits(fills, a, b - a)) or 0.0 for a, b in spans), 2)
            if counted is not None:
                counted.append((sold_before, sold_before + need))
    return {"state": "acted" if acted else "ignored", "at": at, "sell": size["sell"], "cost": cost,
            **({"new_cost": new_cost} if counted is not None and new_cost is not None else {})}


def _bars(trade, fast: bool = False, *, through: datetime | None = None) -> list[dict] | None:
    """The contract's minute bars over the trade (the window the path metrics fetch, so their cache serves it); None
    when it has no contract symbol, runs too long, or the read fails. ``fast``: one try, no waits (a request path)."""
    from app.engine.alpaca import fetch_option_bars
    from app.engine.occ import occ_symbol
    from app.engine.trade_path import MAX_PATH_WINDOW_DAYS
    if trade.strike is None or not trade.option_type:
        return None
    symbol = occ_symbol(trade.ticker, trade.expiration, trade.option_type, float(trade.strike))
    opened, closed = wall_time(trade.opened_at), through or wall_time(trade.closed_at)
    if through is not None:
        opened = opened.replace(second=0, microsecond=0)
    if not symbol or (closed.date() - opened.date()).days + 1 > MAX_PATH_WINDOW_DAYS:
        return None
    try:
        return fetch_option_bars([symbol], "1Min", opened.replace(tzinfo=ET), closed.replace(tzinfo=ET), fast=fast).get(symbol) or None
    except Exception:  # noqa: BLE001 - no bars: the trade is counted as not priced
        log.warning("Leak bill: no minute bars for %s", symbol, exc_info=True)
        return None


def week_bill(db: Session, monday: date, sunday: date, bars_for: Callable = _bars) -> dict:
    """The week's bill over the long option trades closed ``monday`` to ``sunday`` (New York dates, Webull left out):
    ``trades`` judged, their realized ``pnl``, ``broke`` (at least one rule), their realized ``broke_pnl``, ``saved`` (the number), per-rule
    trades and dollars in ``by_rule``, and ``unpriced`` short-dated trades held past the hour with no usable bar.
    ``breaks`` names each rule-breaking trade (``position``, ``contract``, its ``pnl`` and ``rules``: each broken rule's
    dollars, None when unmeasured) and ``unpriced_rows`` each unpriced one, so a reader can trace the number.
    ``cut_line`` tallies the cut-line pings (``follow``) and names each in ``rows``: ``position`` (account and first buy's key, as a position alert's), ``contract``, ``at`` (the cross,
    naive New York, None when not crossed), ``state`` and ``usd`` (``follow``'s cost, None when not priced); ``pings``
    are ``alert_scorecard.week_by_kind``'s rows for ``PING_KINDS``. ``said`` is the voice journal's notes against the
    rules each trade broke (``voice_journal.said_vs_did``), None when no trade has a tagged note. ``monday`` to ``sunday`` may be one day: the daily
    review (``day_card.review``) reads a single day with this same function, so its numbers are the bill's."""
    from app.engine import alert_scorecard
    from app.models import Account, Fill, FillInterrupt, PhonePing, PositionAlert, Trade, TradeFill
    trades = db.exec(select(Trade).join(Account, Account.id == Trade.account_id).where(
        Trade.instrument_type == "option", Trade.status.in_(("closed", "expired")), Trade.closed_at.is_not(None),
        Trade.expiration.is_not(None), or_(Account.broker.is_(None), Account.broker != "webull"))).all()
    trades = [t for t in trades if monday <= wall_time(t.closed_at).date() <= sunday]
    fills_of: dict = defaultdict(list)
    if trades:
        for f in db.exec(select(TradeFill.trade_id, TradeFill.role, Fill.id, Fill.side, Fill.contracts, Fill.price,
                                Fill.executed_at, Fill.raw_email_id).join(Fill, Fill.id == TradeFill.fill_id)
                         .where(TradeFill.trade_id.in_([t.id for t in trades]))).all():
            fills_of[f.trade_id].append({"id": f.id, "role": f.role, "side": f.side,
                                         "contracts": float(f.contracts), "price": float(f.price), "executed_at": wall_time(f.executed_at),
                                         "key": f.raw_email_id or str(f.id)})
    # When each line went out (delivered, else claimed, else detected), as the New York minute the bars use.
    pinged = {(r.account_id, r.fill_key): wall_time((r.delivered_at or r.claimed_at or r.detected_at).replace(tzinfo=UTC))
              .replace(second=0, microsecond=0) for r in db.exec(select(FillInterrupt).where(
                  FillInterrupt.kinds.contains("cut_line"), FillInterrupt.delivery.in_(alert_scorecard.SENT))).all()
              if "cut_line" in r.kinds.split(",")} if trades else {}
    # An adopted line can share the fill with a separate pattern interrupt. Its original receipt is authoritative.
    anchors = {f"{trade.account_id}:{f['key']}": (trade.account_id, f["key"]) for trade in trades
               for f in fills_of[trade.id] if f["role"] == "entry"}
    for ping in db.exec(select(PhonePing).where(PhonePing.sender == "provisional_fills", PhonePing.kind == "cut_line",
                        PhonePing.anchor.in_(anchors), PhonePing.delivered_at.is_not(None))).all():
        if not (ping.cut_details or {}).get("unconfirmed"):
            pinged[anchors[ping.anchor]] = wall_time(ping.delivered_at.replace(tzinfo=UTC)).replace(second=0, microsecond=0)
    sized = {(r.account_id, r.fill_key): (wall_time((r.delivered_at or r.claimed_at or r.detected_at).replace(tzinfo=UTC)), r.body)
             for r in db.exec(select(FillInterrupt).where(
                 FillInterrupt.kinds.contains("next_day_size"), FillInterrupt.delivery.in_(alert_scorecard.SENT))).all()
             if "next_day_size" in r.kinds.split(",")} if trades else {}
    crosses = {(a.account_id, a.source_key): a for a in db.exec(select(PositionAlert).where(
        PositionAlert.kind == "cut_cross", PositionAlert.crossed_at.is_not(None),
        PositionAlert.source_key.in_([k for _, k in anchors.values()]))).all()}
    out = {"trades": 0, "pnl": 0.0, "broke": 0, "broke_pnl": 0.0, "saved": 0.0, "unpriced": 0, "breaks": [], "unpriced_rows": [],
           "by_rule": {rule: {"trades": 0, "saved": 0.0} for rule, _ in RULES},
           "cut_line": {"pings": 0, "acted": 0, "ignored": 0, "not_hit": 0, "unpriced": 0, "ignored_cost": 0.0, "ignored_priced": 0,
                        "rows": []},
           "size_guard": {"pings": 0, "acted": 0, "ignored": 0, "ignored_cost": 0.0, "ignored_priced": 0, "rows": []}}
    priced_rules = set()
    judged = []  # (trade, contract, the rules its fills broke): the voice journal's "what you did"
    for trade in trades:
        fills = fills_of[trade.id]
        entries = [f for f in fills if f["role"] == "entry"]
        if not entries or any(f["side"] != "buy_to_open" for f in entries):
            continue
        out["trades"] += 1
        out["pnl"] += float(trade.realized_pnl or 0)
        first, closed = min(f["executed_at"] for f in entries), wall_time(trade.closed_at)
        held = 0 <= (trade.expiration - closed.date()).days <= SHORT_DATED_DAYS and closed >= first + timedelta(minutes=HOLD_MINUTES)
        ordered = sorted(entries, key=_order)
        keys = [(trade.account_id, f["key"]) for f in ordered]
        receipt = next((k for k in keys if k in pinged), None)
        cross = next((crosses[k] for k in keys if k in crosses), None)
        size_keys = [k for k in keys if k in sized]
        bars = bars_for(trade) if held or (receipt and cross is None) or size_keys else None
        counted: list[tuple[float, float]] = []  # the stretches of this position's sales already billed (FIFO)
        for key in size_keys:  # each add over the cap was its own ping, so each is its own row
            delivered, body = sized[key]
            seen = size_follow(trade.expiration, trade.status == "expired", fills, bars, key[1], delivered, size_cap(),
                               calendar=_StoredCalendar(), asked=asked_to_sell(body), counted=counted)
            row = out["size_guard"]
            row["pings"] += 1
            row[seen["state"]] = row.get(seen["state"], 0) + 1
            row["rows"].append({"position": f"{trade.account_id}:{ordered[0]['key']}", "fill": key[1],
                                "contract": contract_label(trade.ticker, "option", trade.option_type, trade.strike, trade.expiration),
                                "at": seen.get("at"), "state": seen["state"], "sell": seen.get("sell"), "usd": seen.get("cost"),
                                # its share of the position's bill: the contracts no earlier ping on it billed
                                "billed": seen.get("new_cost", seen.get("cost"))})
            if seen["state"] == "ignored" and seen.get("cost") is not None:
                row["ignored_priced"] += 1
                row["ignored_cost"] += seen.get("new_cost", seen["cost"])  # contracts an earlier ping billed count once
        if receipt:
            row = out["cut_line"]
            seen = follow(trade.status == "expired", fills, bars, pinged[receipt], cross=cross, pinged_key=receipt[1], closed=closed)
            row["pings"] += 1
            row[seen["state"]] = row.get(seen["state"], 0) + 1
            excluded = {}
            if rolled := seen.get("unmeasured_contracts"):
                excluded["unmeasured_contracts"] = rolled
                row["unmeasured_contracts"] = row.get("unmeasured_contracts", 0) + rolled
            row["rows"].append({**excluded, "position": f"{trade.account_id}:{ordered[0]['key']}",
                                "contract": contract_label(trade.ticker, "option", trade.option_type, trade.strike, trade.expiration),
                                "at": seen.get("at"), "state": seen["state"], "usd": seen.get("cost")})
            if seen["state"] == "ignored" and seen["cost"] is not None:
                row["ignored_priced"] += 1
                row["ignored_cost"] += seen["cost"]
        found = bill_trade(trade.expiration, trade.status == "expired", fills, bars)
        blind = held and found["cut"] is None and unpriced(trade.expiration, fills, closed, bars)
        broken = found["saved"].keys() | found["unmeasured_contracts"].keys()
        judged.append((trade, contract_label(trade.ticker, "option", trade.option_type, trade.strike, trade.expiration),
                       sorted(broken, key=lambda rule: [r for r, _ in RULES].index(rule)), not blind))
        out["unpriced"] += blind
        if blind:
            out["unpriced_rows"].append({"position": f"{trade.account_id}:{ordered[0]['key']}", "contract": judged[-1][1]})
        if not broken:
            continue
        out["breaks"].append({"position": f"{trade.account_id}:{ordered[0]['key']}", "contract": judged[-1][1],
                              "pnl": round(float(trade.realized_pnl or 0), 2),
                              "rules": {rule: (round(found["saved"][rule], 2) if rule in found["saved"] else None) for rule in judged[-1][2]},
                              "unmeasured_contracts": dict(found["unmeasured_contracts"])})
        out["broke"] += 1
        out["broke_pnl"] += float(trade.realized_pnl or 0)
        for rule in broken:
            row = out["by_rule"][rule]
            row["trades"] += 1
            if rolled := found["unmeasured_contracts"].get(rule):
                row["unmeasured_contracts"] = row.get("unmeasured_contracts", 0) + rolled
                out["unmeasured_contracts"] = out.get("unmeasured_contracts", 0) + rolled
        priced_rules.update(found["saved"])
        for rule, dollars in found["saved"].items():
            out["by_rule"][rule]["saved"] += dollars
            out["saved"] += dollars
    for row in (out, *out["by_rule"].values()):
        row["saved"] = round(row["saved"], 2)
    for rule, row in out["by_rule"].items():
        if row["trades"] and rule not in priced_rules:
            row["saved"] = None
    if out["broke"] and not priced_rules:
        out["saved"] = None
    out["broke_pnl"], out["pnl"] = round(out["broke_pnl"], 2), round(out["pnl"], 2)
    out["cut_line"]["ignored_cost"] = round(out["cut_line"]["ignored_cost"], 2)
    out["size_guard"]["ignored_cost"] = round(out["size_guard"]["ignored_cost"], 2)
    start = datetime.combine(monday, datetime.min.time(), ET).astimezone(UTC).replace(tzinfo=None)
    end = datetime.combine(sunday + timedelta(days=1), datetime.min.time(), ET).astimezone(UTC).replace(tzinfo=None)
    out["pings"] = [r for r in alert_scorecard.week_by_kind(db, start, end) if r["kind"] in PING_KINDS]
    from app.engine import voice_journal
    out["said"] = voice_journal.said_vs_did(db, judged)
    return out


def _signed(value: float) -> str:
    return f"{'-' if value < -0.5 else '+' if value > 0.5 else ''}${abs(value):,.0f}"


def _trades(n: int) -> str:
    return f"{n} trade{'' if n == 1 else 's'}"


def render(bill: dict, week_of: str) -> tuple[str, str]:
    """The ping's title (the number) and body."""
    saved, n = bill["saved"], bill["trades"]
    title = "LEAK BILL · unmeasured" if saved is None else f"LEAK BILL · ${max(saved, 0):,.0f}"
    if not bill["broke"]:
        lines = [f"Week of {week_of}: none of your {n} option trade{'' if n == 1 else 's'} broke a leak rule."]
    else:
        if saved is None:
            lines = [f"Week of {week_of}: the rule breaks could not be priced."]
        elif saved > 0.5:
            lines = [f"Week of {week_of}: breaking your leak rules cost ${saved:,.0f}."]
        elif saved < -0.5:
            lines = [f"Week of {week_of}: the trades that broke a leak rule came out ${-saved:,.0f} ahead of following it."]
        else:
            lines = [f"Week of {week_of}: breaking your leak rules came out even."]
        result = f"{bill['broke']} of {n} option trades broke a rule and ended {_signed(bill['broke_pnl'])}."
        if saved is not None:
            result += f" Pricing each measured break on the actual position gives {_signed(bill['broke_pnl'] + saved)}."
        lines.append(result)
        for rule, label in RULES:
            row = bill["by_rule"][rule]
            if row["trades"]:
                if row["saved"] is None:
                    lines.append(f"{label}: {_trades(row['trades'])}, unmeasured.")
                    continue
                what = "came out even" if abs(row["saved"]) <= 0.5 else f"{'cost' if row['saved'] > 0 else 'paid'} ${abs(row['saved']):,.0f}"
                lines.append(f"{label}: {_trades(row['trades'])}, {what}.")
        if rolled := bill.get("unmeasured_contracts"):
            lines.append(f"Rolled contracts excluded from rule dollars: {rolled:g}.")
        if any(bill["by_rule"][rule]["trades"] for rule in ("deep_red", "past_1pm")):
            lines.append("Priced at that minute's last trade, not a quote.")
    if bill.get("pnl") is not None:  # the week's result, so this is the one weekly message (the Friday week review ping is retired)
        lines.insert(1, f"Your week: {_signed(bill['pnl'])} on {_trades(n).replace('trade', 'option trade')}.")
    if bill["unpriced"]:
        lines.append(f"{_trades(bill['unpriced'])} held short-dated past an hour had no minute prices: not in the number.")
    lines += follow_lines(bill)
    from app.engine import voice_journal
    lines += voice_journal.lines(bill.get("said"))
    return title, "\n".join(lines)


def follow_lines(bill: dict) -> list[str]:
    """The bill's "did you follow the cut pings" lines: the cut line, then the deep-red hour and 1 PM pings."""
    out = []
    cut = bill.get("cut_line") or {}
    if cut.get("pings"):
        unscored = cut.get("already_closed", 0) + cut.get("unconfirmed", 0) + cut.get("not_delivered", 0)
        crossed = cut["acted"] + cut["ignored"] + cut.get("same_minute", 0) + cut.get("not_measured", 0) + unscored
        line = f"Cut line: {cut['pings']} pinged, {crossed} traded through it"
        if crossed:
            line += f", you sold within {ACT_MINUTES} min on {cut['acted']}"
        line += "."
        if cut.get("same_minute"):
            line += f" {cut['same_minute']} had a sale in the same minute, order unknown."
        if cut.get("not_measured"):
            line += f" {cut['not_measured']} had a holding that could not be reconciled."
        if cut.get("already_closed"):
            line += f" {cut['already_closed']} closed before delivery."
        if cut.get("not_delivered"):
            line += f" {cut['not_delivered']} crossed without a delivered cross ping."
        if cut.get("unconfirmed"):
            line += f" {cut['unconfirmed']} had unconfirmed delivery."
        if cut["ignored_priced"]:
            total = cut["ignored_cost"]
            what = f"cost ${total:,.0f}" if total > 0.5 else f"paid ${-total:,.0f}" if total < -0.5 else "came out even"
            line += f" Holding past it {what}"
            if bill.get("broke") and bill.get("saved") is not None:  # the bill never adds the cut line into its number
                headline = f"the ${bill['saved']:,.0f}" if bill["saved"] > 0.5 else "the leak-rule number"
                line += f", separate from {headline} and not added to it"
            line += "."
        if missing := cut["ignored"] - cut["ignored_priced"]:
            line += f" Holding cost was unmeasured on {missing}."
        if rolled := cut.get("unmeasured_contracts"):
            line += f" Rolled contracts unmeasured: {rolled:g}."
        if cut["unpriced"]:
            line += f" {cut['unpriced']} had incomplete minute prices."
        out.append(line)
    size = bill.get("size_guard") or {}
    if size.get("pings"):
        scored = size["acted"] + size["ignored"]
        line = f"Size guard: {size['pings']} pinged"
        if scored:
            line += f", you sold to get under within {ACT_MINUTES} min on {size['acted']} of {scored}"
        line += "."
        if size.get("already_closed"):
            line += f" {size['already_closed']} closed before the ping."
        if size.get("not_measured"):
            line += f" {size['not_measured']} could not be measured."
        if size["ignored_priced"]:
            total = size["ignored_cost"]
            what = f"cost ${total:,.0f}" if total > 0.5 else f"paid ${-total:,.0f}" if total < -0.5 else "came out even"
            line += f" Holding over the cap {what}."
        if missing := size["ignored"] - size["ignored_priced"]:
            line += f" Holding cost was unmeasured on {missing}."
        out.append(line)
    for r in bill.get("pings") or ():
        line = f"{r['kind_label']} ping: acted on {r['acted']} of {r['pings']}."
        if r["ignored_closed"]:
            total = -r["ignored_vs_alert_usd"]
            what = f"cost ${total:,.0f}" if total > 0.5 else f"paid ${-total:,.0f}" if total < -0.5 else "came out even"
            line += f" Ignoring {r['ignored_closed']} {what}."
        if rolled := r.get("unmeasured_contracts"):
            line += f" Rolled contracts unmeasured: {rolled:g}."
        out.append(line)
    if out:
        out.insert(0, "Did you follow the guards?")
    return out


def week_path(monday: date) -> str:
    """Where the Sunday ping opens: /proof with that week's breakdown first (``breakdown``)."""
    return f"/proof?week={monday.isoformat()}"


def breakdown(db: Session, day: date, bars_for: Callable = _bars) -> dict:
    """The week holding ``day`` (Monday to Sunday, New York) as the Sunday ping read it, for its tap destination: the
    ping's ``title`` and ``lines`` from this same bill, the ``bill`` itself, each rule's ping wording (``labels``), and ``sent`` (the ping's recorded title and
    when the policy judged it, None when none was sent for the week), so a number that changed since Sunday (fills
    reconciled, minute prices missing now) shows beside the one sent. Read-only."""
    from app.models import PhonePing
    monday = day - timedelta(days=day.weekday())
    sunday = monday + timedelta(days=6)
    bill = week_bill(db, monday, sunday, bars_for)
    title, body = render(bill, monday.strftime("%b %-d"))
    ping = db.exec(select(PhonePing).where(PhonePing.sender == KIND, PhonePing.source_id == sunday.isoformat(),
                                           PhonePing.decision == "sent")).first()
    sent = {"title": ping.title, "at": ping.decided_at.replace(tzinfo=UTC).timestamp() if ping.decided_at else None} if ping else None
    return {"week": monday.isoformat(), "sunday": sunday.isoformat(), "title": title, "lines": body.splitlines(),
            "bill": bill, "labels": dict(RULES), "sent": sent}


def build(db: Session, now: float, bars_for: Callable = _bars) -> tuple[str, str, str] | None:
    """(week key, title, body) for the New York week ending at the latest Sunday send time at or before ``now``; None
    when no long option trade closed in it."""
    sunday = note_digest.window(now)[0]
    monday = sunday - timedelta(days=6)
    bill = week_bill(db, monday, sunday, bars_for)
    if not bill["trades"]:
        return None
    return sunday.isoformat(), *render(bill, monday.strftime("%b %-d"))


class LeakBill:
    def __init__(self, engine, *, clock: Callable[[], float] = time.time, send=None, bars_for: Callable = _bars):
        self.engine, self.clock, self._send, self.bars_for = engine, clock, send, bars_for
        self._claimed: str | None = None  # the Sunday handled here, so the policy is not asked every pass

    def due(self, now: float) -> bool:
        local = datetime.fromtimestamp(now, ET)
        return local.weekday() == 6 and _minute(local) >= note_digest.AT and self._claimed != local.date().isoformat()

    def run(self) -> str:
        """Build and send this Sunday's bill once; what happened, for the log and tests."""
        from app.engine import notification_policy, phone
        now = self.clock()
        self._claimed = datetime.fromtimestamp(now, ET).date().isoformat()
        if self._send is None and not phone.configured():
            return "off: phone pings are not set up"
        try:
            with Session(self.engine) as db:
                built = build(db, now, self.bars_for)
                if built is None:
                    return "nothing: no long option trade closed this week"
                week, title, body = built
                ticket = notification_policy.decide(db, sender=KIND, source_id=week, kind=KIND, title=title, body=body,
                                                    now=now, new_only=True)
                if ticket.held:
                    return f"held: {ticket.reason}"
                path = week_path(date.fromisoformat(week) - timedelta(days=6))  # this week's breakdown on /proof
                if self._send is not None:
                    self._send(title, body, path=path)
                else:
                    phone.send(title, body, kind=KIND, path=path, priority=2)
                notification_policy.delivered(db, ticket, now)
                db.commit()
            return "sent"
        except Exception as exc:  # noqa: BLE001 - recorded, never retried (a failed send may still have arrived)
            log.exception("Leak bill failed")
            return f"failed: {type(exc).__name__}"

    async def loop(self) -> None:
        while True:
            try:
                if self.due(self.clock()):
                    log.info("Leak bill: %s", await asyncio.to_thread(self.run))
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("Leak bill pass failed")
            await asyncio.sleep(LOOP_SECONDS)
