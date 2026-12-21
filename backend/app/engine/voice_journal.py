"""The voice journal (``VOICE_JOURNAL_ENABLED``): a note on each closed trade at almost no effort, tagged, and read back
once a week against what the fills say he did (November 30, 2026).

Three parts, one switch:

- **Close ping.** Each long option trade (every entry a ``buy_to_open``, Webull left out, as the leak bill reads them)
  whose ``closed_at`` falls within ``LOOKBACK_MINUTES`` gets one silent ping (kind ``close_note``): the contract, its
  P&L and how long it was held, and the ask for a voice note. On Telegram the answer is a reply to that ping, typed or
  spoken (``telegram_replies``: no ``note`` prefix needed; a voice reply is transcribed by the app's own Whisper), saved
  on that trade as a desk note (``trade_notes``). On ntfy the tap opens the desk on the ticker, whose Orders line and
  book row carry the note pen and its mic. The ping's Open link carries the position's anchor (``note=``), which is
  how a reply finds its trade after a rebuild. Once per position through the notification policy (``new_only``, its
  ``source_id`` the anchor, no anchor passed so the quiet window after a cut ping never swallows it), with its own
  daily budget (``close_note``). Nothing for an expired trade the journal marks after the window.
- **Tags.** Every desk note on a trade from the last ``TAG_DAYS`` days (any source: the reply, the desk's pen or mic)
  is read once by a small model (``TAG_MODEL``, ``api_runner.ask``, the monthly API cap applies) with the trade's
  facts and the vocabulary of the Opus trade tags (``TradeAiTag``: the setups and mistakes most used): ``setup``,
  ``mistakes`` he names, ``cut_rule`` (does the note say he stuck to his cut rule, broke it, or not say), and his
  ``why_out`` and ``lesson`` in a few words. Stored on the note (``TradeCaptureNote.tags_json``); a failed read stores
  its error and is not asked again. At most ``TAG_PER_PASS`` a pass, notes from the last ``TAG_DAYS`` days.
- **Said vs did.** The Sunday leak bill (``leak_bill``) adds the week's tagged notes against the fills' own replay of
  the leak rules (``said_vs_did``): how often he said he stuck to the cut and the fills agree, the rule breaks the note
  never mentions, and the mistakes he named.

Never changes a fill, a trade or its P&L. The only model call is the tag (a few hundred tokens a note).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from typing import Callable
from urllib.parse import unquote

from sqlalchemy import or_
from sqlmodel import Session, select

from app.engine.analytics import wall_time
from app.engine.chart_journal import contract_label
from app.engine.chart_math import ET

log = logging.getLogger(__name__)

KIND = "close_note"
SENDER = "voice_journal"
LOOP_SECONDS = 60
LOOKBACK_MINUTES = 60  # a trade closed longer ago than this (the switch just turned on, the API down) gets no ping
TAG_MODEL = "claude-haiku-5-5"
TAG_KIND = "note_tag"
TAG_DAYS = 7
TAG_PER_PASS = 3
VOCAB = 25  # the Opus tags' most used setups and mistakes offered to the tagger
CUT_RULE = ("followed", "broke", "not_said")
RULE_SAID = {"deep_red": "held deep red past the hour", "add": "added below cost", "past_1pm": "held a same-day option past 1 PM"}
SAVED = "Saved on the trade."
NOTE_IN_LINK = re.compile(r"[?&]note=([^&#]+)")


def enabled() -> bool:
    return os.environ.get("VOICE_JOURNAL_ENABLED", "").strip().lower() == "true"


# --- The close ping ---------------------------------------------------------------------------------------------------

def _signed(value: float) -> str:
    return f"{'-' if value < -0.5 else '+' if value > 0.5 else ''}${abs(value):,.0f}"


def _held(minutes: int | None) -> str:
    if minutes is None:
        return ""
    if minutes < 60:
        return f"{minutes}m"
    if minutes < 24 * 60:
        return f"{minutes // 60}h{minutes % 60:02d}m" if minutes % 60 else f"{minutes // 60}h"
    return f"{minutes // (24 * 60)}d"


def just_closed(db: Session, now: float) -> list[dict]:
    """The long option trades closed in the last ``LOOKBACK_MINUTES`` (New York wall time, as the journal stores it), each
    with its position anchor: ``trade``, ``anchor``, ``contract``."""
    from app.models import Account, Fill, Trade, TradeFill
    since = datetime.fromtimestamp(now - LOOKBACK_MINUTES * 60, ET).replace(tzinfo=None)
    trades = db.exec(select(Trade).join(Account, Account.id == Trade.account_id).where(
        Trade.instrument_type == "option", Trade.status.in_(("closed", "expired")), Trade.closed_at.is_not(None),
        Trade.closed_at >= since - timedelta(days=1),  # coarse in SQL (stored wall or UTC); exact below
        or_(Account.broker.is_(None), Account.broker != "webull"))).all()
    trades = [t for t in trades if wall_time(t.closed_at) >= since]
    if not trades:
        return []
    entries: dict = defaultdict(list)
    for trade_id, side, raw, fill_id, at in db.exec(
            select(TradeFill.trade_id, Fill.side, Fill.raw_email_id, Fill.id, Fill.executed_at).join(Fill, Fill.id == TradeFill.fill_id)
            .where(TradeFill.trade_id.in_([t.id for t in trades]), TradeFill.role == "entry")).all():
        entries[trade_id].append((wall_time(at), raw or "", str(fill_id), side))
    out = []
    for trade in sorted(trades, key=lambda t: wall_time(t.closed_at)):
        rows = sorted(entries.get(trade.id) or [])
        if not rows or any(side != "buy_to_open" for *_, side in rows):
            continue
        _, raw, fill_id, _ = rows[0]
        out.append({"trade": trade, "anchor": f"{trade.account_id}:{raw or fill_id}",
                    "contract": contract_label(trade.ticker, "option", trade.option_type, trade.strike, trade.expiration)})
    return out


def ping_text(trade, contract: str, telegram: bool) -> tuple[str, str]:
    pnl = float(trade.realized_pnl or 0)
    title = f"Closed {contract} · {_signed(pnl)}"
    facts = []
    if trade.pnl_pct is not None:
        facts.append(f"{float(trade.pnl_pct):+.0f}%")
    if trade.status == "expired":
        facts.append("expired")
    if (held := _held(trade.hold_duration_mins)):
        facts.append(f"held {held}")
    ask = ("Reply with a voice note: why you got in, why you got out. Saved on the trade." if telegram
           else "Tap to add a note on it (the pen or its mic): why you got in, why you got out.")
    return title, (f"{', '.join(facts)}.\n" if facts else "") + ask


def link(trade, anchor: str) -> str:
    from urllib.parse import quote
    from app.engine import phone
    path = phone.desk_link(f"/trades/{trade.id}", symbol=trade.ticker, note=anchor)
    return path if "note=" in path else f"{path}{'&' if '?' in path else '?'}note={quote(anchor, safe='')}"


def anchor_in(db: Session, ping: dict) -> str | None:
    """The position anchor of a close ping (a Telegram message the bot sent), or None when the message is not one: from
    its Open link (``note=``), else (no ``ALERT_APP_URL``, so no link) the one close ping with its title; None when that
    title belongs to more than one position."""
    from app.models import PhonePing
    for row in (ping.get("reply_markup") or {}).get("inline_keyboard") or []:
        for button in row:
            if (found := NOTE_IN_LINK.search(str(button.get("url") or ""))):
                return unquote(found.group(1))
    title = str(ping.get("text") or "").split("\n", 1)[0].strip()
    if not title.startswith("Closed "):
        return None
    found = set(db.exec(select(PhonePing.source_id).where(PhonePing.sender == SENDER, PhonePing.title == title)).all())
    return found.pop() if len(found) == 1 else None  # two positions behind one title: never guess which


def trade_for_anchor(db: Session, anchor: str) -> uuid.UUID | None:
    """The journal trade that holds the position's first entry fill now (trades are rebuilt; the anchor is the identity)."""
    from app.models import Fill, TradeFill
    account, _, key = (anchor or "").partition(":")
    try:
        account_id = uuid.UUID(account)
    except ValueError:
        return None
    if not key:
        return None
    match = [Fill.raw_email_id == key]
    try:
        match.append(Fill.id == uuid.UUID(key))  # a fill with no source key is anchored in its id
    except ValueError:
        pass
    return db.exec(select(TradeFill.trade_id).join(Fill, Fill.id == TradeFill.fill_id)
                   .where(Fill.account_id == account_id, or_(*match))).first()


