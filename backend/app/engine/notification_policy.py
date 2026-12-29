"""One notification policy for the app's own phone pings, and what the owner did after each.

Every copilot-side sender (open-trade alerts, plan nudges and link pings, plan
time stops, a confirmed plan's entry and invalidation alerts, pre-market prep,
the automatic week review, Watch your day, the evening review, fill-time pattern interrupts, Radar alerts, thesis watch, research results, the
position companion, his paper book's minute, the Friday paper review) keeps its own outbox, its own at-most-once delivery and its
own expiry. Right before it hands a message to ``ntfy`` it asks this module one
question, ``decide``: **send now, merge, or hold**. ``ntfy.py`` stays a
transport. Jo's senders (Codex) are not gated here.

The policy, in the order it is applied:

- **Not followed.** A ping whose subject is a ticker the owner set to not
  followed on the desk (``day_journal.not_following``: its newest ``follow``
  entry) is held as ``not_followed``, whatever its kind and rank: every
  position alert (give-back, one-hour, wrong way, expires today, the 90-minute
  last-day, the 30-minute final and the day before expiry), a plan's entry and
  invalidation, plan nudges and link pings, time stops, fill-time pattern
  interrupts, thesis watch, the companion's adopt, updates and exit notes, a
  Radar single or setup card on the stock, and the first-pullback ping. The
  ticker is the ping's ``symbol``, else its trade's (a research result passes
  its first symbol). A ping with no ticker (digests, the brief, the evening and
  week reviews, a Radar group move) is never held by it: the digests leave the ticker out of their own
  text instead. Applied even while ``ALERT_POLICY_ENABLED`` is false (it is the
  owner's own choice, not a throttle), it spends no budget and starts no quiet
  window. Show again on the desk ends it from the next ping on.
- **Retry.** A ping already judged (the same ``sender`` and ``source_id``) gets
  its first answer again: a send that failed and comes back is still a send,
  with any text merged into it meanwhile appended (``Ticket.append``); a held
  ping stays held. Nothing is counted twice.
- **Quiet window.** A second ping anchored to the same position within
  ``PING_QUIET_MINUTES`` (default 10) of one that was sent is not sent on its
  own: when it is a different kind and the first has not been delivered yet
  (its send failed and is retrying), it is ``merged`` and its text rides with
  the first's resend; otherwise it is ``suppressed``. A ping more important
  than the one before it (the priority order below) is never held by the
  window, and a last-day final or an invalidation is never held by it at all
  (each sender already writes one row per firing, and two plans' invalidations
  in one symbol are two messages): a last-day final after a one-hour alert
  still goes out, and so does an invalidation after a last-day final.
- **Budgets.** Every kind at or below ``interrupt`` in the priority order, but
  ``cut_line`` (a short-dated buy's cut line, said once per position), has a
  budget of its own a New York day (``PING_BUDGET_<KIND>``): ``interrupt`` 4
  (fill-time pattern interrupts), ``companion_update`` 12 (the position companion's
  updates and close notes), ``nudge`` 2 (link pings and the companion's adopt pings
  share it), ``prep`` 1 (shared with ``day_replay``), ``week_review`` 1 (the Friday week review: it shared ``prep``
  until December 3, 2026, and the morning brief had spent that every Friday, so no week review ever reached the phone),
  ``radar_setup`` 4 (Radar single pings that carry a setup card), ``radar_event`` 4 (Radar's other single
  pings), ``radar_digest`` 2, ``thesis_watch``
  2, ``research`` 1, ``paper`` 12 (his paper book's limit fills, automatic exits, stop or target touches
  and cut-line pings on short-dated paper options, only in the regular session), ``paper_review`` 1 (the Friday paper review), ``self_check`` 1 (the open
  self-check's line, ``engine/self_check.py``) ``note_digest`` 1 (the Sunday notes digest,
  ``engine/note_digest.py``), ``leak_bill`` 1 (the Sunday leak bill, ``engine/leak_bill.py``), ``copilot_self_test`` 1 (the copilot's grade for the
  week, ``engine/copilot_self_test.py``) and ``close_note`` 12 (the
  voice journal's ask for a note on each closed trade, ``engine/voice_journal.py``). One kind spending its budget never takes another's: on
  October 29, 2026 the old shared pool was gone by 09:50 on prep, thesis watch,
  research and nudges, and every Radar ping and the evening review were held.
  Before 09:30 New York these kinds together also have ``PING_PREOPEN_ALLOWANCE``
  (default 2) pings, so pre-open headlines cannot spend the day. While the
  morning brief is switched on and not yet decided today (on a weekday, until
  its ping could no longer go out), one of them is kept for it: the 09:00 brief comes
  after the Radar pilot's 08:50 scan and early thesis-watch pings, which would
  otherwise spend the allowance first.
- **No shared daily ceiling.** Each budget is independent. Position alerts
  without a per-kind budget are governed by their senders and the quiet window.
  ``evening_review`` is never held: it reports what was held. Nor is ``morning_glance`` (the 9:25 list of what he
  holds, ``engine/day_card.py``), which its sender sends once a day. The former
  ``PING_DAILY_CAP`` setting is ignored.

  ``expiry_final`` > ``invalidation`` > ``giveback`` > ``time_stop`` (the
  90-minute last-day, the day-before-expiry, the 1 PM same-day and the cut-line cross alerts ranked with it) > ``entry``
  > ``hold_hour`` > ``interrupt`` > ``cut_line`` > ``companion_update`` > ``nudge`` / ``link`` / ``companion_adopt`` > ``prep`` (and
  ``day_replay``) > ``week_review`` > ``morning_glance`` > ``evening_review`` > ``radar_setup`` > ``radar_event`` > ``radar_digest`` >
  ``thesis_watch`` > ``research`` > ``paper`` > ``paper_review`` > ``self_check`` > ``note_digest`` > ``leak_bill`` >
  ``copilot_self_test`` > ``close_note``.

Every decision is one ``PhonePing`` row (``sent``, ``merged``, ``suppressed``,
``over_cap``, ``not_followed``), so the owner can see what was held back (the Dashboard Plans
card's "held back today" line; each held sender row reads ``held`` with the
reason). A database problem in the gate never holds a ping: the sender is told
to send. Known limit: a ``sent`` record whose send kept failing until the sender
expired it stays ``sent`` without ``delivered_at``; it still counts toward the
category budget and the window (fewer pings, never more), and any text merged into it is
recorded ``merged`` but never reaches the phone.

``ALERT_POLICY_ENABLED`` defaults to **true**: the policy only ever reduces
pings, each sender's own switch still decides whether it runs at all, and a
held ping is recorded, never lost silently. ``false`` passes everything
through (still recorded, so the follow-up below keeps working).

**Acted on.** ``FollowUps`` runs on the level alert monitor's loop and writes,
from the fills and the plan links as they arrive and never by guessing, what
followed each delivered ping (``then``): an entry trigger or a Radar single
ping (``radar_setup`` or ``radar_event``), did an entry fill in the symbol follow within
``ENTRY_MINUTES`` (a Radar group ping has no symbol and is recorded
``unmatched``, which no count reads); an invalidation, time stop or
open-trade alert, was the position closed (or trimmed) within
``EXIT_MINUTES``; a nudge or link ping, was a plan linked within
``LINK_MINUTES``. The trade page's phone-alert list shows it per ping
("then: closed in 6 min") and the copilot's week review counts it by kind.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import logging
import os
import time
from typing import Callable
import uuid

from sqlmodel import Session, select

from app.engine.chart_math import ET
from app.models import CaptureLink, Fill, PhonePing, Trade, TradeFill

log = logging.getLogger(__name__)

PRIORITY = ("expiry_final", "invalidation", "giveback", "time_stop", "entry", "hold_hour", "interrupt", "cut_line", "companion_update", "nudge", "prep", "week_review", "morning_glance", "evening_review",
            "radar_setup", "radar_event", "radar_digest", "thesis_watch", "research", "paper", "paper_review", "self_check", "note_digest", "leak_bill", "copilot_self_test", "close_note")
ALIASES = {"expiry_first": "time_stop", "expiry_eve": "time_stop", "same_day_1pm": "time_stop", "cut_cross": "time_stop", "deep_red": "time_stop", "wrong_way": "hold_hour", "no_exit": "hold_hour", "ratchet": "hold_hour", "no_stop": "hold_hour", "hold_check_in": "hold_hour", "interrupt_size": "hold_hour", "size_guard": "hold_hour", "link": "nudge", "no_plan": "nudge",
           "companion_adopt": "nudge",
           "day_replay": "prep"}
NEVER_QUIET = 2  # ranks 0-1 (last-day final, invalidation) are never held by the quiet window
NEVER_HELD = ("evening_review", "morning_glance", "size_guard")  # never held: the evening reports what was held; the 9:25 glance is once a day;
# the size guard is one message per qualifying buy (each add is its own decision), deduplicated per fill by its sender
# Each kind's own daily budget (PING_BUDGET_<KIND>); before the open it also shares the
# pre-open allowance. The noun names the budget in a held ping's reason.
BUDGETS = {"interrupt": 4, "companion_update": 12, "nudge": 2, "prep": 1, "week_review": 1, "radar_setup": 4, "radar_event": 4, "radar_digest": 2, "thesis_watch": 2, "research": 1, "paper": 12,
           "paper_review": 1, "self_check": 1, "note_digest": 1, "leak_bill": 1, "copilot_self_test": 1, "close_note": 12}
BUDGET_NAMES = {"interrupt": ("pattern interrupts'", "message"), "companion_update": ("the position companion's", "update"), "nudge": ("plan nudges'", "ping"), "prep": ("the prep and replay pings'", "ping"),
                "week_review": ("the week review's", "ping"),
                "radar_setup": ("Radar's", "setup ping"), "radar_event": ("Radar's", "single ping"),
                "radar_digest": ("Radar's", "digest"), "thesis_watch": ("thesis watch's", "ping"), "research": ("research's", "ping"),
                "paper": ("paper trading's", "ping"), "paper_review": ("the paper review's", "ping"),
                "self_check": ("the open self-check's", "ping"), "note_digest": ("the notes digest's", "ping"),
                "leak_bill": ("the leak bill's", "ping"), "copilot_self_test": ("the copilot self-test's", "ping"), "close_note": ("the voice journal's", "close ping")}
PREOPEN = 9 * 60 + 30  # New York; budgeted pings decided before it also count against PING_PREOPEN_ALLOWANCE
HELD = ("merged", "suppressed", "over_cap", "not_followed")
RUN_SECONDS = 30
ENTRY_MINUTES = 30
EXIT_MINUTES = 15
LINK_MINUTES = 30
LOOKBACK_DAYS = 2  # pings older than this are no longer judged
ACTED = ("entered", "closed", "trimmed", "linked")
EPS = 1e-9
# What answers each kind: an entry fill in the symbol, an exit of the position, or a plan link.
TRACKED = {"entry": "entry", "invalidation": "exit", "time_stop": "exit", "giveback": "exit", "hold_hour": "exit", "wrong_way": "exit",
           "expiry_first": "exit", "expiry_final": "exit", "expiry_eve": "exit", "same_day_1pm": "exit", "cut_cross": "exit", "deep_red": "exit", "hold_check_in": "exit", "nudge": "link", "link": "link", "no_plan": "link",
           "radar_setup": "entry", "radar_event": "entry"}
WINDOW = {"entry": ENTRY_MINUTES, "exit": EXIT_MINUTES, "link": LINK_MINUTES}


def enabled() -> bool:
    return os.environ.get("ALERT_POLICY_ENABLED", "true").strip().lower() != "false"


def _setting(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, "").strip()))
    except ValueError:
        return default


def quiet_seconds() -> int:
    return _setting("PING_QUIET_MINUTES", 10) * 60


def budget(kind: str) -> int | None:
    """The canonical kind's own daily budget, or None for a kind with no policy budget."""
    canonical = ALIASES.get(kind, kind)
    if canonical not in BUDGETS:
        return None
    return _setting(f"PING_BUDGET_{canonical.upper()}", BUDGETS[canonical])


