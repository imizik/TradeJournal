"""His cut-line ping on his own paper options (docs/copilot-lab.md § Paper), so practice trades get the same nudge as
real ones (``position_alerts``' deep-red alert, the one cut ping switched on in production since Dec 8, 2026).

A paper call or put he bought short-dated (``fill_interrupts.short_dated``) has a cut line,
``fill_interrupts.CUT_PCT`` under its own entry price (each paper buy is its own position, so its entry is its first
buy). Once it has been held ``position_alerts.HOLD_MINUTES`` of the regular session (one from an earlier day always
has) and its price is at or under that line, one PAPER ping (none when its own exit price sells it there or higher), then another every
``position_alerts.DEEP_RED_REPEAT_MINUTES`` while it stays there, at most ``position_alerts.DEEP_RED_MAX_PER_DAY`` a
session. A sale of any of it stops them for the day. The price is the desk's kept midpoint when it is under two minutes
old, else one quote read through the chart feed for those legs only, and only once a position is due to be judged.

Each ping is a ``cut`` event in the paper book (key ``cut:<position>:<day>:<n>``, so never twice), and goes through the
paper runner's own ping path (kind ``paper``). Switch: ``PAPER_CUT_PINGS`` (on unless set to ``false``). Paper only:
nothing is sold; it never writes fills, trades or accounts.
"""
from __future__ import annotations

import json
import logging
import os
import uuid
from datetime import date, datetime

from sqlmodel import Session

from app.engine import fill_interrupts, paper_book as pb, position_alerts
from app.engine.chart_math import ET
from app.models import PaperEvent, PaperRun

log = logging.getLogger(__name__)

MARK_FRESH_SECONDS = 120


def enabled() -> bool:
    return os.environ.get("PAPER_CUT_PINGS", "true").strip().lower() != "false"


def cut_of(position: dict) -> float | None:
    """The cut line (per share) of an open single paper option bought short-dated; None for anything else."""
    if position["instrument"] != "option" or position["status"] != "open" or not position.get("expiry"):
        return None
    if position["legs"][0]["action"] != "buy":
        return None
    opened = datetime.fromtimestamp(position["opened_at"], ET).date()
    if not fill_interrupts.short_dated(opened, date.fromisoformat(position["expiry"])):
        return None
    entry = abs(float(position["per_share"]))
    if entry <= 0:
        return None
    return fill_interrupts.cut_price(entry * position["multiplier"]) / position["multiplier"]


def _held_enough(position: dict, now: float, opens_at: float) -> bool:
    if datetime.fromtimestamp(position["opened_at"], ET).date() < datetime.fromtimestamp(now, ET).date():
        return True
    return now - max(position["opened_at"], opens_at) >= position_alerts.HOLD_MINUTES * 60


def _px(value: float) -> str:
    return f"{value:.2f}"


def _held_words(position: dict, now: float) -> str:
    minutes = int((now - position["opened_at"]) // 60)
    if minutes >= 24 * 60:
        return f"{minutes // (24 * 60)}d"
    return f"{minutes // 60}h {minutes % 60:02d}m" if minutes >= 60 else f"{minutes}m"


def watch(db: Session, run: PaperRun, events: list[PaperEvent], now: float, opens_at: float) -> list[dict]:
    """This minute's cut-line pings for the run's open paper options (each once, by its event's key)."""
    if not enabled():
        return []
    today = datetime.fromtimestamp(now, ET).date()
    due = [(p, cut) for p in pb.fold(events) if (cut := cut_of(p)) is not None
           and (p.get("exit_price") or 0.0) < cut  # an exit at or above the line sells it: nothing to nudge
           and p["expiry"] >= today.isoformat() and _held_enough(p, now, opens_at)]
    if not due:
        return []
    sent: dict[str, list[dict]] = {}
    prefix = f":{today.isoformat()}:"
    for e in events:
        if e.kind == "cut" and prefix in e.order_key:
            sent.setdefault(str(e.position_id), []).append({**json.loads(e.data_json), "at": pb._epoch(e.effective_at)})
    waiting = []
    for position, cut in due:
        before = sorted(sent.get(position["id"], []), key=lambda d: d["at"])
        if before:
            last = before[-1]
            if len(before) >= position_alerts.DEEP_RED_MAX_PER_DAY:
                continue
            if now - last["at"] < position_alerts.DEEP_RED_REPEAT_MINUTES * 60 - 1:
                continue
            if position["remaining"] < last["remaining"]:
                continue  # he sold some since the last one: quiet for the rest of the day
        waiting.append((position, cut, len(before)))
    if not waiting:
        return []
    legs = sorted({p["legs"][0]["quote"] for p, _c, _n in waiting})
    marks = pb._marks(legs)
    stale = [s for s in legs if s not in marks or now - marks[s]["at"] > MARK_FRESH_SECONDS]
    if stale:
        from app.engine import paper_challenge
        try:
            marks = {**marks, **paper_challenge._quote_marks(stale)}
        except pb.PaperError:
            pass
    out = []
    for position, cut, n in waiting:
        mark = marks.get(position["legs"][0]["quote"])
        if mark is None or now - mark["at"] > MARK_FRESH_SECONDS or mark["last"] > cut + 1e-9:
            continue
        key = f"cut:{position['id']}:{today.isoformat()}:{n}"
        entry = abs(float(position["per_share"]))
        loss = (mark["last"] - entry) * position["multiplier"] * position["remaining"]
        data = {"price": mark["last"], "price_at": mark["at"], "cut": cut, "entry": entry, "remaining": position["remaining"]}
        if not pb._store(db, run, uuid.UUID(position["id"]), "cut", key, now, data):
            continue
        again = f" Next reminder in {position_alerts.DEEP_RED_REPEAT_MINUTES} min while it stays under, until you sell."
        out.append({"source": key, "symbol": position["symbol"],
                    "title": f"PAPER · {position['label']} under your cut line",
                    "body": (f"Paper, not real money. Now {_px(mark['last'])}, your cut line is {_px(cut)} "
                             f"({fill_interrupts.CUT_PCT:.0%} under your {_px(entry)} entry), held {_held_words(position, now)}, "
                             f"{'−' if loss < 0 else '+'}${abs(loss):,.2f}. This is where you'd sell the real one: "
                             f"close it on the desk.{again if n + 1 < position_alerts.DEEP_RED_MAX_PER_DAY else ''}")})
    return out
