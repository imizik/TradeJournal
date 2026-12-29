"""Server-owned passage references. The chat owns the quote, never a mutable report URL."""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import update
from sqlmodel import Session, select

from app.models import CopilotCarry, CopilotInvestigation


def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def fingerprint(item: dict) -> str:
    fields = item.get("findings") or {}
    # The desk projection lifts evidence_at out of findings. Bind the same
    # timestamp in both shapes, including on the very first save.
    evidence_at = fields.get("evidence_at") or item.get("evidence_at")
    return _digest(item.get("conclusion"), fields.get("summary"), fields.get("key_findings", []),
                   fields.get("counterpoints", []), evidence_at,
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


_CODE = re.compile(r"(?<![\w-])[A-Z]-[1-9]\d{1,7}(?![\w-])")


def _changed_reference(line: str, item: dict, available: datetime) -> str | None:
    """For the simulated walkthrough only. A changed cited figure, never a verdict."""
    findings = item.get("findings") or {}
    citations = findings.get("citations") or []
    if len(citations) != 1:
        return None
    cite = citations[0]
    if not cite.get("publisher") or not re.fullmatch(r"https://[A-Za-z0-9.-]+(?:/[^\s?#@\\<>()\[\]]*)?", cite.get("url") or ""):
        return None
    try:
        published = datetime.fromisoformat(cite["published_at"].replace("Z", "+00:00"))
        if published.tzinfo is None or published.timestamp() > available.replace(tzinfo=UTC).timestamp():
            return None
    except (AttributeError, KeyError, ValueError, OverflowError):
        return None
    text = findings.get("summary") or ""
    old = line.split("” https://", 1)[0].removeprefix("- “").removesuffix("”")
    refs = set(_CODE.findall(old)) & set(_CODE.findall(text))
    if len(refs) != 1 or text in old:
        return None
    code = next(iter(refs))
    # Compare only a quantity belonging to this reference. A second subject, a new
    # date or an extra quantity in a subordinate phrase cannot generate the hint.
    def quantity(words: str):
        # Only a complete, asserted measurement can supply an ordinary change.
        # No free-floating ratio, changed verb, appended qualifier or reporting period.
        simple = re.fullmatch(re.escape(code) + r" (received|registered|logged|recorded) (\d{1,9}) ([a-z]+)"
                              r"(?: out of (\d{1,9}))?\.?", words)
        if simple:
            verb, n, unit, total = simple.groups()
            if not total or 0 <= int(n) <= int(total) and int(total) > 0:
                return verb, unit, total, n
            return None
        # In a dated register accept a cumulative count at a stated time or its
        # explicit correction. A new count is a reason to inspect, never a verdict.
        if re.search(r"\b(?:Q[1-4]|FY\d*|tentative|preliminary|provisional\w*|may|might|estimate\w*)\b", words, re.I):
            return None
        parts = re.split(r"[.!?]\s+", words)
        indexes = [i for i, part in enumerate(parts) if code in _CODE.findall(part)]
        if len(indexes) != 1 or set(_CODE.findall(parts[indexes[0]])) != {code}:
            return None
        i = indexes[0]
        tail = parts[i].split(code, 1)[-1].rstrip(".")
        ratio = r"(\d{1,9}) ([a-z]+) out of (\d{1,9})"
        clock = r"(?:[01]\d|2[0-3]):[0-5]\d(?: UTC)?"
        match = re.fullmatch(r" had " + ratio + r"(?: [a-z]+)? by " + clock, tail)
        if not tail and i + 1 < len(parts) and re.search(r"\b(?:correction|replaces)\b", parts[i], re.I):
            match = re.fullmatch(r"At " + clock + r"(?: on \d{1,2} [A-Z][a-z]+)? the final count was " +
                                 ratio + r"(?:, down from \d{1,9}|, up from \d{1,9})?\.?", parts[i + 1])
        if match and int(match[1]) <= int(match[3]) and int(match[3]) > 0:
            return "count", match[2], match[3], match[1]
        return None

    earlier, current = quantity(old), quantity(text)
    if not current or earlier == current:
        return None
    if earlier:
        return code if current[:3] == earlier[:3] else None
    # A first count needs an explicit denominator and a previously unquantified record.
    return code if current[0] == "count" and not re.search(r"\b\d+ [a-z]+ (?:out )?of \d+\b", old) else None


def for_display(db: Session, saved: dict, *, simulated: bool = False) -> dict:
    """Compare only named research rows. Never copy the later report into the saved answer or its model context."""
    pins = [(pin, msg) for msg in saved["transcript"] for pin in msg.get("claims", [])]
    if not pins:
        return saved
    model = CopilotInvestigation
    cited = {(p["record_id"], p["revision"]) for p, _ in pins}
    ids = {uuid.UUID(record_id) for record_id, _ in cited}
    query = select(model.id, model.revision, model.conclusion, model.findings_json, model.updated_at).where(
        model.symbol == saved["symbol"], model.source == "research_job", model.id.in_(ids))
    current = {}
    for key, revision, conclusion, findings, updated in db.exec(query):
        item = {"conclusion": conclusion, "findings": json.loads(findings) if findings else None}
        current[str(key)] = revision, fingerprint(item), item, updated
    for pin, msg in pins:
        revision, digest, item, updated = current.get(pin["record_id"], (None, None, None, None))
        original = pin.pop("fingerprint")
        pin["current_revision"] = revision
        pin["state"] = ("unavailable" if revision is None else "unchanged"
                        if (revision, digest) == (pin["revision"], original) else "changed")
        if (simulated and revision and revision > pin["revision"] and item and updated
                and (pin["record_id"], revision) not in cited):
            lines = msg["content"].split("\n")
            if 0 <= pin["line"] < len(lines) and (code := _changed_reference(lines[pin["line"]], item, updated)):
                pin["changed_reference"] = code
    return saved