def preopen_allowance() -> int:
    return _setting("PING_PREOPEN_ALLOWANCE", 2)


def canonical(kind: str) -> str:
    return ALIASES.get(kind, kind)


def rank(kind: str) -> int:
    """The kind's place in the priority order; a kind the policy does not know goes last."""
    found = canonical(kind)
    return PRIORITY.index(found) if found in PRIORITY else len(PRIORITY)


def _utc(stamp: float) -> datetime:
    return datetime.fromtimestamp(stamp, UTC).replace(tzinfo=None)


def _epoch(moment: datetime) -> float:
    return moment.replace(tzinfo=UTC).timestamp()


def _et(moment_utc: datetime) -> datetime:
    """A naive UTC moment as the naive New York wall clock the journal's fills use."""
    return moment_utc.replace(tzinfo=UTC).astimezone(ET).replace(tzinfo=None)


def day_bounds(now: float) -> tuple[datetime, datetime]:
    """The New York day holding ``now``, as naive UTC bounds."""
    moment = datetime.fromtimestamp(now, ET)
    start = datetime(moment.year, moment.month, moment.day, tzinfo=ET)
    return _utc(start.timestamp()), _utc((start + timedelta(days=1)).timestamp())


def anchor(account_id: uuid.UUID, source_key: str) -> str:
    """A position's identity as every sender anchors it: the account and its first entry fill's source key."""
    return f"{account_id}:{source_key}"


