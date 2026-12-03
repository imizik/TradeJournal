"""The Shadow book's scorecard (docs/radar.md § Shadow book): what its own record says, put in front of every decision.

Until December 3, 2026 a turn saw its open positions and its last ten results, so it could not learn from the rest:
that day's review of 854 decisions found its plans followed through no better than its skips, and that one kind of
event (gap reversals) had gone against its own call on most of the days it fired. This is that review, kept current:
measured facts over the last ``SESSIONS`` sessions before today, no model call and no provider request (the Radar
file's recorded passes and the book's own rows only).

- ``signals``: every Radar event the book was offered a turn on (planned, skipped or left without a turn; a
  ``filtered`` event never reaches a turn and is not counted), by kind, then by kind and direction and by kind and
  time of day. Follow-through is the Radar scorecard's own measure (``radar_scorecard._after``): the stock's move
  against SPY in the event's direction, in percent, from the pass that first saw it to the pass nearest 60 minutes
  later (``60m``), and to the session's last usable recorded pass (``to_last_pass``: normally the close, earlier when
  Radar stopped recording that day, so it is never called the close). ``kept_going_*_pct`` is the share above zero
  and ``went_against_*_pct`` the share below it; a flat reading is neither, so a low first number alone is not
  evidence of moves the other way.
- ``by_decision``: the same measure split by what the book did with the event. It describes the events, not the
  book's filter: the plan's direction, entry and exit are not in it.
- ``trades``: the book's own closed positions by event kind and by whether the plan went with the event's direction
  or against it: how many, how many green and red, dollars, the average win and the average loss (a flat result is
  neither).

What a row is measured on is said on the row, because it is rarely everything: ``offered`` counts every event, and
each horizon has its own ``measured_*`` events and ``sessions_*`` (an event in the session's last hour has no
60-minute pass; Radar prunes quotes after ``radar_store.RETENTION_SESSIONS`` sessions; a pass or a price can be
missing), with that horizon's numbers over those only, None when there are none. Sessions matter as much as events:
events cluster on the days a rule fires, so sixty events on three sessions are three observations. A split with fewer
than ``MIN_ROW`` measured events is left out.

It is a relative price path, not a trade: no entry, exit or cost is modelled, a stock can lead SPY while falling, a
group event is measured on its first-listed stock, a ``relative_to_sector`` event is still measured against SPY (not
the sector its call is about), and an event the book skipped has no result of its own. The turn's
prompt says so (``shadow_turn.SYSTEM_PROMPT``).
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime

from sqlmodel import Session, col, select

from app.engine import radar_scorecard
from app.engine.chart_math import ET
from app.engine.radar_store import RadarStore
from app.models import ShadowBookDecision, ShadowBookEvent

SESSIONS = 30  # the scorecard's window: the last this many sessions the book decided in, before today
MIN_ROW = 10  # a split (direction, time of day, decision) with fewer measured events (on either horizon) is left out
OFFERED = ("plan", "skip", "not_decided", "error")  # a turn was due: everything but ``filtered``
DECISION = {"plan": "planned", "skip": "skipped", "not_decided": "no turn", "error": "turn failed"}
BUCKETS = ((9 * 60 + 45, "09:30-09:45"), (10 * 60 + 30, "09:45-10:30"), (24 * 60, "after 10:30"))


def _bucket(first_seen_at: str) -> str:
    seen = datetime.fromisoformat(first_seen_at.replace("Z", "+00:00")).astimezone(ET)
    minute = seen.hour * 60 + seen.minute
    return next(label for end, label in BUCKETS if minute < end)


def _follow(rows: list[dict]) -> dict:
    """One row's numbers: every event offered, then each horizon over the events, and the sessions, it was measured on
    (always named, zero included, so a row never shows a rate without its own denominator)."""
    out = {"offered": len(rows)}
    for name, key in (("60m", "hour"), ("to_last_pass", "close")):
        seen = [r for r in rows if r[key] is not None]
        values = [r[key] for r in seen]
        out.update({f"measured_{name}": len(values), f"sessions_{name}": len({r["session"] for r in seen}),
                    f"kept_going_{name}_pct": round(100 * sum(v > 0 for v in values) / len(values)) if values else None,
                    f"went_against_{name}_pct": round(100 * sum(v < 0 for v in values) / len(values)) if values else None,
                    f"avg_{name}_vs_spy_pct": round(sum(values) / len(values), 2) if values else None})
    return out


def _measured(rows: list[dict]) -> int:
    return max(sum(r["hour"] is not None for r in rows), sum(r["close"] is not None for r in rows))


def _trades(rows: list[dict]) -> dict:
    pnl = [r["pnl"] for r in rows]
    wins, losses = [p for p in pnl if p > 0], [p for p in pnl if p < 0]
    return {"trades": len(pnl), "sessions": len({r["session"] for r in rows}), "green": len(wins), "red": len(losses),
            "pnl_usd": round(sum(pnl), 2), "avg_win_usd": round(sum(wins) / len(wins), 2) if wins else None,
            "avg_loss_usd": round(sum(losses) / len(losses), 2) if losses else None}


def read(db: Session, today: date) -> list[dict] | None:
    """The book's own rows for a decision made ``today``, as plain data (the journal database only, so the caller can
    give its connection back before the Radar file is read); None before the book has a finished session."""
    days = db.exec(select(ShadowBookDecision.session_date).where(ShadowBookDecision.session_date < today)
                   .where(col(ShadowBookDecision.status).in_(OFFERED)).distinct()
                   .order_by(col(ShadowBookDecision.session_date).desc()).limit(SESSIONS)).all()
    if not days:
        return None
    decisions = db.exec(select(ShadowBookDecision).where(col(ShadowBookDecision.session_date).in_(days))
                        .where(col(ShadowBookDecision.status).in_(OFFERED))).all()
    exits = {e.decision_id: json.loads(e.data_json) for e in db.exec(
        select(ShadowBookEvent).where(ShadowBookEvent.event_type == "exit")
        .where(col(ShadowBookEvent.decision_id).in_([d.id for d in decisions if d.status == "plan"]))).all()}
    return [{"session": d.session_date.isoformat(), "status": d.status, "event": json.loads(d.event_json),
             "plan": json.loads(d.plan_json) if d.plan_json else None, "exit": exits.get(d.id)} for d in decisions]


def measure(history: list[dict], store: RadarStore) -> dict:
    """The scorecard from ``read``'s rows and the Radar file's recorded passes."""
    passes: dict[str, list[dict]] = {}
    prices: dict = {}
    offered, closed = [], []
    for row in history:
        event, session = row["event"], row["session"]
        kind, direction = event.get("kind"), event.get("direction")
        if not kind or direction not in ("up", "down") or not event.get("symbols") or not event.get("first_seen_at"):
            continue
        if session not in passes:
            passes[session] = sorted((p for p in store.passes(session) if p["status"] in radar_scorecard.USABLE),
                                     key=lambda p: (p["started_at"], p["id"]))
        after = radar_scorecard._after(store, event, passes[session], True, prices)
        offered.append({"kind": kind, "direction": direction, "session": session, "decision": row["status"],
                        "when": _bucket(event["first_seen_at"]), "hour": after["hour_pct"], "close": after["close_pct"]})
        result = row["exit"]
        if result is not None and result.get("pnl") is not None and row["plan"]:
            long = row["plan"].get("direction") == "long"
            closed.append({"kind": kind, "session": session, "pnl": float(result["pnl"]),
                           "side": "with the event" if long == (direction == "up") else "against the event"})

    def grouped(rows: list[dict], *keys: str) -> dict[tuple, list[dict]]:
        out: dict[tuple, list[dict]] = defaultdict(list)
        for row in rows:
            out[tuple(row[k] for k in keys)].append(row)
        return dict(sorted(out.items()))

    signals = []
    for (kind,), rows in grouped(offered, "kind").items():
        splits = [{label: value, **_follow(part)} for label in ("direction", "when")
                  for (value,), part in grouped(rows, label).items() if _measured(part) >= MIN_ROW and len(part) < len(rows)]
        signals.append({"kind": kind, **_follow(rows), "splits": splits})
    by_decision = [{"kind": kind, "you": DECISION[status], **_follow(rows)}
                   for (kind, status), rows in grouped(offered, "kind", "decision").items()
                   if status in DECISION and _measured(rows) >= MIN_ROW]
    trades = [{"kind": kind, "side": side, **_trades(rows)} for (kind, side), rows in grouped(closed, "kind", "side").items()]
    days = sorted({row["session"] for row in history})
    return {"window": {"sessions": len(days), "from": days[0], "to": days[-1],
                       "sessions_measured": len({r["session"] for r in offered if r["hour"] is not None or r["close"] is not None})},
            "signals": signals, "by_decision": by_decision, "trades": trades,
            "all_trades": _trades(closed) if closed else None}


def build(db: Session, store: RadarStore, today: date) -> dict | None:
    """``read`` then ``measure`` in one call, for a caller that may hold its database session through both."""
    history = read(db, today)
    return None if history is None else measure(history, store)
