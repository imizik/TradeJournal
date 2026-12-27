"""Open-trade phone alerts: a long option that was up gives its gain back, one
has been held an hour, one expires on the next trading day, or one is still
open on its expiration day.

From the October 21, 2026 behavior audit (``backend/reports/behavior_audit_2026-10-21.md``):
trades that were green and were ridden back into losses, trades held from an
hour to the close, and options left to expire, are where the journal's money
goes. These alerts only tell the phone;
nothing here places, changes or suggests an order.

Since the November 25, 2026 ping review three of the rules below are recorded but not sent (``not_sent``): the
one-hour alert outside its short-dated, 30%-down case, the 90-minute last-day alert and the wrong-way alert. Each
row is written as before and ends ``held`` with the reason.

Off unless ``POSITION_ALERTS_ENABLED=true``. It runs on the level alert
monitor's loop (``level_alert_monitor.py``), at most every ``RUN_SECONDS``:

- **Give-back.** One Tradier quote request for every open long option. A
  position arms once its gain at the bid/ask midpoint reaches ``ARM_PCT`` of
  cost and ``ARM_DOLLARS``; the explicitly configured account gets a
  SPY/QQQ-only exception to the dollar floor. Once armed, a gain at or under
  ``FIRE_PCT`` sends one alert. A new cost basis (buying more, or a
  first-in-first-out sale that leaves differently priced lots) starts a new
  arming with a fresh peak; a sale
  that leaves the basis unchanged keeps it armed. Regular hours only. Tradier is read directly,
  never the dashboard's yfinance fallback, whose option prices are delayed;
  a quote whose bid or ask is older than ``MAX_QUOTE_AGE``, or wider than
  ``MAX_SPREAD`` of its midpoint, is not judged. The peak is what this loop saw, not the trade's
  whole path: a position opened before the switch-on starts at its first mark.
  The message carries the owner's record from a green peak (``giveback_record``): the closed long option trades whose
  option path reached the same arming rule (``option_mfe_pct`` and ``option_peak_unrealized_pnl``), closed green
  against closed red, count and dollars; trades without path data are left out, and under ``RECORD_MIN_TRADES`` on
  either side there is no line.
- **Last day.** An option still open on its expiration date gets one alert
  ``FIRST_MINUTES`` before the close and a last one ``FINAL_MINUTES`` before,
  from the market calendar (half days included). A first alert more than
  ``FIRST_GRACE_MINUTES`` late is skipped, and none is sent after the close;
  the last one states the minutes actually left. A contract too thin to price
  shows its bid rather than "no quote"; a zero bid is kept however old
  Tradier's bid time is (nobody is bidding, so it is worth $0 to sell, which the
  scorecard measures) and said as "no bids". Both last-day messages and the
  day-before one add what the contract is worth at expiry if the underlying
  stays where it is, from its last price and the strike (``at_expiry``; index
  options are left out, their proxy's price being on another scale).
- **Day before expiry.** At ``EVE_MINUTE`` (15:30 New York, or
  ``FINAL_MINUTES`` before an earlier close) on the trading day before a long
  option's expiration (the market calendar: a Friday expiry's eve is Thursday,
  a Monday expiry's the Friday before), one alert per position: the contract,
  its mark against its cost in dollars and percent, then everything expiring
  this week: the open long options expiring within the next
  ``WEEK_TRADING_DAYS`` trading days and their cost basis, as premium at risk
  (there are no account balances, so never a share of the account). Regular
  hours only, within ``FIRST_GRACE_MINUTES`` of its time; a quote that cannot
  be judged still sends, saying so. A position that is red, or cannot be
  priced, adds the owner's record on options carried into their expiration
  day (``carry_record``): how many, how many expired worthless, and the total.
- **Held an hour.** Also off unless ``POSITION_HOLD_ALERTS=true``. Trades the
  audit found held from an hour to the same-day close lost $17,558, and 53 of
  those losers had been up 10% within their first hour; its suggestion was to
  re-decide any position still open after an hour. One alert when a position
  opened today reaches ``HOLD_MINUTES`` of the regular session, counted from
  its first entry fill (an entry before the open counts from the open). None
  when that lands at or after the close, when an expiry alert is due within
  ``FIRST_GRACE_MINUTES`` of it (expiry wins), or when it is more than
  ``FIRST_GRACE_MINUTES`` late. The clock is the first entry's, so it is one
  alert per position: it is recorded with the give-back generation current
  when it fired, and adding to the position (a new generation) neither restarts
  the clock nor sends another. A quote that cannot be judged still sends, saying so;
  the peak shown is what this loop saw. The November 25, 2026 edge audit found the hour itself says little: trades
  down less than a fifth of their premium at the hour mostly came back, while options with at most
  ``SHORT_DATED_DAYS`` calendar days to expiry that were down ``DEEP_RED_PCT`` or more mostly went on to lose more
  than a sale at the hour. So that case, and only that case, gets its own words: the loss in the
  title, the days left, and the owner's record on short-dated options closed inside the hour against those held two
  hours or more (``short_dated_record``; a record by hold length, not of positions in this state). It still ends by
  asking for a re-decision.
- **Morning same-day option at 1 PM.** A position that expires today, first bought before ``MORNING_END`` (noon New
  York) and still open at ``AFTERNOON_MINUTE`` (13:00) gets one alert (kind ``same_day_1pm``), within
  ``FIRST_GRACE_MINUTES`` of it and only while more than ``FINAL_MINUTES`` remain. In the same audit nearly every such
  position finished lower than a sale at 13:00. The message carries the owner's record on same-day options bought
  before noon: closed by 13:00 against still open after it (``morning_record``). Once per contract and account.
  Each of these records (and the day-before one's) counts long options only and never the alert's own position.
- **Wrong way at 30 minutes.** Also off unless ``POSITION_WRONG_WAY_ALERTS=true``.
  In a read-only review of 2026's opening option trades, those whose underlying
  had moved against them 30 minutes in and were then held past two hours were
  where most of the money went. A position whose first entry fill was in the
  first ``OPENING_MINUTES`` of the regular session is checked once,
  ``WRONG_WAY_MINUTES`` after the minute following the entry: the underlying's
  move between those two minutes (the bar's open, else the previous close, from
  today's chart bars; index options read SPY or QQQ). If it moved against the
  call or put, one alert says so, with the option's mark and the owner's own
  record from the journal: closed opening option trades held under 30 minutes
  against those held two hours or more. Like the one-hour alert it asks for a
  re-decision and suggests no order; no bars means no alert. Once per position (generation 0); due at or after the close
  or more than ``WRONG_WAY_GRACE`` minutes late, it is skipped.

- **Crossed the cut line.** Also off unless ``POSITION_CUT_LINE_ALERTS=true``. The owner's cut line
  (``fill_interrupts.cut_line``: 30% under a long option's first buy, for one bought ``short_dated``: 3 calendar days
  or less to expiry, or the next session; the line the desk shows and the at-entry cut-line ping states) used to show only on the desk once crossed. The
  first pass with a qualifying quote midpoint, dated last trade or one-minute low at or under the line sends one alert (kind ``cut_cross``, once per
  position: generation 0, so an add does not re-arm it; a position already under its line at switch-on fires on the
  first pass). The message names the line, the mark and what it is down; no Claude call, no "Why?": the November 27, 2026 leak
  replay found Claude's cut-or-hold calls lost to always cutting, so the cut stays a plain rule. On Telegram the reply
  buttons are Cut it and Holding +15m (``telegram_replies.cut_buttons``), and the tap opens the desk's ping card (close
  ticket, Robinhood). The leak bill already scores the cross itself (``leak_bill.follow``), so this kind stays out of
  its ``PING_KINDS``.

- **Deep red past the hour, until sold.** Also off unless ``POSITION_DEEP_RED_ALERTS=true``. The Dec 7, 2026 review
  of the leak: the one-hour alert fired once, in a 15-minute window, on the entry day only, measured against average
  cost (so an add below cost made the position look less red), and a wide quote silenced it; the cut-cross fired once,
  usually inside the first hour. The leak itself was a handful of short-dated positions held deep red for hours and
  into expiry day. This is a state, not a moment: on every pass, a position with a cut line (a long option bought with
  ``SHORT_DATED_DAYS`` or fewer days to expiry, or expiring the next session: ``fill_interrupts.short_dated``) that has
  been held ``HOLD_MINUTES`` of the regular session or more (a position from an earlier day always has) and whose price is at or under the cut line (30% under the FIRST buy, never
  the average) gets one alert, then another every ``DEEP_RED_REPEAT_MINUTES`` while it stays there, at most
  ``DEEP_RED_MAX_PER_DAY`` a session. The price is the quote midpoint, else a last trade from the past
  ``DEEP_RED_LAST_SECONDS`` (a collapsing option's quote is often too wide to judge), else today's ask while there is
  still a bid (``deep_red_price``). It stops for the day when he sells
  any of it (fewer contracts than at the last alert) or taps I cut it, and starts again the next session if still held
  and still under. The generation is the session's date ordinal times 100 plus the repeat number. With it on, the
  one-hour alert is not written (this covers its only sent case).

- **Breakeven stop at +20%.** Also off unless ``POSITION_RATCHET_PING=true``. Give-backs are where green trades
  turn red, so once a position has armed the give-back watch and its gain at the midpoint reaches ``RATCHET_PCT`` of
  cost, one alert asks him to move his stop to his cost (the breakeven floor the desk's Contract chart draws once the
  watch arms, ``breakeven_floors``). Once per arming (the give-back generation): buying more starts a new one. It is a
  prompt to set a stop, not to sell, so the alert scorecard leaves it out, as it does the no-exit alert.

- **No exit order at 5 minutes.** Also off unless ``POSITION_NO_EXIT_ALERTS=true``. From 2026-10-25 to 11-23, ten
  long options were left to expire worthless for -$8,445, six of them bought the same day, while the expiry and
  one-hour alerts were live: telling him late in the trade did not change the exit. This moves the decision to the
  entry. A position opened today is checked once, ``NO_EXIT_MINUTES`` after its first entry fill (an entry before the
  open counts from the open), within ``NO_EXIT_GRACE`` minutes: when Robinhood's order history
  (``robinhood_fills.poller.working``, the pass that already reads it each minute) shows no working ``sell_to_close``
  order for that contract in that account, one alert asks him to set his stop and target. It needs that read to be
  current, whole and taken after the deadline; with the order-history switch or the feed off, signed out, stale or a
  page unread, it stays silent (it cannot tell), never guesses. Only Robinhood accounts are judged. An order placed more than four days ago (that read's window) is not seen.
  Once per position (generation 0). It is a prompt to set an exit, not an exit, so the alert scorecard's
  sell-at-the-alert measure leaves it out.

- **Only a take-profit set.** Also off unless ``POSITION_NO_STOP_ALERTS=true``. A short-dated long option (one with a
  cut line, the mark still above it) whose only working Robinhood sells are limits ``FAR_PCT`` or more over the mark looks protected on the
  orders list and is not: nothing sells on the way down, which is where the edge audit's money leaked. When the
  order-history read (the no-exit check's) is current and whole, one alert per position says so and names the cut line
  as the stop. Robinhood holds the contracts for one sell order, so the words say to swap the take-profit for the stop
  (or split them, with two or more). At send time the orders are read again: a stop set since, or the take-profit
  gone, and it is not sent. A prompt to set a stop, not to sell, so the alert scorecard leaves it out.

An already-qualified alert also freezes optional same-session Radar entry context.
This does not participate in judging or delivery eligibility. Missing/stale context
never suppresses an alert; retries reuse the saved observations, not newer data.

Positions are anchored in their first entry fill's source identity (account
plus ``raw_email_id``), as saved-advice links are, so a trade rebuild does not
re-send anything. With Telegram set up (``engine/phone.py``) the alert goes there instead, and all four
answers (Prompted review, Already aware, Too late, Not useful) and Why? are reply buttons that save or ask in place
(``engine/telegram_replies.py``).
Delivery is at-most-once: a send that may have reached ntfy
is recorded ``unknown`` and never resent, and an alert not sent within
``EXPIRE_SECONDS`` is dropped, since a late give-back alert is wrong advice.
Right before the send, ``notification_policy.decide`` may hold it (``held``, with
the reason): the daily cap or a ping for the same position moments earlier.
Last-day final and give-back alerts are never over the cap; the day-before-expiry
alert ranks with the 90-minute last-day alert.
"""