def position_anchor(db: Session, trade_id: uuid.UUID | None) -> str | None:
    """The anchor of the position ``trade_id`` holds, or None when it has no entry fill."""
    if trade_id is None:
        return None
    trade = db.get(Trade, trade_id)
    if trade is None:
        return None
    entries = db.exec(select(Fill).join(TradeFill, TradeFill.fill_id == Fill.id)
                      .where(TradeFill.trade_id == trade_id, TradeFill.role == "entry")).all()
    if not entries:
        return None
    first = min(entries, key=lambda f: (f.executed_at, f.raw_email_id or "", str(f.id)))
    return anchor(trade.account_id, first.raw_email_id or str(first.id))


def symbol_anchor(db: Session, symbol: str) -> tuple[str, uuid.UUID | None]:
    """A symbol-level ping's anchor: the newest open position in the symbol when there is one, else the symbol."""
    trades = db.exec(select(Trade).where(Trade.status == "open", Trade.ticker == symbol)).all()
    for trade in sorted(trades, key=lambda t: (t.opened_at or datetime.min, str(t.id)), reverse=True):
        found = position_anchor(db, trade.id)
        if found:
            return found, trade.id
    return f"symbol:{symbol}", None


@dataclass
class Ticket:
    """The gate's answer: ``send`` (with ``append`` to add to the body), or ``merge`` / ``hold`` with the reason."""
    action: str
    reason: str = ""
    append: str = ""
    id: uuid.UUID | None = None

    @property
    def held(self) -> bool:
        return self.action != "send"