def save_reply(db: Session, anchor: str, text: str) -> str:
    """A reply to a close ping saved as a note on its trade; the line to answer with."""
    from app.engine import trade_notes
    from app.engine.captures import CaptureError
    trade_id = trade_for_anchor(db, anchor)
    if trade_id is None:
        return "That trade is no longer in the journal, so the note was not saved."
    try:
        trade_notes.add(db, trade_id, text)
    except CaptureError as exc:
        return str(exc)
    return SAVED


# --- Tags -------------------------------------------------------------------------------------------------------------

SCHEMA = {
    "type": "object",
    "properties": {
        "setup": {"type": "string", "description": "The setup the note describes: one of the owner's labels when one fits, else a short snake_case label; unclear when the note does not say."},
        "mistakes": {"type": "array", "items": {"type": "string"}, "description": "Mistakes the note itself admits or describes, as the owner's labels when one fits; empty when none."},
        "cut_rule": {"type": "string", "enum": list(CUT_RULE), "description": "Does the note say he stuck to his cut rule (cut a loser on time) or broke it (held a loser, hoped, added below cost)? not_said when it says neither."},
        "why_out": {"type": ["string", "null"], "description": "Why he got out, in at most 10 words, from the note only."},
        "lesson": {"type": ["string", "null"], "description": "A lesson or next-time he states, in at most 12 words; null when he states none."},
    },
    "required": ["setup", "mistakes", "cut_rule", "why_out", "lesson"],
}