from datetime import UTC, date, datetime, timedelta
import logging
import re
import os
import time
from typing import Callable
from urllib.parse import urlencode
import uuid

import httpx
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.engine import (alert_feedback, cut_coverage, exit_habits, notification_policy, ntfy, paper_cut, phone, ping_images, position_alert_context, practice_goal,
                        telegram_replies)
from app.engine.chart_journal import OPEN_SIDES, contract_label, open_lots
from app.engine.chart_math import ET, session_windows
from app.engine.occ import occ_symbol
from app.engine.tradier import TradierError, get_quotes_once
from app.models import FILL_LIGHT, Fill, PlanTimeStop, PositionAlert, PositionWatch, Trade, TradeFill

log = logging.getLogger(__name__)

ARM_PCT = 0.10
ARM_DOLLARS = 50.0
FIRE_PCT = 0.03
MAX_SPREAD = 0.30  # of the midpoint
MAX_QUOTE_AGE = 120  # seconds since Tradier's bid time
FIRST_MINUTES = 90
FIRST_GRACE_MINUTES = 15
FINAL_MINUTES = 30
EVE_MINUTE = 15 * 60 + 30
WEEK_TRADING_DAYS = 5
RUN_SECONDS = 30
CLAIM_SECONDS = 120
EXPIRE_SECONDS = 15 * 60
BACKOFF = (30, 60, 120, 300)
HOLD_MINUTES = 60
OPENING_MINUTES = 60  # entries in the session's first hour are checked for the wrong way
WRONG_WAY_MINUTES = 30
WRONG_WAY_GRACE = 5
NO_EXIT_MINUTES = 5
NO_EXIT_GRACE = 10
RECORD_MIN_TRADES = 5  # per side of the record, or the message leaves it out
QUICK_MINUTES, LONG_MINUTES = 30, 120
FAR_PCT = 0.10  # a working sell limit this far over the mark is a take-profit: it does not sell on the way down
RATCHET_PCT = 0.20  # of cost: an armed winner this far up gets the breakeven-stop alert (``POSITION_RATCHET_PING``)
DEEP_RED_PCT = -0.30  # of cost: the one-hour alert's own words for a short-dated option down this much or more
SHORT_DATED_DAYS = 3  # calendar days to expiry
DEEP_RED_REPEAT_MINUTES = 15  # the deep-red alert repeats this often while the position stays under its cut line
DEEP_RED_MAX_PER_DAY = 6
DEEP_RED_LAST_SECONDS = 300  # a last trade this recent stands in for a quote too wide to judge
MORNING_END = 12 * 60  # a same-day option first bought before noon New York...
AFTERNOON_MINUTE = 13 * 60  # ...and still open at 13:00 gets the 1 PM alert
INDEX_UNDERLYING = {"SPXW": "SPY", "SPX": "SPY", "XSP": "SPY", "NDX": "QQQ", "NDXP": "QQQ"}
KINDS = ("giveback", "expiry_first", "expiry_final", "expiry_eve", "hold_hour", "wrong_way", "no_exit", "same_day_1pm", "cut_cross", "ratchet",
         "no_stop", "deep_red")
# The pings that ask for the cut by the owner's plain rule: I cut it / Holding +15m on Telegram, no Claude "Why?" (the Nov 27,
# 2026 leak replay: Claude's cut-or-hold calls lost to always cutting).
CUT_KINDS = frozenset({"cut_cross", "hold_hour", "same_day_1pm", "deep_red"})
# Recorded for the trade page, never sent (the November 25, 2026 ping review, from the edge audit's replay of each rule):
# positions carried into expiry day had lost nearly all they would by 11:00, and the 30-minute final still goes out;
# selling at the wrong-way alert would have cost more than holding.
NOT_SENT = {"expiry_first": "Not sent: the 90-minute last-day alert was retired; the 1 PM and 30-minute alerts cover the day.",
            "wrong_way": "Not sent: the wrong-way alert was retired; selling at it would have cost more than holding."}
NO_STOP_NOT_SENT = "Not sent: by the time it went out a stop was set, or the take-profit was gone (or the orders could not be read)."
HOUR_NOT_SENT = ("Not sent: the one-hour alert goes out only for a short-dated option (3 days or less to expiry, or "
                 "the next session) that is down 30% or more. Small red at the hour recovered; that did not.")


def enabled() -> bool:
    return os.environ.get("POSITION_ALERTS_ENABLED", "").lower() == "true"


def floorless_giveback(position: dict) -> bool:
    """Whether this position has the explicitly scoped SPY/QQQ arming exception.

    The account UUID must be configured explicitly. Account names/labels are
    intentionally not used because they are mutable and can be duplicated.
    """
    configured = os.environ.get("POSITION_ALERTS_FLOORLESS_ACCOUNT_ID", "").strip()
    if not configured:
        return False
    try:
        account_id = uuid.UUID(configured)
    except (ValueError, AttributeError):
        return False
    trade = position.get("trade")
    return (position.get("account_id") == account_id
            and trade is not None
            and trade.instrument_type == "option"
            and trade.ticker in {"SPY", "QQQ"})


def hold_enabled() -> bool:
    return enabled() and os.environ.get("POSITION_HOLD_ALERTS", "").lower() == "true"


def wrong_way_enabled() -> bool:
    return enabled() and os.environ.get("POSITION_WRONG_WAY_ALERTS", "").lower() == "true"


def no_exit_enabled() -> bool:
    return enabled() and os.environ.get("POSITION_NO_EXIT_ALERTS", "").lower() == "true"


def deep_red_enabled() -> bool:
    return enabled() and os.environ.get("POSITION_DEEP_RED_ALERTS", "").lower() == "true"


def held_minutes(opened_at: datetime, today: date, minute: int, regular) -> int:
    """Regular-session minutes held at ``minute`` today, counted from the first entry (an entry before the open counts
    from the open). A position from an earlier session has been held past any hour: ``HOLD_MINUTES`` or more."""
    if opened_at.date() < today:
        return max(HOLD_MINUTES, minute - regular[1])
    return minute - max(opened_at.hour * 60 + opened_at.minute, regular[1])


def deep_red_price(mark: dict | None, quote, now: float, since: float) -> tuple[str, float] | None:
    """The price (dollars a contract) the deep-red state is judged on, and its source: the quote midpoint when it can be
    judged, else a last trade from the past ``DEEP_RED_LAST_SECONDS``, else the ask while there is still a bid (a dying
    contract at $0.02 x $0.05 has no midpoint and may not trade for an hour, and it is worth no more than its ask); None
    when none. A dying contract's quote may stand unchanged for a long time, so the ask counts at any age back to
    ``since`` (today's open, or the first buy): yesterday's ask beside this morning's bid proves nothing, and neither does
    an ask a later trade went over. With no bid there is nothing left to sell, so nothing to say."""
    if mark and mark.get("mark") is not None:
        return "quote", float(mark["mark"])
    last, stamp = getattr(quote, "last", None), getattr(quote, "trade_date", None)
    if last and stamp and 0 <= now - stamp / 1000 <= DEEP_RED_LAST_SECONDS:
        return "last_trade", round(float(last) * 100, 6)
    bid, ask = getattr(quote, "bid", None), getattr(quote, "ask", None)
    if bid and ask and ask >= bid > 0 and all(at and since <= at / 1000 <= now + MAX_QUOTE_AGE for at in (quote.bid_date, quote.ask_date)):
        if last and stamp and stamp > quote.ask_date and last > ask:
            return None
        return "ask", round(float(ask) * 100, 6)
    return None


def deep_red_generation(today: date, repeat: int) -> int:
    return today.toordinal() * 100 + repeat


def cut_cross_enabled() -> bool:
    return enabled() and os.environ.get("POSITION_CUT_LINE_ALERTS", "").lower() == "true"


def position_cut(position: dict) -> float | None:
    """The position's cut line (per contract, ``fill_interrupts.cut_line`` on its first buy), or None when the rule does
    not cover it (not ``short_dated`` at the first buy, or no first buy)."""
    from app.engine.fill_interrupts import cut_line  # fill_interrupts reads this module's helpers
    first = position.get("first_entry")
    if not first:
        return None
    return cut_line({**first, "instrument_type": "option", "expiration": position["expiration"]}, [])


def no_stop_enabled() -> bool:
    return enabled() and os.environ.get("POSITION_NO_STOP_ALERTS", "").lower() == "true"


def only_take_profit(orders: list[dict], last4: str | None, trade: Trade, mark: float | None) -> float | None:
    """The lowest take-profit limit (a share's price, as Robinhood quotes it) when every working ``sell_to_close`` for
    this contract in this account is a limit at least ``FAR_PCT`` over ``mark`` (dollars a contract), and there is at
    least one; else None (no sell working, a stop or a market sell working, a limit near or under the mark, no mark)."""
    from app.engine import robinhood_book as rb
    if mark is None or mark <= 0 or trade.expiration is None:
        return None
    key = rb.contract_key(trade.ticker, "option", trade.option_type, trade.strike, trade.expiration.isoformat())
    sells = [o for o in orders if key is not None and o["working"] and o["action"] == "sell_to_close" and o["last4"] == last4
             and rb.contract_key(o["symbol"], o["instrument"], o["option_type"], o["strike"], o["expiry"]) == key]
    if not sells or any(o["price_kind"] != "limit" or o["limit"] is None for o in sells):
        return None
    lowest = min(float(o["limit"]) for o in sells)
    return lowest if lowest * 100 >= mark * (1 + FAR_PCT) - 1e-9 else None


def ratchet_enabled() -> bool:
    return enabled() and os.environ.get("POSITION_RATCHET_PING", "").lower() == "true"


def _utc(stamp: float) -> datetime:
    return datetime.fromtimestamp(stamp, UTC).replace(tzinfo=None)


def _epoch(moment: datetime) -> float:
    return moment.replace(tzinfo=UTC).timestamp()


def _fresh(stamp_ms: int | None, now: float) -> bool:
    return stamp_ms is not None and now - stamp_ms / 1000 <= MAX_QUOTE_AGE


def judged_quote(quote, now: float) -> dict | None:
    """A Tradier option quote per contract: ``mark`` is the midpoint, or None when the quote is
    unfit to judge (wide, crossed, no bid); ``bid`` stays when it is fresh. None when nothing fresh. A zero bid is kept
    whatever its age: nobody is bidding, so the contract is worth $0 to sell, which a last-day alert and the scorecard
    need to say (until 2026-11-08 a stale zero bid read as "no quote", and every worthless expiry went unmeasured)."""
    if quote is None or quote.bid is None:
        return None
    if quote.bid <= 0:
        return {"mark": None, "bid": 0.0, "quoted_at": quote.bid_date / 1000 if quote.bid_date else None}
    if not _fresh(quote.bid_date, now):
        return None
    out = {"mark": None, "bid": round(quote.bid * 100, 2), "quoted_at": quote.bid_date / 1000}
    if quote.ask is None or quote.ask < quote.bid or not _fresh(quote.ask_date, now):
        return out
    mid = (quote.bid + quote.ask) / 2
    if (quote.ask - quote.bid) / mid <= MAX_SPREAD:
        out["mark"], out["ask_at"] = round(mid * 100, 2), quote.ask_date / 1000
    return out