def decide(db: Session, *, sender: str, source_id: str, kind: str, title: str, body: str, now: float,
           anchor: str | None = None, symbol: str | None = None, trade_id: uuid.UUID | None = None, new_only: bool = False) -> Ticket:
    """Send now, merge, or hold this ping; the decision is recorded once per (sender, source_id).
    new_only claims a short-lived alert once, including across restarts. It fails closed.
    Other senders keep their own outboxes and fail open if the policy is unavailable."""
    try:
        return _decide(db, sender=sender, source_id=source_id, kind=kind, title=title, body=body, now=now,
                       anchor=anchor, symbol=symbol, trade_id=trade_id, new_only=new_only)
    except Exception:  # noqa: BLE001 - the ping matters more than its bookkeeping
        log.warning("Notification policy unavailable for %s from %s", kind, sender, exc_info=True)
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        if new_only:
            return Ticket("hold", "Could not claim this alert.")
        return Ticket("send", "The notification policy could not be read, so the ping was sent unjudged.")


def _decide(db: Session, *, sender: str, source_id: str, kind: str, title: str, body: str, now: float,
            anchor: str | None, symbol: str | None, trade_id: uuid.UUID | None, new_only: bool = False) -> Ticket:
    held = db.exec(select(PhonePing).where(PhonePing.sender == sender, PhonePing.source_id == source_id)).first()
    if held is not None:
        if new_only:
            return Ticket("hold", "Already judged.")
        if held.decision == "sent":
            return Ticket("send", held.reason or "", _appended(db, held), held.id)
        return Ticket("merge" if held.decision == "merged" else "hold", held.reason or "", "", held.id)
    row = PhonePing(sender=sender, source_id=source_id, kind=kind, rank=rank(kind), symbol=symbol, anchor=anchor, trade_id=trade_id,
                    title=title, body=body, decided_at=_utc(now), decision="sent")
    if (ticker := _not_followed(db, row)) is not None:
        row.decision = "not_followed"
        row.reason = f"Not sent: you don't follow {ticker} on the desk (Show again there to hear about it)."
    elif not enabled():
        row.reason = "ALERT_POLICY_ENABLED is false, so the ping was passed through."
    else:
        _judge(db, row, now)
    db.add(row)
    db.commit()
    db.refresh(row)
    if row.decision == "sent":
        return Ticket("send", row.reason or "", "", row.id)
    log.info("Notification policy %s %s from %s: %s", row.decision, kind, sender, row.reason)
    return Ticket("merge" if row.decision == "merged" else "hold", row.reason or "", "", row.id)


def _not_followed(db: Session, row: PhonePing) -> str | None:
    """The ping's ticker when the owner set it to not followed on the desk; None for a followed one or a ping with none.
    A setting that cannot be read changes nothing: the ping is judged as a followed one."""
    from app.engine import day_journal
    hidden = day_journal.quiet(db)
    if not hidden:
        return None
    ticker = (row.symbol or "").strip().upper()
    if not ticker and row.trade_id is not None:
        trade = db.get(Trade, row.trade_id)
        ticker = trade.ticker.upper() if trade is not None and trade.ticker else ""
    return ticker if ticker in hidden else None