SYSTEM = ("You tag a retail options trader's own short note on one closed trade. Read only what the note says; never infer "
          "from the P&L what he did or meant. The facts are context for which trade it is. Use his existing labels when one "
          "fits. Answer with the JSON only.")


def vocabulary(db: Session) -> tuple[list[str], list[str]]:
    """The Opus trade tags' most used setups and mistakes."""
    from app.models import TradeAiTag
    setups, mistakes = Counter(), Counter()
    for setup, primary, listed in db.exec(select(TradeAiTag.setup, TradeAiTag.primary_mistake, TradeAiTag.mistakes_json)).all():
        setups[setup] += 1
        try:
            named = {m for m in json.loads(listed or "[]") if isinstance(m, str)}
        except ValueError:
            named = set()
        mistakes.update(named | ({primary} if primary else set()))
    return [s for s, _ in setups.most_common(VOCAB) if s], [m for m, _ in mistakes.most_common(VOCAB) if m and m != "none"]


def tag_message(note_text: str, trade, contract: str, setups: list[str], mistakes: list[str]) -> str:
    facts = {"contract": contract, "status": trade.status, "realized_pnl_usd": round(float(trade.realized_pnl or 0), 2),
             "pnl_pct": None if trade.pnl_pct is None else round(float(trade.pnl_pct), 1), "held_minutes": trade.hold_duration_mins}
    return (f"His setup labels: {', '.join(setups) or 'none yet'}\nHis mistake labels: {', '.join(mistakes) or 'none yet'}\n"
            f"Trade facts: {json.dumps(facts)}\nHis note: \"{note_text}\"")


def clean_tags(data: dict) -> dict:
    """The model's answer, bounded: labels as short snake_case words, the enum kept to its values."""
    def label(value) -> str:
        return re.sub(r"[^a-z0-9_]+", "_", str(value or "").strip().lower()).strip("_")[:40]
    cut = data.get("cut_rule")
    short = lambda value, n: (" ".join(str(value).split())[:n] or None) if value else None  # noqa: E731
    return {"setup": label(data.get("setup")) or "unclear",
            "mistakes": [m for m in dict.fromkeys(label(m) for m in (data.get("mistakes") or [])[:5]) if m and m != "none"],
            "cut_rule": cut if cut in CUT_RULE else "not_said",
            "why_out": short(data.get("why_out"), 120), "lesson": short(data.get("lesson"), 140)}