def after_entry(mark: dict, opened_at: datetime) -> bool:
    """Both sides of the quote are from the first buy's minute or later (fill times are New York wall clock, to the
    minute): a quote from before the buy must not use up the once-only cut-line cross."""
    start = opened_at.replace(second=0, microsecond=0, tzinfo=ET).timestamp()
    return min(mark.get("quoted_at") or 0, mark.get("ask_at") or 0) >= start


def anchor(entries) -> str:
    """A position's identity: its first entry fill's source ID. Ties at the same minute break on the
    source ID, never the fill UUID, which a re-import replaces."""
    first = min(entries, key=lambda f: (f.executed_at, f.raw_email_id or "", str(f.id)))
    return first.raw_email_id or str(first.id)


def hold_due(opened_at: datetime, today: date, regular, expires_today: bool) -> int | None:
    """The minute (ET) a position opened today has been held ``HOLD_MINUTES`` regular-session minutes, or None:
    opened another day, due at or after the close, or an expiry alert is due within ``FIRST_GRACE_MINUTES`` of it."""
    if opened_at.date() != today:
        return None
    due = max(opened_at.hour * 60 + opened_at.minute, regular[1]) + HOLD_MINUTES
    if due >= regular[2]:
        return None
    if expires_today:
        close = regular[2]
        if due >= close - FINAL_MINUTES or any(abs(due - at) < FIRST_GRACE_MINUTES for at in (close - FIRST_MINUTES, close - FINAL_MINUTES)):
            return None
    return due


def wrong_way_due(opened_at: datetime, today: date, regular) -> int | None:
    """The minute (ET) a position opened today in the session's first hour is checked for the wrong way, or None."""
    if opened_at.date() != today:
        return None
    entry = opened_at.hour * 60 + opened_at.minute
    if not regular[1] <= entry < regular[1] + OPENING_MINUTES:
        return None
    due = entry + 1 + WRONG_WAY_MINUTES
    return due if due < regular[2] else None


def no_exit_due(opened_at: datetime, today: date, regular) -> int | None:
    """The minute (ET) a position opened today is checked for a working exit order, or None: opened another day, or due
    at or after the close."""
    if opened_at.date() != today:
        return None
    due = max(opened_at.hour * 60 + opened_at.minute, regular[1]) + NO_EXIT_MINUTES
    return due if due < regular[2] else None


def exit_order_working(orders: list[dict], last4: str | None, trade: Trade) -> bool:
    """Whether a ``sell_to_close`` order for this contract is working in this account (``robinhood_fills`` order lines)."""
    from app.engine.robinhood_fills import exit_working  # the order lines' own module matches their contracts
    return exit_working(orders, last4, trade.ticker, trade.option_type, trade.strike, trade.expiration.isoformat())


def read_working_orders(now: float) -> tuple[list[dict], float] | None:
    """Robinhood's working orders and when they were read, from the order-history pass in memory; None when it cannot
    tell (the switch or the feed off, signed out, stale, or an error)."""
    try:
        from app.engine import robinhood_fills
        return robinhood_fills.poller.working(now)
    except Exception:  # noqa: BLE001 - no read means no judgment, never a failed pass
        log.info("No-exit check: order history unreadable", exc_info=True)
        return None


def same_day_due(opened_at: datetime, expiration: date, today: date, regular) -> int | None:
    """The minute (ET) of the 1 PM alert for a position that expires today and was first bought today before noon, or
    None: another day's entry or expiry, an afternoon entry, or a close within ``FINAL_MINUTES`` of it (a half day)."""
    if expiration != today or opened_at.date() != today or opened_at.hour * 60 + opened_at.minute >= MORNING_END:
        return None
    return AFTERNOON_MINUTE if AFTERNOON_MINUTE < regular[2] - FINAL_MINUTES else None


def trading_days_after(calendar, day: date, count: int) -> list[date]:
    """The ``count`` trading days after ``day``, from the market calendar. A day it does not have (it has no later months,
    or is unavailable) counts as a weekday, less the published NYSE closures: New Year's Eve looks past New Year's Day."""
    from app.engine.desk_events import market_closures
    shut = market_closures()
    found, probe = [], day
    while len(found) < count and probe < day + timedelta(days=4 * count + 10):
        probe += timedelta(days=1)
        hours = calendar.hours(probe) if calendar is not None else None
        if hours is None and probe.isoformat() in shut:
            continue
        if any(w[0] == "regular" for w in session_windows(probe, hours)):
            found.append(probe)
    return found


def eve_due(regular) -> int:
    """The minute (ET) of the day-before-expiry alert: 15:30, or ``FINAL_MINUTES`` before an earlier close."""
    return min(EVE_MINUTE, regular[2] - FINAL_MINUTES)


def week_at_risk(positions: list[dict], ahead: list[date]) -> dict:
    """The open long options expiring on one of the ``ahead`` trading days: contracts and their cost basis in dollars."""
    expiring = [p for p in positions if p["expiration"] in ahead]
    return {"contracts": sum(p["contracts"] for p in expiring), "premium": round(sum(p["avg_cost"] * p["contracts"] for p in expiring), 2)}


def underlying_move(ticker: str, opened_at: datetime) -> float | None:
    """The underlying's move over the ``WRONG_WAY_MINUTES`` from the minute after the entry, from today's chart bars
    (a bar's open, else the previous bar's close), or None when a price is missing."""
    try:
        by_time = {int(b["time"]): b for b in ping_images.today_bars(INDEX_UNDERLYING.get(ticker, ticker))}

        def price(at: int) -> float | None:
            if at in by_time:
                return by_time[at]["open"]
            return by_time[at - 60]["close"] if at - 60 in by_time else None

        start = int(opened_at.replace(second=0, microsecond=0, tzinfo=ET).timestamp()) + 60
        first, last = price(start), price(start + WRONG_WAY_MINUTES * 60)
        return None if not first or last is None else last / first - 1
    except Exception:  # noqa: BLE001 - no usable bars means no judgment, never a failed pass
        log.info("Wrong-way check: no usable bars for %s", ticker, exc_info=True)
        return None


def opening_record(db: Session) -> str | None:
    """The owner's closed option trades opened in the session's first hour, held under 30 minutes against two hours or
    more, from the journal; None when either side has fewer than ``RECORD_MIN_TRADES``."""
    rows = db.exec(select(Trade.opened_at, Trade.hold_duration_mins, Trade.realized_pnl)
                   .where(Trade.instrument_type == "option", Trade.status != "open", Trade.realized_pnl.is_not(None),
                          Trade.hold_duration_mins.is_not(None))).all()
    opening = [r for r in rows if 570 <= r.opened_at.hour * 60 + r.opened_at.minute < 570 + OPENING_MINUTES]
    quick = [float(r.realized_pnl) for r in opening if r.hold_duration_mins < QUICK_MINUTES]
    held = [float(r.realized_pnl) for r in opening if r.hold_duration_mins >= LONG_MINUTES]
    if min(len(quick), len(held)) < RECORD_MIN_TRADES:
        return None
    return (f"Your past opening option trades: closed within {QUICK_MINUTES} min, {_side(quick)}; "
            f"held {LONG_MINUTES // 60} h or more, {_side(held)}.")


def _side(pnls: list[float]) -> str:
    return f"{len(pnls)} won {sum(p > 0 for p in pnls) / len(pnls):.0%} ({_money(sum(pnls))})"


def own_trades(db: Session, alert: PositionAlert) -> set:
    """The alert's position as trades now: the id it saved and, since a rebuild or an earlier entry arriving late gives
    the position a new id, any trade holding the entry fill it was anchored in."""
    held = db.exec(select(TradeFill.trade_id).join(Fill, Fill.id == TradeFill.fill_id).where(
        Fill.account_id == alert.account_id, Fill.raw_email_id == alert.source_key, TradeFill.role == "entry")).all()
    return {alert.trade_id, *held}


def _closed_options(db: Session, exclude=()) -> list:
    """The closed long option trades the records read (a short's entry is a ``sell_to_open``: left out), never the
    trades ``exclude``, the alert's own position (``own_trades``), which may have closed between the alert and its send."""
    short = select(TradeFill.trade_id).join(Fill, Fill.id == TradeFill.fill_id).where(TradeFill.role == "entry", Fill.side != "buy_to_open")
    rows = db.exec(select(Trade.id, Trade.opened_at, Trade.closed_at, Trade.expiration, Trade.hold_duration_mins, Trade.realized_pnl,
                          Trade.expired_worthless)
                   .where(Trade.instrument_type == "option", Trade.status.in_(("closed", "expired")), Trade.realized_pnl.is_not(None),
                          Trade.expiration.is_not(None), Trade.closed_at.is_not(None), Trade.id.not_in(short))).all()
    return [r for r in rows if r.id not in exclude]


def short_dated_record(db: Session, exclude=()) -> str | None:
    """The owner's closed options first bought with at most ``SHORT_DATED_DAYS`` calendar days to expiry: closed within
    ``HOLD_MINUTES`` against held ``LONG_MINUTES`` or more (overnight included); None when either side has fewer than
    ``RECORD_MIN_TRADES``."""
    rows = [r for r in _closed_options(db, exclude) if r.hold_duration_mins is not None
            and 0 <= (r.expiration - r.opened_at.date()).days <= SHORT_DATED_DAYS]
    quick = [float(r.realized_pnl) for r in rows if r.hold_duration_mins < HOLD_MINUTES]
    held = [float(r.realized_pnl) for r in rows if r.hold_duration_mins >= LONG_MINUTES]
    if min(len(quick), len(held)) < RECORD_MIN_TRADES:
        return None
    return (f"Your options with {SHORT_DATED_DAYS} days or less to expiry: closed within the hour, {_side(quick)}; "
            f"held {LONG_MINUTES // 60} h or more, {_side(held)}.")


def morning_record(db: Session, exclude=()) -> str | None:
    """The owner's closed same-day options first bought before noon: closed by 13:00 (that minute included: the 1 PM
    alert would not have found it open) against still open after it; None when either side has fewer than
    ``RECORD_MIN_TRADES``."""
    def out_by_one(r) -> bool:
        return r.closed_at.date() == r.expiration and r.closed_at.hour * 60 + r.closed_at.minute <= AFTERNOON_MINUTE
    rows = [r for r in _closed_options(db, exclude)
            if r.expiration == r.opened_at.date() and r.opened_at.hour * 60 + r.opened_at.minute < MORNING_END]
    by_one = [float(r.realized_pnl) for r in rows if out_by_one(r)]
    after = [float(r.realized_pnl) for r in rows if not out_by_one(r)]
    if min(len(by_one), len(after)) < RECORD_MIN_TRADES:
        return None
    return f"Your same-day options bought before noon: closed by 1 PM, {_side(by_one)}; still open after 1 PM, {_side(after)}."


def carry_record(db: Session, exclude=()) -> str | None:
    """The owner's closed options bought before their expiration day and still open on it (closed that day, or expired):
    how many, how many expired worthless, and their total; None under ``RECORD_MIN_TRADES``."""
    rows = [r for r in _closed_options(db, exclude) if r.opened_at.date() < r.expiration <= r.closed_at.date()]
    if len(rows) < RECORD_MIN_TRADES:
        return None
    return (f"Your record carrying an option into its expiration day: {len(rows)} trades, "
            f"{sum(1 for r in rows if r.expired_worthless)} expired worthless, {_money(sum(float(r.realized_pnl) for r in rows))}.")


def not_sent(alert: PositionAlert, facts: dict | None) -> str | None:
    """Why this alert stays off the phone, or None when it goes out. The one-hour alert is sent only with its
    short-dated, deep-red words (``hold_facts`` found the days to expiry)."""
    if alert.kind == "hold_hour" and (facts or {}).get("days") is None:
        return HOUR_NOT_SENT
    if alert.kind == "no_stop" and (facts or {}).get("take_profit") is None:
        return NO_STOP_NOT_SENT
    return NOT_SENT.get(alert.kind)