def _judge(db: Session, row: PhonePing, now: float) -> None:
    if row.kind in NEVER_HELD:
        return
    if row.anchor and row.rank >= NEVER_QUIET:
        recent = db.exec(select(PhonePing).where(PhonePing.anchor == row.anchor, PhonePing.decision == "sent",
                                                 PhonePing.decided_at >= _utc(now - quiet_seconds()))
                         .order_by(PhonePing.decided_at.desc())).all()
        # A duplicate of a kind sent inside the window is never sent again; anything else yields to an equal or more
        # important ping sent moments earlier for the same position. The two most important kinds skip the window: each
        # sender already writes one row per firing, and two plans' invalidations in one symbol are two messages.
        same = next((p for p in recent if p.kind == row.kind), None)
        prev = same if same is not None else recent[0] if recent else None
        if prev is not None and (same is not None or row.rank >= prev.rank):
            minutes = max(1, round((now - _epoch(prev.decided_at)) / 60))
            if same is None and prev.delivered_at is None:
                row.decision, row.merged_into = "merged", prev.id
                row.reason = f"Merged into the {_label(prev.kind)} ping {minutes} min earlier for the same position, which is still being sent."
            else:
                row.decision = "suppressed"
                row.reason = f"Not sent: a {_label(prev.kind)} ping went out {minutes} min earlier for the same position (quiet window {quiet_seconds() // 60} min)."
            return
    start, end = day_bounds(now)
    sent = db.exec(select(PhonePing.kind, PhonePing.decided_at).where(PhonePing.decision == "sent", PhonePing.decided_at >= start,
                                                                       PhonePing.decided_at < end)).all()
    own = budget(row.kind)
    if own is not None:
        spent = sum(canonical(k) == canonical(row.kind) for k, _ in sent)
        if spent >= own:
            row.decision, row.reason = "over_cap", budget_reason(row.kind, own)
            return
        if _minute_et(now) < PREOPEN:
            allowance = preopen_allowance()
            early = sum(budget(k) is not None and _minute_et(_epoch(at)) < PREOPEN for k, at in sent)
            kept = row.kind != "prep" and allowance > 0 and _brief_to_come(db, now, start, end)
            if early >= allowance - kept:
                row.decision = "over_cap"
                row.reason = (f"Not sent: the {allowance} pre-open ping{'' if allowance == 1 else 's'} for nudges, prep, Radar, thesis "
                              "watch and research before 9:30 AM New York are spent"
                              + (" (one is kept for the morning brief)." if kept else "."))
                return


def _brief_to_come(db: Session, now: float, start: datetime, end: datetime) -> bool:
    """The morning brief is on, not yet decided today, and its ping could still go out: a pre-open slot is kept for it."""
    from app.engine import premarket_prep
    moment = datetime.fromtimestamp(now, ET)
    if not premarket_prep.enabled() or moment.weekday() >= 5:
        return False
    if _minute_et(now) >= premarket_prep.prep_minute() + premarket_prep.WINDOW_MINUTES + premarket_prep.EXPIRE_SECONDS // 60:
        return False
    return db.exec(select(PhonePing.id).where(PhonePing.kind == "prep", PhonePing.decided_at >= start,
                                              PhonePing.decided_at < end)).first() is None


def budget_reason(kind: str, own: int) -> str:
    """'Not sent: Radar's 4 single pings for today are spent.'"""
    owner, noun = BUDGET_NAMES[canonical(kind)]
    text = f"{owner} {own} {noun}{'' if own == 1 else 's'} for today {'is' if own == 1 else 'are'} spent."
    return f"Not sent: {text[0].upper()}{text[1:]}"


def _minute_et(stamp: float) -> int:
    moment = datetime.fromtimestamp(stamp, ET)
    return moment.hour * 60 + moment.minute


def _appended(db: Session, into: PhonePing) -> str:
    merged = db.exec(select(PhonePing).where(PhonePing.merged_into == into.id).order_by(PhonePing.decided_at)).all()
    return "".join(f"\n\nAlso: {m.title}. {m.body}" for m in merged)


