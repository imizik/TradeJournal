"""Server-owned passage references. The chat owns the quote, never a mutable report URL."""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta

from sqlalchemy import update
from sqlmodel import Session, select

from app.models import CopilotCarry, CopilotInvestigation


def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def fingerprint(item: dict) -> str:
    fields = item.get("findings") or {}
    return _digest(item.get("conclusion"), fields.get("summary"), fields.get("key_findings", []),
                   fields.get("counterpoints", []), fields.get("evidence_at"),
                   [(c.get("publisher"), c.get("published_at"), c.get("url")) for c in fields.get("citations", [])])


def make_receipt(thread, symbol: str, question: str, answer: str, pins: list) -> dict:
    # Only a digest and offsets live in the temporary handoff. No text or tool results to replay.
    return {"exchange": _digest(str(thread or ""), symbol, question, answer), "pins": pins}


def bind(db: Session, row: CopilotInvestigation, previous: list, transcript: list, *, creating: bool) -> None:
    """Keep unchanged exchanges. Only consume a matching server receipt for a new answer, in the save transaction."""
    if not row.symbol or row.source != "copilot" or row.main_day or not transcript:
        return
    from app.ai.copilot import CARRY_TTL_S

    for i, msg in enumerate(transcript):
        if not i or msg["role"] != "assistant" or transcript[i - 1]["role"] != "user" or msg.get("plan_context"):
            continue
        metrics = msg.get("metrics", {})
        turn = metrics.get("turn_id")
        if not turn or metrics.get("error"):
            continue
        question = transcript[i - 1]["content"]
        if i < len(previous):
            old = previous[i]
            if (old.get("claims") and old["content"] == msg["content"] and old["metrics"]["turn_id"] == turn
                    and previous[i - 1]["content"] == question):
                msg["claims"] = old["claims"]
            continue
        if "get_saved_research" not in metrics.get("tools", []):
            continue
        key = uuid.UUID(turn).hex
        record = db.get(CopilotCarry, key)
        if (not record or record.mode != "quotes"
                or record.saved_at < datetime.utcnow() - timedelta(seconds=CARRY_TTL_S)):
            continue
        try:
            receipt, = json.loads(record.items_json)
        except (TypeError, ValueError):
            continue
        if not isinstance(receipt, dict) or not isinstance(receipt.get("pins"), list):
            continue
        thread = "" if creating else str(row.id)
        if receipt.get("exchange") != _digest(thread, row.symbol, question, msg["content"]):
            continue
        # Only one save can bind this turn. A rolled-back save leaves the handoff usable.
        taken = db.execute(update(CopilotCarry).where(CopilotCarry.carry_id == key, CopilotCarry.mode == "quotes")
                           .values(mode="bound", items_json="[]"))
        if taken.rowcount == 1:
            msg["claims"] = receipt["pins"]


def for_display(db: Session, saved: dict) -> dict:
    """Compare only named research rows. Never copy the later report into the saved answer or its model context."""
    pins = [pin for msg in saved["transcript"] for pin in msg.get("claims", [])]
    if not pins:
        return saved
    model = CopilotInvestigation
    ids = {uuid.UUID(p["record_id"]) for p in pins}
    query = select(model.id, model.revision, model.conclusion, model.findings_json).where(
        model.symbol == saved["symbol"], model.source == "research_job", model.id.in_(ids))
    current = {}
    for key, revision, conclusion, findings in db.exec(query):
        item = {"conclusion": conclusion, "findings": json.loads(findings) if findings else None}
        current[str(key)] = revision, fingerprint(item)
    for pin in pins:
        revision, digest = current.get(pin["record_id"], (None, None))
        original = pin.pop("fingerprint")
        pin["current_revision"] = revision
        pin["state"] = ("unavailable" if revision is None else "unchanged"
                        if (revision, digest) == (pin["revision"], original) else "changed")
    return saved