def hold_facts(db: Session, alert: PositionAlert, now: float) -> dict:
    """What a one-hour message says when the position is short-dated and deep red: the calendar days to expiry and the
    owner's record. Empty for any other position, and then the alert is not sent (``not_sent``); a failure reads as empty."""
    from app.engine.fill_interrupts import short_dated
    facts = {"days": None, "record": None}
    try:
        if alert.gain_pct is None or alert.gain_pct > DEEP_RED_PCT + 1e-9:  # exactly 30% down counts, whatever the float says
            return facts
        own = own_trades(db, alert)
        expiration = db.exec(select(Trade.expiration).where(Trade.id.in_(own), Trade.expiration.is_not(None))).first()
        if expiration is None:
            return facts
        today = datetime.fromtimestamp(now, ET).date()
        days = (expiration - today).days
        if short_dated(today, expiration):
            facts["days"] = days
            facts["record"] = short_dated_record(db, own)
    except Exception:  # noqa: BLE001 - the alert matters more than its extras
        log.warning("One-hour facts skipped", exc_info=True)
    return facts


def morning_facts(db: Session, alert: PositionAlert) -> dict:
    """What a 1 PM message says beyond the alert row: the owner's record. None never holds the alert back."""
    facts = {"record": None}
    try:
        facts["record"] = morning_record(db, own_trades(db, alert))
    except Exception:  # noqa: BLE001 - the alert matters more than its extras
        log.warning("1 PM facts skipped", exc_info=True)
    return facts


def wrong_way_facts(db: Session, alert: PositionAlert) -> dict:
    """What a wrong-way message says beyond the alert row: the underlying's move and the owner's record. Either may be
    None; neither holds the alert back."""
    facts = {"move": None, "record": None}
    try:
        # The first entry fill by the position's anchor: a trade rebuild since the alert leaves its trade id stale.
        first = db.exec(select(Fill.ticker, Fill.executed_at).where(
            Fill.account_id == alert.account_id, Fill.raw_email_id == alert.source_key)).first() \
            or db.exec(select(Trade.ticker, Trade.opened_at).where(Trade.id == alert.trade_id)).first()
        if first is not None:
            facts["move"] = underlying_move(first[0], first[1])
        facts["record"] = opening_record(db)
    except Exception:  # noqa: BLE001 - the alert matters more than its extras
        log.warning("Wrong-way facts skipped", exc_info=True)
    return facts


def cut_answered(db: Session, alert_ids: list, symbol: str | None = None, since: datetime | None = None) -> bool:
    """Whether he said he is cutting: I cut it on one of these alerts (``telegram_replies._cut``'s Exiting decision
    entry), or an Exiting decision on the desk for ``symbol`` logged since ``since`` (naive UTC), as the alert scorecard
    counts one (``alert_scorecard._answers``)."""
    from app.models import DayJournalEntry
    if not alert_ids:
        return False
    rows = db.exec(select(DayJournalEntry.text).where(DayJournalEntry.operation_id.in_([f"telegram-cut-{a}" for a in alert_ids]))).all()
    if any((text or "").startswith("Exiting") for text in rows):
        return True
    if symbol and since is not None:
        desk = db.exec(select(DayJournalEntry.text).where(
            DayJournalEntry.kind == "decision", DayJournalEntry.symbol == symbol, DayJournalEntry.created_at >= since,
            DayJournalEntry.operation_id.not_like("telegram-cut-%"))).all()
        return any((text or "").startswith("Exiting") for text in desk)
    return False


def deep_red_facts(db: Session, alert: PositionAlert) -> dict:
    """The cut line and first buy for a ``deep_red`` message, how long it has been held, and which repeat this is."""
    facts = cut_facts(db, alert)
    try:
        first = db.exec(select(Fill).where(Fill.account_id == alert.account_id, Fill.raw_email_id == alert.source_key)).first()
        if first is not None:
            facts["first_price"] = float(first.price)
            facts["held"] = _held_words(first.executed_at, alert.detected_at.replace(tzinfo=UTC).astimezone(ET).replace(tzinfo=None))
        facts["repeat"] = alert.generation % 100
    except Exception:  # noqa: BLE001 - the alert matters more than its extras
        log.warning("Deep-red facts skipped", exc_info=True)
    return facts