def _label(kind: str) -> str:
    return {"expiry_final": "last-day final", "expiry_first": "expires-today", "giveback": "give-back", "hold_hour": "one-hour", "wrong_way": "wrong-way", "no_exit": "no-exit-order", "ratchet": "breakeven-stop", "no_stop": "take-profit-only", "same_day_1pm": "same-day 1 PM",
            "time_stop": "time stop", "entry": "entry trigger", "interrupt": "pattern", "interrupt_size": "size-by-adding pattern", "size_guard": "size guard", "deep_red": "deep-red", "cut_line": "cut-line", "invalidation": "invalidation", "nudge": "plan nudge",
            "no_plan": "plan nudge", "link": "plan link", "prep": "pre-market prep", "week_review": "week review", "day_replay": "Watch your day",
            "morning_glance": "morning glance", "evening_review": "evening review", "expiry_eve": "day-before-expiry", "radar_digest": "Radar digest",
            "radar_setup": "Radar setup", "radar_event": "Radar", "thesis_watch": "thesis watch", "research": "research", "companion_adopt": "adopted position",
            "companion_update": "companion update", "copilot_self_test": "copilot self-test", "paper": "paper", "paper_review": "paper review",
            "day_loss": "daily loss lock", "day_green": "green-day walk-away", "plan_size": "over the day plan's size",
            "plan_exit": "day plan exit time", "plan_late": "opened after the day plan's exit time", "day_call": "day call"}.get(kind, kind)


def delivered(db: Session, ticket: Ticket, now: float) -> None:
    """ntfy accepted the ping (or the send may have reached the phone): the record stops taking merges."""
    if ticket.id is None:
        return
    try:
        row = db.get(PhonePing, ticket.id)
        if row is not None and row.delivered_at is None:
            row.delivered_at = _utc(now)
            db.add(row)
    except Exception:  # noqa: BLE001 - never fail a delivered ping over its bookkeeping
        log.warning("Notification policy could not record a delivery", exc_info=True)


# ------------------------------------------------------------------ acted on

def _trade_of(db: Session, ping_anchor: str | None) -> Trade | None:
    """The trade holding the anchored position's first entry fill, in its account."""
    if not ping_anchor or ":" not in ping_anchor or ping_anchor.startswith("symbol:"):
        return None
    account, key = ping_anchor.split(":", 1)
    try:
        account_id = uuid.UUID(account)
    except ValueError:
        return None
    fill = db.exec(select(Fill).where(Fill.account_id == account_id, Fill.raw_email_id == key)).first()
    if fill is None:
        try:
            fill = db.get(Fill, uuid.UUID(key))
        except ValueError:
            fill = None
    if fill is None or fill.account_id != account_id:
        return None
    link = db.exec(select(TradeFill).where(TradeFill.fill_id == fill.id, TradeFill.role == "entry")).first()
    return db.get(Trade, link.trade_id) if link is not None else None


def _fills(db: Session, trade: Trade) -> list[dict]:
    rows = db.exec(select(TradeFill.role, Fill.id, Fill.side, Fill.contracts, Fill.price, Fill.executed_at)
                   .join(Fill, Fill.id == TradeFill.fill_id).where(TradeFill.trade_id == trade.id)).all()
    return sorted(({"id": r.id, "role": r.role, "side": r.side, "contracts": float(r.contracts), "price": float(r.price),
                    "executed_at": r.executed_at} for r in rows), key=lambda f: (f["executed_at"], str(f["id"])))


def _minutes(at: datetime, moment: datetime) -> int:
    return max(0, round((moment - at).total_seconds() / 60))


def judge_entry(db: Session, row: PhonePing, at: datetime, now: float) -> tuple[str | None, int | None]:
    """An entry fill in the symbol in the ``ENTRY_MINUTES`` after the ping; fills carry the broker's minute, so one in
    the ping's own minute counts."""
    if not row.symbol:
        return "unmatched", None
    minute = at.replace(second=0, microsecond=0)
    fills = db.exec(select(Fill.executed_at).join(TradeFill, TradeFill.fill_id == Fill.id)
                    .where(TradeFill.role == "entry", Fill.ticker == row.symbol, Fill.executed_at >= minute,
                           Fill.executed_at <= at + timedelta(minutes=ENTRY_MINUTES)).order_by(Fill.executed_at)).all()
    if fills:
        return "entered", _minutes(at, fills[0])
    if now >= _epoch(row.delivered_at) + ENTRY_MINUTES * 60:
        return "no_entry", None
    return None, None