def untagged(db: Session, now: float, limit: int = TAG_PER_PASS) -> list:
    from app.models import TradeCaptureNote
    since = datetime.fromtimestamp(now, UTC).replace(tzinfo=None) - timedelta(days=TAG_DAYS)
    return db.exec(select(TradeCaptureNote).where(TradeCaptureNote.kind == "note", TradeCaptureNote.source_key.is_not(None),
                                                  TradeCaptureNote.tags_json.is_(None), TradeCaptureNote.created_at >= since)
                   .order_by(TradeCaptureNote.created_at).limit(limit)).all()


def tag_notes(db: Session, now: float, ask: Callable | None = None) -> int:
    """Tag up to ``TAG_PER_PASS`` untagged trade notes; how many were read (tagged or failed)."""
    from app.ai import api_runner
    from app.models import Trade
    notes = untagged(db, now)
    if not notes:
        return 0
    if ask is None:
        if not api_runner.configured():
            return 0  # no key: left untagged until there is one
    setups, mistakes = vocabulary(db)
    for note in notes:
        trade_id = trade_for_anchor(db, f"{note.account_id}:{note.source_key}")
        trade = db.get(Trade, trade_id) if trade_id else None
        if trade is None:
            note.tags_json = json.dumps({"error": "The trade is no longer in the journal."})
        else:
            contract = contract_label(trade.ticker, trade.instrument_type, trade.option_type, trade.strike, trade.expiration)
            try:
                message = tag_message(note.text, trade, contract, setups, mistakes)
                if ask is None:
                    answer = api_runner.ask(SYSTEM, message, SCHEMA, model=TAG_MODEL, kind=TAG_KIND, timeout=60)
                    tags, model = clean_tags(answer.data), answer.model
                else:
                    tags, model = clean_tags(ask(SYSTEM, message)), TAG_MODEL
                note.tags_json = json.dumps({**tags, "model": model})
            except api_runner.ApiUnavailable:
                db.rollback()
                return 0  # no key or the monthly cap: tried again next pass, nothing stored
            except Exception as exc:  # noqa: BLE001 - stored once, never retried (a retry would spend again)
                log.warning("Voice journal: note %s not tagged: %s", note.id, exc)
                note.tags_json = json.dumps({"error": f"{type(exc).__name__}: {str(exc)[:200]}"})
        db.add(note)
        db.commit()
    return len(notes)


def tags_for(db: Session, trade_ids: list[uuid.UUID]) -> dict[str, list[dict]]:
    """Each trade's tagged notes (oldest first): the note's ``text`` with its tags. Untagged and failed ones left out."""
    from app.engine import trade_notes
    from app.models import TradeCaptureNote
    notes = trade_notes.for_trades(db, trade_ids, with_ids=True)
    ids = [uuid.UUID(n["id"]) for rows in notes.values() for n in rows]
    if not ids:
        return {}
    stored = {str(n.id): n.tags_json for n in db.exec(select(TradeCaptureNote).where(TradeCaptureNote.id.in_(ids))).all()}
    out: dict[str, list[dict]] = {}
    for trade_id, rows in notes.items():
        tagged = []
        for n in rows:
            try:
                tags = json.loads(stored.get(n["id"]) or "null")
            except ValueError:
                tags = None
            if isinstance(tags, dict) and "error" not in tags:
                tagged.append({"text": n["text"], **tags})
        if tagged:
            out[trade_id] = tagged
    return out


# --- Said vs did (the leak bill's lines) ------------------------------------------------------------------------------