def _held_words(opened: datetime, now: datetime) -> str:
    """'1h 35m' the same day, else 'since Tue'."""
    if opened.date() != now.date():
        return f"since {opened:%a}"
    minutes = max(0, int((now - opened).total_seconds() // 60))
    return f"{minutes // 60}h {minutes % 60:02d}m" if minutes >= 60 else f"{minutes}m"


def cut_facts(db: Session, alert: PositionAlert) -> dict:
    """The cut line a ``cut_cross`` alert crossed, from its position's first buy (its anchor), for the message."""
    from app.engine.fill_interrupts import cut_line
    first = db.exec(select(Fill).where(Fill.account_id == alert.account_id, Fill.raw_email_id == alert.source_key)).first()
    if first is None or first.expiration is None:
        return {}
    cut = cut_line({"side": first.side, "price": float(first.price), "executed_at": first.executed_at,
                    "instrument_type": "option", "expiration": first.expiration}, [])
    return {} if cut is None else {"cut": cut}


def giveback_record(db: Session) -> str | None:
    """The owner's closed long option trades (``exit_habits.long_rows``, as /proof reads them) whose option path peaked
    at the give-back arming rule (``ARM_PCT`` of cost and ``ARM_DOLLARS``), split into closed green and closed red. Trades
    without path data, and flat ones, are left out; None when either side has fewer than ``RECORD_MIN_TRADES``."""
    trades = db.exec(select(Trade).where(Trade.instrument_type == "option", Trade.status.in_(("closed", "expired")))).all()
    if not trades:
        return None
    fills_of: dict = {}
    for row in db.exec(select(TradeFill.trade_id, TradeFill.role, Fill.id, Fill.side, Fill.executed_at)
                       .join(Fill, Fill.id == TradeFill.fill_id).where(TradeFill.trade_id.in_([t.id for t in trades]))).all():
        fills_of.setdefault(row.trade_id, []).append({"id": row.id, "role": row.role, "side": row.side, "executed_at": row.executed_at})
    peaked = [r["realized_pnl"] for r in exit_habits.long_rows(db, trades, fills_of)
              if r["realized_pnl"] is not None and r["peak_pct"] is not None and r["peak_dollars"] is not None
              and r["peak_pct"] >= ARM_PCT * 100 and r["peak_dollars"] >= ARM_DOLLARS]
    green, red = [p for p in peaked if p > 0], [p for p in peaked if p < 0]
    if min(len(green), len(red)) < RECORD_MIN_TRADES:
        return None
    return (f"Your record from a green peak: closed green {len(green)} of {len(green) + len(red)} ({_money(sum(green))}), "
            f"closed red {len(red)} ({_money(sum(red))}).")


def giveback_facts(db: Session) -> dict:
    """What a give-back message says beyond the alert row: the owner's record. None never holds the alert back."""
    facts = {"record": None}
    try:
        facts["record"] = giveback_record(db)
    except Exception:  # noqa: BLE001 - the alert matters more than its extras
        log.warning("Give-back facts skipped", exc_info=True)
    return facts


PRACTICE = {"giveback": "respond_to_giveback_15m", "hold_hour": "no_trade_after_hour_red"}


def practice_line(db: Session, alert: PositionAlert) -> str | None:
    """The practice goal's sentence when this alert tests the active goal (``practice_goal.ping_line``, as of the
    detection day); None, never an error, otherwise."""
    if alert.kind not in PRACTICE:
        return None
    try:
        return practice_goal.ping_line(db, PRACTICE[alert.kind], datetime.fromtimestamp(_epoch(alert.detected_at), ET).date())
    except Exception:  # noqa: BLE001 - the alert matters more than its extras
        log.warning("Practice line skipped", exc_info=True)
        return None


def open_positions(db: Session) -> list[dict]:
    """Every open long option with what is still held, anchored in its first entry fill."""
    trades = db.exec(select(Trade).where(Trade.status == "open", Trade.instrument_type == "option",
                                         Trade.expiration.is_not(None))).all()
    if not trades:
        return []
    rows = db.exec(select(TradeFill.trade_id, TradeFill.role, Fill.id, Fill.side, Fill.contracts, Fill.price, Fill.executed_at,
                          Fill.raw_email_id)
                   .join(Fill, Fill.id == TradeFill.fill_id).where(TradeFill.trade_id.in_([t.id for t in trades]))).all()
    by_trade: dict = {}
    for row in rows:
        by_trade.setdefault(row.trade_id, []).append(row)
    out = []
    for trade in trades:
        # The reconstructor's order (``fill_interrupts._order``): ties in a minute break on the source ID, never the fill
        # UUID, so the first buy here is the one the cut-line ping named.
        fills = sorted(by_trade.get(trade.id, []), key=lambda f: (f.executed_at, 0 if f.side in OPEN_SIDES else 1,
                                                                  f.raw_email_id or str(f.id)))
        entries = [f for f in fills if f.role == "entry"]
        lots = open_lots([{"id": f.id, "side": f.side, "contracts": f.contracts, "price": f.price, "executed_at": f.executed_at}
                          for f in fills])
        if not entries or not lots["open"] or lots["avg_cost"] is None or lots["direction"] != "long":
            continue  # nothing held, or a short: these alerts judge long premium only
        out.append({
            "trade": trade, "account_id": trade.account_id, "source_key": anchor(entries), "opened_at": entries[0].executed_at,
            "entry_keys": [f.raw_email_id or str(f.id) for f in entries],
            "contract": contract_label(trade.ticker, "option", trade.option_type, trade.strike, trade.expiration),
            "occ": occ_symbol(trade.ticker, trade.expiration, trade.option_type or "", float(trade.strike)),
            "contracts": lots["open"], "avg_cost": lots["avg_cost"], "expiration": trade.expiration,
            "sold": sum(float(f.contracts) for f in fills if f.role == "exit"),  # read by the paper auto-exit (paper_cut)
            # The first buy, for the cut line (``fill_interrupts.cut_line``) the morning glance and the cut-line cross read.
            "first_entry": {"side": entries[0].side, "price": float(entries[0].price), "executed_at": entries[0].executed_at},
        })
    return out


def breakeven_floors(db: Session, positions: list[dict]) -> dict:
    """Each position (``open_positions``) whose give-back watch has armed on its current cost basis: its cost in dollars
    per contract, keyed by trade id. The desk draws it as the breakeven floor on the Contract chart; a new basis (bought
    more) shows nothing until the loop arms it again."""
    if not positions:
        return {}
    watches = db.exec(select(PositionWatch).where(PositionWatch.armed_at.is_not(None),
                                                  PositionWatch.source_key.in_({p["source_key"] for p in positions}))).all()
    armed = {(w.account_id, w.source_key): w for w in watches}
    out = {}
    for p in positions:
        watch = armed.get((p["account_id"], p["source_key"]))
        if watch is not None and abs(watch.avg_cost - p["avg_cost"]) <= 0.01 and p["contracts"] <= watch.contracts + 1e-9:
            out[p["trade"].id] = round(p["avg_cost"], 2)
    return out


def _money(value: float | None) -> str:
    if value is None:
        return "?"
    return f"{'+' if value >= 0 else '-'}${abs(value):,.0f}"


def _pct(value: float | None) -> str:
    return "?" if value is None else f"{value * 100:+.0f}%"


def _premium(per_contract: float | None) -> str:
    return "?" if per_contract is None else f"${per_contract / 100:,.2f}"


def _count(contracts: float) -> str:
    n = f"{contracts:g}"
    return f"{n} contract{'' if contracts == 1 else 's'}"


def _bid_text(alert: PositionAlert) -> str:
    """The option's price when there is no midpoint to judge; a zero bid is said as what it is."""
    if alert.bid is None:
        return "no live quote right now"
    if alert.bid <= 0:
        return "no bids: worth $0 to sell now"
    return f"bid {_premium(alert.bid)}, too thin to price at a midpoint"


STRIKE = re.compile(r"\s(\d+(?:\.\d+)?)([CP])$")


def at_expiry(alert: PositionAlert, last: float | None, when: str = "at expiry") -> str:
    """What the contract is worth ``when`` if the underlying stays at ``last``: its intrinsic value from the strike, for
    the last-day and day-before alerts, where a worthless contract's bid is often stale or absent. Empty without a last
    price or a readable strike (an index option's proxy is on another scale, so its sender passes no price)."""
    found = STRIKE.search(alert.contract or "")
    if last is None or not found:
        return ""
    strike, call = float(found.group(1)), found.group(2) == "C"
    symbol = (alert.contract or "").split(" ")[0]
    gap = last - strike
    intrinsic = max(0.0, gap if call else -gap) * 100 * float(alert.contracts or 0)
    where = (f"{symbol} {last:,.2f} is {abs(gap):,.2f} {'above' if gap > 0 else 'below'} the {strike:g} strike" if gap
             else f"{symbol} {last:,.2f} is at the {strike:g} strike")
    worth = f"worth about ${intrinsic:,.0f} {when}" if intrinsic >= 1 else f"worth $0 {when}"
    return f" {where}: {worth} if it stays here."


def read_underlying(symbols: list[str]) -> dict[str, float]:
    """The underlyings' last prices from the chart feed's quote read, for a last-day message; {} when it cannot be read,
    so the alert goes without the line rather than not at all."""
    try:
        from app.engine.chart_feed import chart_feed
        rows, _, _ = chart_feed.quote_rows(symbols)
    except Exception as exc:  # noqa: BLE001 - a feed outage never holds an alert
        log.info("Open-trade alerts: no underlying quote: %s", exc)
        return {}
    return {r["symbol"]: r["last"] for r in rows if isinstance(r.get("last"), (int, float)) and r["last"] > 0}


def _short(contract: str | None) -> str:
    """'SPY 590C' from 'SPY 11/26/26 590C': the lock screen has room for about 50 characters, and the alert says the
    days left in words, so the date is left out of the title."""
    parts = (contract or "").split(" ")
    return f"{parts[0]} {parts[-1]}" if len(parts) >= 3 else (contract or "")


def _pnl(alert: PositionAlert) -> str:
    """'-$335 (-35%)', or what stands in for it without a midpoint."""
    if alert.mark is None:
        return "no bids" if alert.bid is not None and alert.bid <= 0 else "no quote"
    return f"{_money(alert.gain)} ({_pct(alert.gain_pct)})"


def _held(alert: PositionAlert) -> str:
    """'5 contracts, bid $1.20 vs your $1.90': what he would sell into, against what he paid."""
    if alert.mark is None:
        return f"{_count(alert.contracts)}, {_bid_text(alert)}"
    cost = f" vs your {_premium(alert.avg_cost)}" if alert.avg_cost is not None else ""
    return f"{_count(alert.contracts)}, bid {_premium(alert.bid)}{cost}"


def _lines(*parts: str | None) -> str:
    return "\n".join(p.strip() for p in parts if p and p.strip())


def _base_message(alert: PositionAlert, close_label: str | None = None, minutes_left: int | None = None,
                  facts: dict | None = None) -> tuple[str, str, int]:
    """Title, body and ntfy priority for one alert. Written for the lock screen (Nov 26, 2026): Telegram shows the bot's
    name as the notification's title and then about 80-160 characters of the text, so the title (the text's first line)
    carries the contract, the money and the decision, and the body's first line the one fact that makes the case. The
    reply buttons (Cut it, Holding) are the call to action, so no line repeats it."""
    facts = facts or {}
    name, pnl, held = _short(alert.contract), _pnl(alert), _held(alert)
    record = facts.get("record")
    expiry = at_expiry(alert, facts.get("underlying"))
    if alert.kind == "wrong_way":
        side = "put" if (alert.contract or "").endswith("P") else "call"
        ticker = (alert.contract or "").split(" ")[0]
        symbol = f"{INDEX_UNDERLYING[ticker]} (for {ticker})" if ticker in INDEX_UNDERLYING else ticker
        move = facts.get("move")
        moved = (f"{symbol} {'down' if move < 0 else 'up'} {abs(move) * 100:.2f}% in the {WRONG_WAY_MINUTES} min after "
                 f"your entry, against your {side}." if move is not None
                 else f"{symbol} moved against your {side} in the {WRONG_WAY_MINUTES} min after your entry.")
        return f"{name} {pnl}, going the wrong way. Cut?", _lines(moved, held + ".", record), 4
    if alert.kind == "expiry_eve":
        when = facts.get("expires") or "tomorrow"
        risk = facts.get("week")
        risk = (f"Expiring this week: {_count(risk['contracts'])}, ${risk['premium']:,.0f} premium at risk."
                if risk and risk["contracts"] else "")
        mine = record if record and (alert.gain is None or alert.gain < 0) else None
        return (f"{name} {pnl}, expires {when}",
                _lines(at_expiry(alert, facts.get("underlying"), f"at expiry {when}"), held + ".", risk, mine), 4)
    if alert.kind == "same_day_1pm":
        return f"{name} {pnl} at 1 PM, expires today. Cut?", _lines(expiry, held + ". Bought this morning.", record), 4
    if alert.kind == "cut_cross":
        cut = facts.get("cut")
        line = f"past your cut line ${cut / 100:,.2f}" if cut is not None else "past your cut line"
        rule = "Your rule: 30% under the first buy is out."
        when = alert.crossed_at.replace(tzinfo=UTC).astimezone(ET) if alert.crossed_at else None
        evidence = f"Quote midpoint reached the line at {when:%H:%M} ET." if when else "Quote midpoint reached the line."
        if alert.cross_source in ("last_trade", "minute_bar") and when:
            source = "Last trade" if alert.cross_source == "last_trade" else "Minute bar low"
            level = f"your ${cut / 100:,.2f} cut line" if cut is not None else "your cut line"
            earlier = "Earlier cross. " if alert.crossed_at.replace(second=0, microsecond=0) < alert.detected_at.replace(second=0, microsecond=0) else ""
            return (f"{name} crossed {level} at {when:%H:%M} ET.",
                    _lines(f"{earlier}{source}: {_premium(alert.cross_price)} at {when:%b %d %H:%M} ET.", held + ".", rule), 4)
        return f"{name} {pnl}, {line}. Cut it.", _lines(held + ".", rule, evidence), 4
    if alert.kind == "deep_red":
        cut, first, repeat = facts.get("cut"), facts.get("first_price"), facts.get("repeat") or 0
        price = alert.cross_price
        down = f"{(price / first - 1) * 100:+.0f}% from your first buy" if price is not None and first else "past your cut line"
        if alert.cross_source == "ask" and price is not None and first:
            down = f"at least {int((1 - price / first) * 100)}% under your first buy"
        held_for = f", held {facts['held']}" if facts.get("held") else ""
        again = f" (reminder {repeat + 1})" if repeat else ""
        source = ("" if alert.cross_source == "quote" else f"Bid {_premium(alert.bid)}, ask {_premium(price)}, no recent trade. "
                  if alert.cross_source == "ask" else f"Last trade {_premium(price)} (the quote is too wide to judge). ")
        line = f"Your cut line ${cut / 100:,.2f}" if cut is not None else "Your cut line"
        return (f"{name} {down}{held_for}. Cut it.{again}",
                _lines(f"{source}{line}: 30% under the first buy, held past the hour, is out. {held}.",
                       f"Next reminder in {DEEP_RED_REPEAT_MINUTES} min while it stays under, until you sell."), 5)
    if alert.kind == "no_exit":
        return (f"{name}: no sell order set, {pnl}",
                _lines(f"Bought {NO_EXIT_MINUTES} min ago, {held}. Nothing working on Robinhood: set your stop and target "
                       f"now, while it is calm."), 4)
    if alert.kind == "no_stop":
        cut, tp = facts.get("cut"), facts.get("take_profit")
        stop = f"a stop at your cut line ${cut / 100:,.2f}" if cut is not None else "a stop"
        split = " (or split: keep it on some, stop the rest)" if alert.contracts >= 2 else ""
        return (f"{name} {pnl}: only a take-profit{f' at ${tp:,.2f}' if tp is not None else ''} is set",
                _lines(f"Nothing sells if it drops. Robinhood holds your contracts for one sell: swap it for {stop}{split}. "
                       f"{held}."), 4)
    if alert.kind == "hold_hour":
        if facts.get("days") is not None and alert.gain_pct is not None:
            days = facts["days"]
            left = "expires today" if days == 0 else "expires tomorrow" if days == 1 else f"expires in {days} days"
            worth = f"Worth ${alert.mark * alert.contracts:,.0f} now." if alert.mark is not None else None  # the salvage, in dollars
            return f"{name} {pnl} an hour in, {left}. Cut?", _lines(held + ".", worth, record), 4
        return f"{name} {pnl}, open an hour", _lines(held + "."), 4
    if alert.kind == "ratchet":
        return (f"{name} {pnl}. Stop to breakeven {_premium(alert.avg_cost)}?",
                _lines(f"A stop at your cost keeps this winner from going red. {held}."), 4)
    if alert.kind == "giveback":
        return (f"{name} gave back: {_money(alert.peak_gain)} → {_money(alert.gain)}. Take it?",
                _lines(f"Peak {_money(alert.peak_gain)} ({_pct(alert.peak_gain_pct)}), now {pnl}. {held}.", record), 4)
    when = f"The market closes at {close_label}." if close_label else ""
    if alert.kind == "expiry_first":
        return f"{name} {pnl}, expires today", _lines(expiry, held + ".", when), 4
    left = f"{minutes_left} min" if minutes_left is not None else "Under 30 min"
    return f"{name}: {left} left, {pnl}. Sell?", _lines(expiry, held + ".", when), 5


def message(alert: PositionAlert, close_label: str | None = None, minutes_left: int | None = None,
            facts: dict | None = None, since: str | None = None, practice: str | None = None) -> tuple[str, str, int]:
    """``since`` is the position's "Since you entered: …" line from its thesis object (``trader_context.phone_line``),
    kept only when it carries a saved plan (without one it says nothing he acts on); ``practice`` the week's
    practice-goal sentence (``practice_line``). The since-entry peer context goes last, below a blank line, where only
    an opened message shows it."""
    title, body, priority = _base_message(alert, close_label, minutes_left, facts)
    if alert.gain is not None:  # red or green at a glance in a stack of notifications
        title = ("🔴 " if alert.gain < 0 else "🟢 ") + title
    context = position_alert_context.phone_text(alert.context_snapshot_json)
    plan = since if since and "plan: " in since else None
    return (title, body + ("\n" + plan if plan else "") + ("\n" + practice if practice else "")
            + ("\n\n" + context if context else ""), priority)


def since_line(db: Session, alert: PositionAlert, now: float) -> str | None:
    """The thesis and time-held line for the alert's position (database and the frozen Radar snapshot only), or None
    when the trade that fired it is gone (a rebuild)."""
    from app.engine import trader_context
    trade = db.get(Trade, alert.trade_id)
    if trade is None or trade.account_id != alert.account_id:
        return None
    return trader_context.phone_line(db, trade, now, alert.context_snapshot_json)


def desk_path(db: Session, alert: PositionAlert) -> str:
    """The Copilot desk on this position (docs/copilot-lab.md § Where a ping opens): it opens on the ping card (``card``:
    the alert's own id) with Close, Trim and Set stop first, the conversation behind it the plan's when a plan card saved
    the position's plan (its oldest linked capture, as the Plans card reads it), else the symbol's."""
    from app.engine import capture_links, plan_nudges  # plan_nudges imports this module
    linked = capture_links.for_trade(db, alert.trade_id)  # a rebuilt trade id finds none: the symbol still opens
    if linked:
        capture = min(linked, key=lambda c: c.received_at)
        investigation = plan_nudges._investigation(capture)
        if investigation is None:
            stop = db.exec(select(PlanTimeStop).where(PlanTimeStop.client_id == capture.client_id)
                           .order_by(PlanTimeStop.created_at.desc())).first()
            investigation = stop.investigation_id if stop else None
        if investigation:
            return "/copilot-lab?" + urlencode({"investigation": investigation, "card": f"alert:{alert.id}"})
    return "/copilot-lab?" + urlencode({"symbol": (alert.contract or "").split(" ")[0], "card": f"alert:{alert.id}"})


ASK_KIND = {"giveback": "Give-back alert", "hold_hour": "One-hour alert", "expiry_first": "Expires-today alert",
            "expiry_final": "30-minutes-left alert", "expiry_eve": "Day-before-expiry alert", "wrong_way": "Wrong-way alert",
            "no_exit": "No-exit-order alert", "same_day_1pm": "1 PM same-day alert",
            "cut_cross": "Cut-line alert", "ratchet": "Breakeven-stop alert", "deep_red": "Deep-red alert"}


def ask_context(alert: PositionAlert) -> str:
    """Ask copilot's context on the trade page opened from this alert: what the alert saw (docs/copilot-lab.md § Review
    a trade or position), at most 300 characters."""
    was = f"was {_money(alert.peak_gain)}, " if alert.kind == "giveback" and alert.peak_gain is not None else ""
    now = f"now {_money(alert.gain)}" if alert.mark is not None else "no live quote"
    return (f"Review this position: {alert.trade_id}. {ASK_KIND.get(alert.kind, 'Position alert')} at "
            f"{_clock_label(_minute_of(_epoch(alert.detected_at)))}: {was}{now}.")[:300]


ANSWER_ACTIONS = (("Prompted review", "prompted_review"), ("Already aware", "already_aware"))


def answer_path(alert: PositionAlert, rating: str) -> str:
    """The trade page on this alert; with ``answer`` the page saves that feedback once (alert_feedback.save) on open."""
    return f"/trades/{alert.trade_id}?" + urlencode({"alert": alert.id, "answer": rating})


def _links(db: Session, alert: PositionAlert) -> tuple[str, tuple[tuple[str, str], ...]]:
    """Where the ping opens, and its action links. While Copilot Lab is on the tap (and ntfy's Open app) opens the
    desk's ping card for the position, with no links of its own (the Robinhood link follows, ``robinhood_link``). With
    the lab off the tap opens the trade page and the two links are the answer buttons, which open the trade page on
    the alert with the feedback saved (ntfy shows three actions: Open app and these two). A desk link that cannot be
    built falls back to the trade page and the answers, so it never holds back the alert."""
    trade = f"/trades/{alert.trade_id}?alert={alert.id}"
    answers = tuple((label, answer_path(alert, rating)) for label, rating in ANSWER_ACTIONS)
    if os.environ.get("COPILOT_ENABLED") != "true":
        return trade, answers
    try:
        with Session(db.get_bind()) as own:  # its own session: a failed read cannot abort the alert's transaction
            card = desk_path(own, alert)
            # No survey links: the ping's Robinhood link (``robinhood_link``) is where he acts, and on Telegram Cut it /
            # Holding answer it without opening anything (``telegram_replies.cut_buttons``). What he did is still
            # measured from his fills (the alert scorecard).
            return card, ()
    except Exception:  # noqa: BLE001 - the alert matters more than where it opens
        log.warning("Desk link skipped for a position alert", exc_info=True)
        return trade, answers


TICKER = re.compile(r"[A-Z]{1,5}(\.[A-Z])?")


def robinhood_link(db: Session, alert: PositionAlert) -> tuple[str, str] | None:
    """One tap from the ping to the position in Robinhood. The contract itself (``robinhood.com/options/<id>``) when the
    Robinhood read feed's last healthy read holds it in this account: the owner allowed that one id into this link on
    Nov 24, 2026 (docs/robinhood-read-feed.md). Otherwise its stock's page (``robinhood.com/stocks/<ticker>``), where
    the option position is listed. Both open in the Robinhood app when installed. Only for a Robinhood account (its
    ``broker`` is empty or ``robinhood``); an index option (SPXW) has no stock page, so it gets only the contract link."""
    from app.models import Account, Trade
    url = robinhood_url(db.get(Account, alert.account_id), db.get(Trade, alert.trade_id), (alert.contract or "").split(" ")[0])
    return ("Robinhood", url) if url else None


def robinhood_url(account, trade, ticker: str) -> str | None:
    """``robinhood_link``'s address for a position in ``account`` (``trade`` may be None), also the desk's Right now
    Robinhood link."""
    from app.engine import robinhood_book
    if account is None or (account.broker or "robinhood") != "robinhood" or not TICKER.fullmatch(ticker):
        return None
    if trade is not None and trade.instrument_type == "option":
        url = robinhood_book.option_link(account.last4, trade.ticker, trade.option_type, trade.strike,
                                         trade.expiration.isoformat() if trade.expiration else None)
        if url:
            return url
    if ticker in INDEX_UNDERLYING:
        return None
    return f"https://robinhood.com/stocks/{ticker}"


def _minute_of(stamp: float) -> int:
    moment = datetime.fromtimestamp(stamp, ET)
    return moment.hour * 60 + moment.minute


def _clock_label(minute: int) -> str:
    hour, rest = divmod(minute, 60)
    return f"{(hour - 1) % 12 + 1}:{rest:02d} {'AM' if hour < 12 else 'PM'}"


def _surely_unsent(exc: ntfy.NtfyError) -> bool:
    """True when the push certainly never reached ntfy: not configured, refused with a status, or no connection."""
    cause = exc.__cause__
    return cause is None or isinstance(cause, (httpx.ConnectError, httpx.ConnectTimeout))


class PositionAlerts:
    def __init__(self, engine, calendar=None, *, clock: Callable[[], float] = time.time, quotes=get_quotes_once, underlying=None,
                 orders=None):
        self.engine = engine
        self.calendar = calendar
        self.clock = clock
        self.quotes = quotes
        self.underlying = underlying or read_underlying  # the underlyings' last prices, for what a contract is worth at expiry
        self.orders = orders or read_working_orders  # Robinhood's working orders, for the no-exit-order check
        self._last_run = 0.0

    def run(self) -> None:
        now = self.clock()
        if now - self._last_run < RUN_SECONDS:
            return
        self._last_run = now
        moment = datetime.fromtimestamp(now, ET)
        today, minute = moment.date(), moment.hour * 60 + moment.minute
        hours = self.calendar.hours(today) if self.calendar is not None else None
        regular = next((w for w in session_windows(today, hours) if w[0] == "regular"), None)
        if regular is None or not regular[1] <= minute < regular[2]:
            return
        from app.engine import provisional_alerts
        provisional_alerts.reanchor(self.engine, now)  # an early ping joins its journal position before anything is judged
        with Session(self.engine) as db:
            positions = open_positions(db)
        if not positions:
            return
        quotes = self._quotes(positions)
        marks = {s: m for s, q in quotes.items() if (m := judged_quote(q, now))}
        found = []
        eve = eve_due(regular)
        tomorrow = (next(iter(trading_days_after(self.calendar, today, 1)), None) if eve <= minute < eve + FIRST_GRACE_MINUTES
                    else None)
        with Session(self.engine) as db:
            for position in positions:
                mark = marks.get(position["occ"])
                found.extend(self._judge(db, position, mark, today, minute, regular, now, quotes.get(position["occ"])))
                if tomorrow is not None and position["expiration"] == tomorrow:
                    found.append(self._alert(position, "expiry_eve", 0, mark, *self._gain(position, mark), None, now))
            if no_exit_enabled():
                found.extend(self._no_exit(db, positions, marks, today, minute, regular, now))
            if no_stop_enabled():
                found.extend(self._no_stop(db, positions, marks, now))
            db.commit()
        for alert in found:
            self._record(alert, regular=regular)
        if paper_cut.enabled():
            try:
                paper_cut.record_pass(self.engine, positions, marks, now)
            except Exception:  # noqa: BLE001 - a paper test never takes the alerts down
                log.warning("Paper auto-exit pass failed", exc_info=True)

    def _quotes(self, positions: list[dict]) -> dict:
        try:
            return self.quotes(sorted({p["occ"] for p in positions if p["occ"]}))
        except TradierError as exc:
            log.info("Open-trade alerts: no option quotes this pass: %s", exc)
            return {}

    @staticmethod
    def _gain(position: dict, mark: dict | None) -> tuple[float | None, float | None]:
        price, held, cost = (mark["mark"] if mark else None), position["contracts"], position["avg_cost"]
        if price is None:
            return None, None
        return round((price - cost) * held, 2), (price - cost) / cost

    def _judge(self, db: Session, position: dict, mark: dict | None, today: date, minute: int, regular, now: float, quote=None) -> list[PositionAlert]:
        found = []
        held, cost = position["contracts"], position["avg_cost"]
        price = mark["mark"] if mark else None
        gain, gain_pct = self._gain(position, mark)
        watch = db.exec(select(PositionWatch).where(PositionWatch.account_id == position["account_id"],
                                                    PositionWatch.source_key == position["source_key"])).first()
        if watch is None:
            watch = PositionWatch(account_id=position["account_id"], source_key=position["source_key"], contracts=held, avg_cost=cost)
            db.add(watch)
        elif held > watch.contracts + 1e-9 or abs(cost - watch.avg_cost) > 0.01:
            # A new cost basis (bought more, or a sale left differently priced lots): a new arming.
            watch.generation += 1
            watch.peak_mark = watch.peak_at = watch.armed_at = None
        watch.contracts, watch.avg_cost, watch.updated_at = held, cost, _utc(now)
        if price is not None:
            if watch.peak_mark is None or price > watch.peak_mark:
                watch.peak_mark, watch.peak_at = price, _utc(now)
            if watch.armed_at is None:
                if gain_pct >= ARM_PCT and (floorless_giveback(position) or gain >= ARM_DOLLARS):
                    watch.armed_at = _utc(now)
            elif gain_pct <= FIRE_PCT:
                found.append(self._alert(position, "giveback", watch.generation, mark, gain, gain_pct, watch, now))
            if watch.armed_at is not None and gain_pct >= RATCHET_PCT and ratchet_enabled():
                found.append(self._alert(position, "ratchet", watch.generation, mark, gain, gain_pct, watch, now))
        if position["expiration"] == today:
            close = regular[2]
            first = close - FIRST_MINUTES
            kind = ("expiry_final" if minute >= close - FINAL_MINUTES
                    else "expiry_first" if first <= minute < first + FIRST_GRACE_MINUTES else None)
            if kind is not None:
                found.append(self._alert(position, kind, 0, mark, gain, gain_pct, None, now))
        due = same_day_due(position["opened_at"], position["expiration"], today, regular)
        # Once per contract and account: it expires today, so an earlier entry fill arriving late (a new anchor) cannot
        # send it again.
        if due is not None and due <= minute < due + FIRST_GRACE_MINUTES and db.exec(select(PositionAlert.id).where(
                PositionAlert.account_id == position["account_id"], PositionAlert.contract == position["contract"],
                PositionAlert.kind == "same_day_1pm", PositionAlert.delivery != "expired")).first() is None:
            found.append(self._alert(position, "same_day_1pm", 0, mark, gain, gain_pct, None, now))
        if deep_red_enabled():
            found.extend(self._deep_red(db, position, mark, today, minute, regular, now, quote, watch))
        elif hold_enabled():
            due = hold_due(position["opened_at"], today, regular, position["expiration"] == today)
            if due is not None and due <= minute < due + FIRST_GRACE_MINUTES:
                found.append(self._alert(position, "hold_hour", watch.generation, mark, gain, gain_pct, watch, now))
        if cut_cross_enabled() and today <= position["expiration"] and (cut := position_cut(position)) is not None:
            key = (position["account_id"], position["source_key"])
            if db.exec(select(PositionAlert.id).where(PositionAlert.account_id == key[0], PositionAlert.source_key.in_(position["entry_keys"]),
                                                       PositionAlert.kind == "cut_cross")).first() is None:
                opened = position["opened_at"]
                cut_coverage.observe(db, *key, quote, mark, opened, now)
                cross = cut_coverage.find_cross(position["trade"], opened, cut, quote, mark, now, watch)
                if cross:
                    alert = self._alert(position, "cut_cross", 0, mark, gain, gain_pct, watch, now)
                    alert.cross_source, alert.crossed_at, alert.cross_price = cross.source, cross.at, cross.price
                    found.append(alert)
        if wrong_way_enabled():
            due = wrong_way_due(position["opened_at"], today, regular)
            if due is not None and due <= minute < due + WRONG_WAY_GRACE and db.exec(select(PositionAlert.id).where(
                    PositionAlert.account_id == position["account_id"], PositionAlert.source_key == position["source_key"],
                    PositionAlert.kind == "wrong_way")).first() is None:
                trade = position["trade"]
                move = underlying_move(trade.ticker, position["opened_at"])
                if move is not None and move * (1 if trade.option_type == "call" else -1) < 0:
                    found.append(self._alert(position, "wrong_way", 0, mark, gain, gain_pct, watch, now))
        return found

    def _deep_red(self, db: Session, position: dict, mark: dict | None, today: date, minute: int, regular, now: float, quote,
                  watch) -> list[PositionAlert]:
        """The deep-red state (module docstring): held the hour or more and at or under the cut line (the first buy's), one
        alert now and one every ``DEEP_RED_REPEAT_MINUTES`` while it holds, until a sale or an I cut it."""
        if today > position["expiration"] or (cut := position_cut(position)) is None:
            return []
        if held_minutes(position["opened_at"], today, minute, regular) < HOLD_MINUTES:
            return []
        opens = datetime.combine(today, datetime.min.time(), ET).timestamp() + regular[1] * 60
        bought = position["opened_at"].replace(second=0, microsecond=0, tzinfo=ET).timestamp()
        seen = deep_red_price(mark, quote, now, max(opens, bought))
        if seen is None or seen[1] > cut + 1e-9:
            return []
        if seen[0] == "ask":  # the standing bid beside it, which ``judged_quote`` drops once it is two minutes old
            mark = {"mark": None, "bid": round(quote.bid * 100, 2), "quoted_at": quote.bid_date / 1000}
        low, high = deep_red_generation(today, 0), deep_red_generation(today, 100)
        sent = db.exec(select(PositionAlert).where(
            PositionAlert.account_id == position["account_id"], PositionAlert.source_key.in_(position["entry_keys"]),
            PositionAlert.kind == "deep_red", PositionAlert.generation >= low, PositionAlert.generation < high)
            .order_by(PositionAlert.generation.desc())).all()
        # Only pings that reached the phone (or may have) use up the day's count; any row spaces the next one.
        reached = [a for a in sent if a.delivery in ("sent", "unknown")]
        if sent:
            last = sent[0]
            if len(reached) >= DEEP_RED_MAX_PER_DAY or now - _epoch(last.detected_at) < DEEP_RED_REPEAT_MINUTES * 60 - 1:
                return []
            if position["contracts"] < last.contracts - 1e-9:
                return []  # he sold some since the last one: the repeats stop for today
            symbol = (position["contract"] or "").split(" ")[0]
            if cut_answered(db, [a.id for a in sent], symbol, min(a.detected_at for a in sent)):
                return []
        gain, gain_pct = self._gain(position, mark)
        alert = self._alert(position, "deep_red", deep_red_generation(today, len(sent)), mark, gain, gain_pct, watch, now)
        alert.cross_source, alert.cross_price = seen[0], seen[1]
        return [alert]

    def _no_exit(self, db: Session, positions: list[dict], marks: dict, today: date, minute: int, regular, now: float) -> list[PositionAlert]:
        """Positions opened today, ``NO_EXIT_MINUTES`` in, with no working sell order on Robinhood: one alert each."""
        due = [p for p in positions if (at := no_exit_due(p["opened_at"], today, regular)) is not None and at <= minute < at + NO_EXIT_GRACE]
        if not due:
            return []
        read = self.orders(now)
        if read is None:
            return []
        orders, read_at = read
        from app.models import Account
        last4 = {a.id: a.last4 for a in db.exec(select(Account).where(Account.id.in_({p["account_id"] for p in due}))).all()
                 if (a.broker or "robinhood") == "robinhood"}  # Robinhood's order history (its accounts leave broker empty)
        found = []
        for position in due:
            deadline = datetime.combine(today, datetime.min.time(), ET).timestamp() + no_exit_due(position["opened_at"], today, regular) * 60
            if position["account_id"] not in last4 or read_at < deadline or exit_order_working(orders, last4.get(position["account_id"]), position["trade"]):
                continue  # the read predates the deadline (the next pass decides), or an exit is set
            mark = marks.get(position["occ"])
            found.append(self._alert(position, "no_exit", 0, mark, *self._gain(position, mark), None, now))
        return found

    def _no_stop(self, db: Session, positions: list[dict], marks: dict, now: float) -> list[PositionAlert]:
        """Short-dated long options (a cut line) whose only working sells are far take-profits: one alert each, ever."""
        # Only above the cut line: under it a stop there is above the market, and the cut-line cross says what to do.
        covered = [p for p in positions if (cut := position_cut(p)) is not None and marks.get(p["occ"])
                   and marks[p["occ"]]["mark"] is not None and marks[p["occ"]]["mark"] > cut]
        if not covered:
            return []
        read = self.orders(now)
        if read is None:
            return []
        orders, _read_at = read
        last4 = self._last4(db, {p["account_id"] for p in covered})
        found = []
        for position in covered:
            mark = marks[position["occ"]]
            if position["account_id"] in last4 and only_take_profit(orders, last4[position["account_id"]], position["trade"], mark["mark"]) is not None:
                found.append(self._alert(position, "no_stop", 0, mark, *self._gain(position, mark), None, now))
        return found

    @staticmethod
    def _last4(db: Session, account_ids: set) -> dict:
        from app.models import Account
        return {a.id: a.last4 for a in db.exec(select(Account).where(Account.id.in_(account_ids))).all()
                if (a.broker or "robinhood") == "robinhood"}  # Robinhood's order history (its accounts leave broker empty)

    def _no_stop_facts(self, db: Session, alert: PositionAlert, now: float) -> dict:
        """The cut line and the take-profit for a ``no_stop`` message, from the orders read again now; no
        ``take_profit`` (and so not sent) when the read is gone or the position is protected since."""
        facts = cut_facts(db, alert)
        try:
            read = self.orders(now)
            trade = db.get(Trade, alert.trade_id)
            last4 = self._last4(db, {alert.account_id}).get(alert.account_id)
            above = facts.get("cut") is not None and alert.mark is not None and alert.mark > facts["cut"]
            if above and read is not None and trade is not None and last4 is not None:
                facts["take_profit"] = only_take_profit(read[0], last4, trade, alert.mark)
        except Exception:  # noqa: BLE001 - unreadable reads as protected: silence, never a guess
            log.warning("No-stop facts skipped", exc_info=True)
        return facts

    def _alert(self, position: dict, kind: str, generation: int, mark: dict | None, gain, gain_pct, watch, now: float) -> PositionAlert:
        cost, held = position["avg_cost"], position["contracts"]
        peak = watch.peak_mark if watch else None
        return PositionAlert(
            account_id=position["account_id"], source_key=position["source_key"], kind=kind, generation=generation,
            trade_id=position["trade"].id, contract=position["contract"], contracts=position["contracts"],
            avg_cost=round(cost, 2), mark=mark["mark"] if mark else None, bid=mark["bid"] if mark else None,
            gain=gain, gain_pct=gain_pct, peak_gain=None if peak is None else round((peak - cost) * held, 2),
            peak_gain_pct=None if peak is None else (peak - cost) / cost,
            quoted_at=_utc(mark["quoted_at"]) if mark and mark.get("quoted_at") is not None else None, detected_at=_utc(now))

    def _record(self, alert: PositionAlert, *, regular=None) -> None:
        """Write one firing; a firing already written (this pass's retry, another process) is skipped."""
        with Session(self.engine) as db:
            exists = db.exec(select(PositionAlert.id).where(
                PositionAlert.account_id == alert.account_id, PositionAlert.source_key == alert.source_key,
                PositionAlert.kind == alert.kind, PositionAlert.generation == alert.generation)).first()
            if exists is not None:
                return
            if alert.kind in ("expiry_first", "hold_hour"):
                # A last-day alert already sent makes the first one moot; a held-an-hour alert is once per position.
                later = "expiry_final" if alert.kind == "expiry_first" else "hold_hour"
                other = db.exec(select(PositionAlert.id).where(
                    PositionAlert.account_id == alert.account_id, PositionAlert.source_key == alert.source_key,
                    PositionAlert.kind == later)).first()
                if other is not None:
                    return
            if alert.kind in ("cut_cross", "no_exit"):
                # Said a minute after the buy from Robinhood's order history (``provisional_alerts``): recorded as sent
                # then, never sent twice.
                from app.engine import provisional_alerts
                early = provisional_alerts.adopt(self.engine, alert.kind, alert.account_id, alert.source_key, alert.trade_id)
                if early is not None:
                    if provisional_alerts.waiting(early, self.clock()):
                        alert.last_error = provisional_alerts.WAIT_RECEIPT
                    else:
                        provisional_alerts.apply_receipt(alert, early)
            alert.context_snapshot_json = position_alert_context.capture(self.engine, alert, _epoch(alert.detected_at), regular)
            db.add(alert)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                return
            log.info("Open-trade alert %s for %s", alert.kind, alert.contract)

    # ------------------------------------------------------------ deliver

    def deliver(self) -> None:
        now = self.clock()
        with Session(self.engine) as db:
            # A claim this old may have reached ntfy before the pass died: never resent.
            db.exec(update(PositionAlert).where(PositionAlert.delivery == "sending", PositionAlert.claimed_at < _utc(now - CLAIM_SECONDS))
                    .values(delivery="unknown", last_error="The send was interrupted and may have reached the phone, so it was not resent."))
            db.commit()
            due = db.exec(select(PositionAlert.id).where(PositionAlert.delivery == "pending")
                          .where((PositionAlert.next_attempt_at.is_(None)) | (PositionAlert.next_attempt_at <= _utc(now)))
                          .order_by(PositionAlert.detected_at).limit(20)).all()
        for alert_id in due:
            self._send(alert_id)

    def _send(self, alert_id: uuid.UUID) -> None:
        now = self.clock()
        with Session(self.engine) as db:
            claimed = db.exec(update(PositionAlert).where(PositionAlert.id == alert_id, PositionAlert.delivery == "pending")
                              .values(delivery="sending", claimed_at=_utc(now)))
            db.commit()
            if claimed.rowcount != 1:
                return  # another process or pass has it
            alert = db.get(PositionAlert, alert_id)
            from app.engine import provisional_alerts
            if alert.kind == "cut_cross" and alert.last_error == provisional_alerts.WAIT_RECEIPT:
                early = provisional_alerts.adopt(self.engine, alert.kind, alert.account_id, alert.source_key, alert.trade_id)
                if early is not None:
                    if provisional_alerts.waiting(early, now):
                        alert.delivery, alert.next_attempt_at = "pending", _utc(now + RUN_SECONDS)
                    else:
                        provisional_alerts.apply_receipt(alert, early)
                    db.commit()
                    return
            if now - _epoch(alert.detected_at) > EXPIRE_SECONDS:
                alert.delivery, alert.last_error = "expired", "Not sent within 15 minutes, so it was not sent late."
                db.commit()
                return
            close = self._close(now) if alert.kind != "giveback" else None
            if alert.kind != "giveback" and (close is None or now >= close):
                alert.delivery, alert.last_error = "expired", "The market had closed, so it was not sent."
                db.commit()
                return
            if not phone.configured():
                alert.delivery, alert.next_attempt_at = "pending", _utc(now + BACKOFF[-1])
                alert.last_error = "Phone alerts are not set up on this server (NTFY_URL is not set)."
                db.commit()
                return
            if alert.kind == "same_day_1pm":
                # Its words are "bought this morning, still open at 1 PM": a fill that arrived since the alert was written
                # (an exit, an earlier entry on another day, a correction) can take them back.
                today = datetime.fromtimestamp(_epoch(alert.detected_at), ET).date()
                held = [t for t in db.exec(select(Trade.id, Trade.opened_at, Trade.expiration).where(
                            Trade.id.in_(own_trades(db, alert)), Trade.status == "open")).all()
                        if t.expiration == today and t.opened_at.date() == today and t.opened_at.hour * 60 + t.opened_at.minute < MORNING_END]
                if not held:
                    alert.delivery = "expired"
                    alert.last_error = "The position was no longer a morning entry still open when this was sent, so it was not sent."
                    db.commit()
                    return
                alert.trade_id = held[0].id  # the trade as it is now, so the message's link opens it
            facts = (wrong_way_facts(db, alert) if alert.kind == "wrong_way" else self._eve_facts(db, alert, now) if alert.kind == "expiry_eve"
                     else giveback_facts(db) if alert.kind == "giveback"
                     else hold_facts(db, alert, _epoch(alert.detected_at)) if alert.kind == "hold_hour"
                     else morning_facts(db, alert) if alert.kind == "same_day_1pm"
                     else cut_facts(db, alert) if alert.kind == "cut_cross"
                     else deep_red_facts(db, alert) if alert.kind == "deep_red"
                     else self._no_stop_facts(db, alert, now) if alert.kind == "no_stop" else None)
            if (reason := not_sent(alert, facts)) is not None:
                alert.delivery, alert.last_error = "held", reason
                db.commit()
                return
            if alert.kind in ("expiry_eve", "expiry_final", "same_day_1pm"):
                facts = {**(facts or {}), "underlying": self._underlying_last(alert)}
            title, body, priority = message(alert, _clock_label(_minute_of(close)) if close else None,
                                            max(1, int((close - now) // 60)) if close else None, facts,
                                            since_line(db, alert, _epoch(alert.detected_at)),  # as of detection: a retry sends the same words
                                            practice_line(db, alert))
            path, more = _links(db, alert)
            ticket = notification_policy.decide(
                db, sender="position_alerts", source_id=str(alert.id), kind=alert.kind, title=title, body=body, now=now,
                anchor=notification_policy.anchor(alert.account_id, alert.source_key), symbol=(alert.contract or "").split(" ")[0],
                trade_id=alert.trade_id)
            if ticket.held:
                alert.delivery, alert.last_error = "held", ticket.reason
                db.commit()
                return
            image = ping_images.picture(ping_images.prepare(db, _picture, alert, now)) if alert.attempts == 0 else None  # a retry goes as text
            alert.attempts += 1
            try:
                _, image_state = phone.send(title, body + ticket.append, kind=alert.kind, image=image, priority=priority, tags=("warning",),
                                            path=path, direct_click=True, more=more, broker_link=robinhood_link(db, alert),
                                            # A day-before-expiry alert on a green position is a reminder, not a risk: no sound.
                                            sound=False if alert.kind == "expiry_eve" and alert.gain is not None and alert.gain >= 0 else None,
                                            # With the desk on: Cut it, Holding and Why? as reply buttons (a cut ping:
                                            # Cut it and Holding +15m, no Why?), then Open and Robinhood. Without it: the
                                            # four answers (ntfy keeps ANSWER_ACTIONS). The breakeven-stop alert asks for a stop, not a cut:
                                            # its answers either way.
                                            **({"buttons": telegram_replies.cut_buttons(alert.id, cut=alert.kind in CUT_KINDS)}
                                               if path.startswith("/copilot-lab") and alert.kind != "ratchet"
                                               else {"buttons": telegram_replies.feedback_buttons(alert.id, why=alert.kind not in CUT_KINDS)}))
            except phone.SendError as exc:
                if not _surely_unsent(exc):
                    alert.delivery, alert.last_error = "unknown", f"{exc} It may have reached the phone, so it was not resent."
                    notification_policy.delivered(db, ticket, now)
                else:
                    alert.delivery, alert.last_error = "pending", str(exc)
                    alert.next_attempt_at = _utc(now + BACKOFF[min(alert.attempts, len(BACKOFF)) - 1])
                db.commit()
                log.warning("Open-trade alert delivery failed (attempt %d): %s", alert.attempts, exc)
                return
            alert.delivery, alert.delivered_at, alert.last_error = "sent", _utc(self.clock()), None
            notification_policy.delivered(db, ticket, now)
            ping_images.record(db, ticket, image_state)
            db.commit()

    def _underlying_last(self, alert: PositionAlert) -> float | None:
        """The underlying's last price for a last-day message; None when it cannot be read, or for an index option, whose
        strike is not on its proxy's price scale."""
        ticker = (alert.contract or "").split(" ")[0]
        if not ticker or ticker in INDEX_UNDERLYING:
            return None
        try:
            return self.underlying([ticker]).get(ticker)
        except Exception as exc:  # noqa: BLE001 - the message goes without the line rather than not at all
            log.info("Open-trade alerts: no underlying quote for %s: %s", ticker, exc)
            return None

    def _eve_facts(self, db: Session, alert: PositionAlert, now: float) -> dict:
        """What a day-before-expiry message says beyond the alert row: the expiry's day and this week's premium at risk."""
        facts = {"expires": None, "week": None, "record": None}
        try:
            today = datetime.fromtimestamp(now, ET).date()
            ahead = trading_days_after(self.calendar, today, WEEK_TRADING_DAYS)
            expiration = db.exec(select(Trade.expiration).where(Trade.id == alert.trade_id)).first()
            if expiration is not None and (expiration - today).days > 1:
                facts["expires"] = expiration.strftime("%A")  # after a weekend or holiday: "expires Monday"
            facts["week"] = week_at_risk(open_positions(db), ahead)
            facts["record"] = carry_record(db, own_trades(db, alert))
        except Exception:  # noqa: BLE001 - the alert matters more than its extras
            log.warning("Day-before-expiry facts skipped", exc_info=True)
        return facts

    def _close(self, now: float) -> float | None:
        """Today's regular close as epoch seconds, or None on a closed day."""
        today = datetime.fromtimestamp(now, ET).date()
        hours = self.calendar.hours(today) if self.calendar is not None else None
        regular = next((w for w in session_windows(today, hours) if w[0] == "regular"), None)
        if regular is None:
            return None
        return datetime(today.year, today.month, today.day, regular[2] // 60, regular[2] % 60, tzinfo=ET).timestamp()


PICTURE_TITLE = {"giveback": "gave back", "hold_hour": "held 1h", "expiry_first": "expires today", "expiry_final": "expires today",
                 "expiry_eve": "expires next session",
                 "wrong_way": "wrong way 30m", "no_exit": "no exit order", "same_day_1pm": "0DTE at 1 PM",
                 "cut_cross": "past cut line",
                 "ratchet": "stop to breakeven"}


def _picture(db: Session, alert: PositionAlert, now: float):
    """The ping's chart: the underlying since the entry, with the entry, the peak this loop saw and now."""
    fills = ping_images.entry_fills(db, alert.trade_id)
    watch = db.exec(select(PositionWatch).where(PositionWatch.account_id == alert.account_id,
                                                PositionWatch.source_key == alert.source_key)).first()
    peak_at = _epoch(watch.peak_at) if watch is not None and watch.peak_at is not None and alert.kind != "expiry_final" else None
    note = " ".join(part for part in (
        f"PEAK {alert.peak_gain_pct:+.0%}" if alert.peak_gain_pct is not None else "",
        f"NOW {alert.gain_pct:+.0%}" if alert.gain_pct is not None else "") if part)
    return ping_images.position(f"{alert.contract} · {PICTURE_TITLE.get(alert.kind, alert.kind)}", note,
                                (alert.contract or "").split(" ")[0], fills.stamps[0][0] if fills.stamps else None, peak_at, fills, now)


def for_trade(db: Session, trade: Trade) -> dict:
    """The trade page's view: alerts sent for this position and, while it is open, what is being watched."""
    return for_trades(db, [trade])[trade.id]


def for_trades(db: Session, trades: list[Trade]) -> dict:
    """``for_trade`` for each trade, by id, in four queries for any number of trades."""
    entries: dict = {}
    options = [t.id for t in trades if t.instrument_type == "option"]
    for trade_id, fill in db.exec(select(TradeFill.trade_id, Fill).join(Fill, Fill.id == TradeFill.fill_id).options(*FILL_LIGHT)
                                  .where(TradeFill.trade_id.in_(options), TradeFill.role == "entry")).all() if options else []:
        entries.setdefault(trade_id, []).append(fill)
    keys = {trade.id: (trade.account_id, anchor(entries[trade.id])) for trade in trades if trade.id in entries}
    alerts: dict = {}
    watches: dict = {}
    if keys:
        sources = {key for _account, key in keys.values()}
        for alert in db.exec(select(PositionAlert).where(PositionAlert.source_key.in_(sources)).order_by(PositionAlert.detected_at)).all():
            alerts.setdefault((alert.account_id, alert.source_key), []).append(alert)
        for watch in db.exec(select(PositionWatch).where(PositionWatch.source_key.in_(sources))).all():
            watches[(watch.account_id, watch.source_key)] = watch
    feedback = alert_feedback.for_alerts(db, [a.id for key in keys.values() for a in alerts.get(key, [])])
    return {trade.id: _trade_view(trade, alerts.get(keys.get(trade.id), []), watches.get(keys.get(trade.id)), feedback) for trade in trades}


def _trade_view(trade: Trade, alerts: list[PositionAlert], watch: PositionWatch | None, feedback: dict) -> dict:
    return {
        "enabled": enabled(),
        "giveback_dollar_floor_applies": not floorless_giveback({"account_id": trade.account_id, "trade": trade}),
        "alerts": [{
            "id": str(a.id), "contract": a.contract,
            "feedback": feedback.get(a.id), "ask_context": ask_context(a),
            "quoted_at": int(_epoch(a.quoted_at)) if a.quoted_at else None,
            "kind": a.kind, "detected_at": int(_epoch(a.detected_at)), "contracts": a.contracts, "mark": a.mark, "bid": a.bid,
            "gain": a.gain, "gain_pct": a.gain_pct, "peak_gain": a.peak_gain, "peak_gain_pct": a.peak_gain_pct,
            "delivery": a.delivery, "error": a.last_error,
            "delivered_at": int(_epoch(a.delivered_at)) if a.delivered_at else None,
        } for a in alerts],
        "watch": None if watch is None or trade.status != "open" else {
            "peak_gain": None if watch.peak_mark is None else round((watch.peak_mark - watch.avg_cost) * watch.contracts, 2),
            "peak_gain_pct": None if watch.peak_mark is None else (watch.peak_mark - watch.avg_cost) / watch.avg_cost,
            "armed": watch.armed_at is not None,
            "fired": any(a.kind == "giveback" and a.generation == watch.generation for a in alerts),
            "peak_at": int(_epoch(watch.peak_at)) if watch.peak_at else None,
        },
    }