def judge_exit(db: Session, row: PhonePing, at: datetime, now: float) -> tuple[str | None, int | None]:
    """The contracts open at the ping, under first in, first out, sold within ``EXIT_MINUTES``: all of them, some, or none."""
    from app.engine.chart_journal import OPEN_SIDES
    from app.engine.exit_habits import _open_before
    trade = _trade_of(db, row.anchor)
    if trade is None:
        return "unmatched", None
    fills = _fills(db, trade)
    minute = at.replace(second=0, microsecond=0)
    held = _open_before(fills, at, True)
    cut = at
    if held <= EPS:
        held, cut = _open_before(fills, minute, False), minute
    if held <= EPS:
        return "unmatched", None
    left, last = held, None
    for f in fills:
        if f["executed_at"] < cut or f["side"] in OPEN_SIDES or left <= EPS:
            continue
        if f["executed_at"] > at + timedelta(minutes=EXIT_MINUTES):
            break
        left -= min(left, f["contracts"])
        last = f["executed_at"]
    if left <= EPS:
        return "closed", _minutes(at, last)
    if now < _epoch(row.delivered_at) + EXIT_MINUTES * 60:
        return None, None
    return ("trimmed", _minutes(at, last)) if last is not None else ("held", None)


def judge_link(db: Session, row: PhonePing, at: datetime, now: float) -> tuple[str | None, int | None]:
    """A plan linked to the anchored position within ``LINK_MINUTES`` of the ping (``CaptureLink.linked_at`` is UTC)."""
    if not row.anchor or row.anchor.startswith("symbol:") or ":" not in row.anchor:
        return "unmatched", None
    account, key = row.anchor.split(":", 1)
    try:
        account_id = uuid.UUID(account)
    except ValueError:
        return "unmatched", None
    since = row.delivered_at
    links = db.exec(select(CaptureLink.linked_at).where(CaptureLink.account_id == account_id, CaptureLink.source_key == key,
                                                        CaptureLink.linked_at >= since - timedelta(minutes=1),
                                                        CaptureLink.linked_at <= since + timedelta(minutes=LINK_MINUTES))
                    .order_by(CaptureLink.linked_at)).all()
    if links:
        return "linked", _minutes(since, links[0])
    if now >= _epoch(since) + LINK_MINUTES * 60:
        return "not_linked", None
    return None, None


JUDGES = {"entry": judge_entry, "exit": judge_exit, "link": judge_link}


class FollowUps:
    """The acted-on pass: judges each delivered, tracked ping once the fills (or the window's end) can answer it."""

    def __init__(self, engine, *, clock: Callable[[], float] = time.time):
        self.engine = engine
        self.clock = clock
        self._last_run = 0.0
        self._warned = False

    def run(self) -> None:
        now = self.clock()
        if now - self._last_run < RUN_SECONDS:
            return
        self._last_run = now
        try:
            with Session(self.engine) as db:
                self.judge(db, now)
        except Exception:  # noqa: BLE001 - a missing table or a read error must not stop the alert loop
            if not self._warned:
                log.warning("Phone ping follow-up pass failed", exc_info=True)
                self._warned = True

    def judge(self, db: Session, now: float) -> int:
        """Judge what can be judged; returns how many pings were answered this pass."""
        due = db.exec(select(PhonePing).where(PhonePing.decision == "sent", PhonePing.then.is_(None),
                                              PhonePing.delivered_at.is_not(None),
                                              PhonePing.decided_at >= _utc(now - LOOKBACK_DAYS * 86400))).all()
        answered = 0
        for row in due:
            what = TRACKED.get(row.kind)
            if what is None:
                continue
            then, minutes = JUDGES[what](db, row, _et(row.delivered_at), now)
            if then is None:
                continue
            row.then, row.then_minutes, row.judged_at = then, minutes, _utc(now)
            db.add(row)
            answered += 1
        if answered:
            db.commit()
        return answered


# ------------------------------------------------------------------ views

def then_text(then: str | None, minutes: int | None) -> str | None:
    """'closed in 6 min', for the trade page's phone-alert list."""
    if then is None or then == "unmatched":
        return None
    soon = f" in {minutes} min" if minutes is not None else ""
    return {"entered": f"entered{soon}", "no_entry": f"no entry within {ENTRY_MINUTES} min",
            "closed": f"closed{soon}", "trimmed": f"trimmed{soon}", "held": f"still held {EXIT_MINUTES} min later",
            "linked": f"plan linked{soon}", "not_linked": f"no plan linked within {LINK_MINUTES} min"}.get(then)


SENDER_OF_KIND = {"giveback": "position_alerts", "expiry_first": "position_alerts", "expiry_final": "position_alerts", "expiry_eve": "position_alerts",
                  "hold_hour": "position_alerts", "wrong_way": "position_alerts", "no_exit": "position_alerts", "ratchet": "position_alerts", "no_stop": "position_alerts", "same_day_1pm": "position_alerts", "plan_nudge": "plan_nudges", "plan_link": "plan_nudges"}