def said_vs_did(db: Session, judged: list[tuple]) -> dict | None:
    """The week's tagged notes against the fills: ``judged`` is (trade, contract label, the leak rules its fills broke,
    whether the fills could be priced where a hold rule might fire). A "followed" note on a trade with no rule broken and
    no prices there is ``unchecked``, never agreement. None when no judged trade has a tagged note."""
    tagged = tags_for(db, [trade.id for trade, *_ in judged])
    if not tagged:
        return None
    out = {"trades": len(judged), "noted": 0, "said_followed": 0, "agree": 0, "unchecked": 0, "contradicted": [], "owned": 0,
           "silent": [], "mistakes": Counter()}
    for trade, contract, rules, priced in judged:
        notes = tagged.get(str(trade.id))
        if not notes:
            continue
        out["noted"] += 1
        said = {n["cut_rule"] for n in notes}
        cut = "broke" if "broke" in said else "followed" if "followed" in said else "not_said"
        out["mistakes"].update(m for n in notes for m in n.get("mistakes") or [])
        if cut == "followed":
            out["said_followed"] += 1
            if rules:
                out["contradicted"].append(f"{contract} ({RULE_SAID.get(rules[0], rules[0])})")
            elif priced:
                out["agree"] += 1
            else:
                out["unchecked"] += 1
        elif cut == "broke":
            out["owned"] += 1
        elif rules:
            out["silent"].append(contract)
    return out


def lines(said: dict | None) -> list[str]:
    if not said or not said["noted"]:
        return []
    out = ["What you said vs what you did:", f"Notes on {said['noted']} of {said['trades']} trades."]
    if said["said_followed"]:
        line = f"You said you stuck to the cut on {said['said_followed']}; the fills agree on {said['agree']}"
        line += f" ({said['unchecked']} had no minute prices to check)." if said["unchecked"] else "."
        if said["contradicted"]:
            line += f" Not on {'; '.join(said['contradicted'][:3])}."
        out.append(line)
    if said["owned"]:
        out.append(f"You owned a rule break on {said['owned']}.")
    if said["silent"]:
        out.append(f"Broke a leak rule and the note didn't say so: {', '.join(said['silent'][:3])}.")
    if said["mistakes"]:
        out.append("Mistakes you named: " + ", ".join(f"{m.replace('_', ' ')} ×{n}" for m, n in said["mistakes"].most_common(4)) + ".")
    return out


# --- The loop ---------------------------------------------------------------------------------------------------------

class VoiceJournal:
    def __init__(self, engine, *, clock: Callable[[], float] = time.time, send=None, ask: Callable | None = None):
        self.engine, self.clock, self._send, self._ask = engine, clock, send, ask

    def ping_closes(self) -> list[str]:
        """One close ping per trade closed in the window; what happened to each, for the log and tests."""
        from app.engine import notification_policy, phone
        now = self.clock()
        if self._send is None and not phone.configured():
            return []
        results = []
        with Session(self.engine) as db:
            for row in just_closed(db, now):
                trade, anchor = row["trade"], row["anchor"]
                title, body = ping_text(trade, row["contract"], self._send is not None or phone.transport() == "telegram")
                ticket = notification_policy.decide(db, sender=SENDER, source_id=anchor, kind=KIND, title=title, body=body,
                                                    now=now, symbol=trade.ticker, trade_id=trade.id, new_only=True)
                if ticket.held:
                    results.append(f"held: {ticket.reason}")
                    continue
                path = link(trade, anchor)
                try:
                    if self._send is not None:
                        self._send(title, body, path=path)
                    else:
                        phone.send(title, body, kind=KIND, path=path, priority=2)
                except Exception as exc:  # noqa: BLE001 - at most once: a failed send may still have arrived
                    log.warning("Close note ping for %s failed: %s", row["contract"], exc)
                    results.append(f"failed: {type(exc).__name__}")
                    continue
                notification_policy.delivered(db, ticket, now)
                db.commit()
                results.append("sent")
        return results

    def run(self) -> None:
        if not enabled():
            return
        try:
            self.ping_closes()
        except Exception:  # noqa: BLE001
            log.exception("Voice journal close pings failed")
        try:
            with Session(self.engine) as db:
                tag_notes(db, self.clock(), self._ask)
        except Exception:  # noqa: BLE001
            log.exception("Voice journal tags failed")

    async def loop(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.run)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("Voice journal pass failed")
            await asyncio.sleep(LOOP_SECONDS)