def annotate(db: Session, rows: list[dict]) -> list[dict]:
    """The trade page's phone-alert rows with the policy's decision and what followed each (``then``)."""
    ids = [r["id"] for r in rows if r.get("id")]
    if not ids:
        return rows
    try:
        found = {(p.sender, p.source_id): p for p in db.exec(select(PhonePing).where(PhonePing.source_id.in_(ids))).all()}
    except Exception:  # noqa: BLE001 - the list stands without the policy's view
        log.warning("Phone ping records could not be read for the trade page", exc_info=True)
        return rows
    for row in rows:
        ping = found.get((SENDER_OF_KIND.get(row.get("kind"), ""), row.get("id")))
        row["policy"] = None if ping is None else ping.decision
        row["then"] = None if ping is None else then_text(ping.then, ping.then_minutes)
    return rows


def held_back_today(db: Session, now: float) -> dict:
    """How many pings the policy held today (New York) and of which kinds, for the Dashboard Plans card."""
    start, end = day_bounds(now)
    try:
        rows = db.exec(select(PhonePing.kind).where(PhonePing.decision.in_(HELD), PhonePing.decided_at >= start,
                                                    PhonePing.decided_at < end)).all()
    except Exception:  # noqa: BLE001
        log.warning("Held-back pings could not be counted", exc_info=True)
        return {"count": 0, "by_kind": {}}
    return {"count": len(rows), "by_kind": dict(Counter(_label(k) for k in rows))}


SHORT = {"radar_setup": "Radar setup", "radar_event": "Radar", "radar_digest": "Radar", "evening_review": "evening", "prep": "prep", "nudge": "nudges",
         "companion_update": "companion",
         "thesis_watch": "thesis watch", "research": "research", "paper_review": "paper review"}


def held_text(db: Session, now: float) -> str | None:
    """'12 pings held today (Radar 11, evening 1)' for the evening review, most held first; None when nothing was held.
    Pings held because their ticker is not followed are left out: the review does not bring those tickers back."""
    start, end = day_bounds(now)
    rows = db.exec(select(PhonePing.kind).where(PhonePing.decision.in_(HELD), PhonePing.decision != "not_followed",
                                                PhonePing.decided_at >= start,
                                                PhonePing.decided_at < end)).all()
    if not rows:
        return None
    by = Counter(SHORT.get(canonical(k), _label(k)) for k in rows)
    parts = ", ".join(f"{name} {count}" for name, count in sorted(by.items(), key=lambda kv: (-kv[1], kv[0])))
    return f"{len(rows)} ping{'' if len(rows) == 1 else 's'} held today ({parts})"


def week_summary(db: Session, start_utc: datetime, end_utc: datetime) -> dict:
    """The week's pings by kind: sent, held, judged and acted on, for the copilot's week review."""
    rows = db.exec(select(PhonePing).where(PhonePing.decided_at >= start_utc, PhonePing.decided_at < end_utc)).all()
    by_kind: dict[str, Counter] = {}
    for p in rows:
        tally = by_kind.setdefault(p.kind, Counter())
        if p.decision == "sent":
            tally["sent"] += 1
            if p.then is not None and p.then != "unmatched":
                tally["judged"] += 1
                if p.then in ACTED:
                    tally["acted_on"] += 1
        else:
            tally["held"] += 1
    judged = sum(t["judged"] for t in by_kind.values())
    acted = sum(t["acted_on"] for t in by_kind.values())
    return {"state": "ok", "sent": sum(t["sent"] for t in by_kind.values()), "held": sum(t["held"] for t in by_kind.values()),
            "judged": judged, "acted_on": acted, "acted_on_pct": round(100 * acted / judged, 1) if judged else None,
            "by_kind": {k: dict(t) for k, t in sorted(by_kind.items(), key=lambda kv: rank(kv[0]))},
            "then": (f"acted_on: an entry trigger or a Radar single ping (setup cards included) followed by an entry fill in the symbol within {ENTRY_MINUTES} min; an "
                     f"invalidation, time stop or open-trade alert followed by the position closed or trimmed within {EXIT_MINUTES} "
                     f"min; a nudge or link ping followed by a plan link within {LINK_MINUTES} min. judged counts pings the fills "
                     "could answer. held: merged, suppressed by the quiet window, over its budget or the pre-open allowance, or "
                     "its ticker not followed on the desk.")}
