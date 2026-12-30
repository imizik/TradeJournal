"""Saved Copilot Lab investigations and research results (docs/copilot-lab.md).

One record for three writers: the interactive copilot (``source="copilot"``, saved by the lab page), background
research jobs (``source="research_job"``, saved in-process with ``save_research_result``) and Jo's imported research
(``source="jo"``, ``save_jo_result``; docs/agent/dots-integration.md § Jo research role). A record holds text and
references only: a transcript, evidence references (tool + as-of, never the data) and optional cited findings.
An answer's proposal cards ride in its message with what the owner did with each (``outcome``), so a card comes back
after a reload as it was left. Nothing here creates or links follow-ups, plans, decisions, memories or watches: a
stored card is only a card, and Confirm on the page is still the only way anything is made.

Plain Python, no HTTP: pass a ``Session`` or let each call open its own.
"""
from __future__ import annotations

import json
import logging
import math
import re
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from typing import Iterator, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, field_validator
from sqlalchemy import or_, update as sql_update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.models import CopilotInvestigation

log = logging.getLogger(__name__)

SYMBOL_PATTERN = r"^[A-Z][A-Z0-9.\-]{0,9}$"
MAX_MESSAGE_CHARS = 20_000
MAX_TRANSCRIPT_CHARS = 400_000  # message text and stored cards together
MAX_PROPOSALS = 7  # per answer: it may make two, a week review's practice card can join them, and three desk actions
PROPOSAL_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,120}$")
CLIENT_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")  # what the capture, time-stop and memory saves replay on
Source = Literal["copilot", "research_job", "jo"]


class InvestigationError(ValueError):
    """``code`` is ``not_found``, ``stale`` or ``too_long``."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PartResult(_Strict):
    state: Literal["done", "failed"]
    text: str = Field("", max_length=500)


class PlanFields(_Strict):
    """A confirmed plan card's fields as the owner left them (the inputs' text)."""
    thesis: str = Field("", max_length=300)
    contract: str = Field("", max_length=80)
    entry: str = Field("", max_length=24)
    invalidation: str = Field("", max_length=24)
    target: str | None = Field(None, max_length=24)  # optional: absent on a plan without one and on every older card
    time_stop: str = Field("", max_length=80)
    size_note: str = Field("", max_length=120)
    horizon: Literal["", "day", "swing", "long"] = ""  # how often the desk checks in (day_journal.HORIZONS)


class ProposalOutcome(_Strict):
    """What the owner did with a card. ``confirmed``: Confirm ran (``note`` is what it said, ``text`` the words a memory
    or practice saved; a plan card keeps each part's result and its fields). ``dismissed``: the card stays hidden."""
    state: Literal["confirmed", "dismissed"]
    note: str | None = Field(None, max_length=500)
    text: str | None = Field(None, max_length=4000)
    parts: dict[Literal["plan", "entry", "invalidation", "timeStop"], PartResult] | None = None
    fields: PlanFields | None = None


def _saved_proposal(card: dict) -> dict:
    """One stored card: the proposal as propose_plan validated it, its id, the price it was drafted at, the card's
    client id and its outcome. Raises ValueError for anything else."""
    from app.ai import copilot_tools
    if not isinstance(card, dict):
        raise ValueError("a proposal is an object")
    rest = dict(card)
    pid, client_id, outcome = rest.pop("id", None), rest.pop("client_id", None), rest.pop("outcome", None)
    last, as_of = rest.pop("last", None), rest.pop("as_of", None)
    if not isinstance(pid, str) or not PROPOSAL_ID.match(pid):
        raise ValueError("a proposal needs its id")
    if client_id is not None and (not isinstance(client_id, str) or not CLIENT_ID.match(client_id)):
        raise ValueError("a proposal's client_id is 8-64 letters, digits, - or _")
    if last is not None and (isinstance(last, bool) or not isinstance(last, (int, float)) or not math.isfinite(last) or last <= 0):
        raise ValueError("a proposal's last price must be positive")
    if as_of is not None and not (isinstance(as_of, (int, float)) and not isinstance(as_of, bool) or isinstance(as_of, str) and len(as_of) <= 40):
        raise ValueError("a proposal's as_of is a time")
    if rest.get("kind") == "practice":
        rest.pop("label", None)  # derived from the measure and target
    if rest.get("kind") == "desk_action":
        # A desk action card keeps its price and time with its own checks (copilot_actions.saved).
        from app.ai import copilot_actions
        rest.pop("kind")
        rest.update({k: v for k, v in (("last", last), ("as_of", as_of)) if v is not None})
        try:
            out = {"id": pid, "kind": "desk_action", **copilot_actions.saved(rest)}
        except copilot_tools.ToolInputError as exc:
            raise ValueError(f"proposal {pid}: {exc}") from None
        return _with_outcome(out, pid, client_id, outcome)
    if rest.get("kind") == "paper_order":
        # A paper order card keeps its own checked fields (copilot_paper_draft.saved); it never had a last or as_of.
        from app.ai import copilot_paper_draft
        rest.pop("kind")
        try:
            out = {"id": pid, "kind": "paper_order", **copilot_paper_draft.saved(rest)}
        except copilot_tools.ToolInputError as exc:
            raise ValueError(f"proposal {pid}: {exc}") from None
        return _with_outcome(out, pid, client_id, outcome)
    try:
        out = {"id": pid, **copilot_tools._proposal(rest)}
    except copilot_tools.ToolInputError as exc:
        raise ValueError(f"proposal {pid}: {exc}") from None
    if out["kind"] in ("watch", "trade_plan"):
        out.update({k: v for k, v in (("last", last), ("as_of", as_of)) if v is not None})
    return _with_outcome(out, pid, client_id, outcome)


def _with_outcome(out: dict, pid: str, client_id, outcome) -> dict:
    if client_id is not None:
        out["client_id"] = client_id
    if outcome is not None:
        try:
            out["outcome"] = ProposalOutcome.model_validate(outcome).model_dump(exclude_none=True)
        except ValidationError as exc:
            raise ValueError(f"proposal {pid} outcome: {exc.errors()[0]['msg']}") from None
    return out


class AnswerMetrics(_Strict):
    """How one answer went: the speed, model and tool names of its turn, and the error code if it ended in one."""
    first_text_ms: int | None = Field(None, ge=0, le=3_600_000)
    total_ms: int | None = Field(None, ge=0, le=3_600_000)
    rounds: int | None = Field(None, ge=0, le=1000)
    model: str | None = Field(None, max_length=80)
    backend: str | None = Field(None, max_length=40)
    tools: list[str] | None = Field(None, max_length=50)
    error: str | None = Field(None, max_length=80)
    turn_id: str | None = Field(None, pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")  # its copilot_turn row

    @field_validator("tools")
    @classmethod
    def short_names(cls, names: list[str] | None) -> list[str] | None:
        if names and any(len(n) > 64 for n in names):
            raise ValueError("a tool name is at most 64 characters")
        return names


class SavedMessage(_Strict):
    plan_context: Literal[True] | None = None  # copied context for a plan; not another model answer
    exchange_id: str | None = Field(None, pattern=r"^[A-Za-z0-9_-]{8,64}$")  # replay key for a daily answer
    role: Literal["user", "assistant"]
    content: str = Field(max_length=MAX_MESSAGE_CHARS)
    # Display only. The assistant's content is the answer used for history, reviews and speech.
    original_wording: str | None = Field(None, min_length=1, max_length=MAX_MESSAGE_CHARS)
    rating: Literal["helped", "didnt"] | None = None  # the owner's one-tap verdict on an answer; absent on older records
    metrics: AnswerMetrics | None = None
    proposals: list[dict] | None = Field(None, max_length=MAX_PROPOSALS)  # an answer's cards; absent on older records

    @field_validator("original_wording")
    @classmethod
    def assistant_only(cls, value: str | None, info: ValidationInfo) -> str | None:
        if value is not None and (info.data.get("role") != "assistant" or not info.data.get("content")):
            raise ValueError("Only an answer can have original wording.")
        return value

    @field_validator("proposals")
    @classmethod
    def valid_cards(cls, cards: list[dict] | None) -> list[dict] | None:
        if not cards:
            return None
        return [_saved_proposal(card) for card in cards]


class EvidenceLink(_Strict):
    """A web result reference only. Do not archive query strings, fragments or credentials."""
    url: str = Field(max_length=500, pattern=r"^https://[A-Za-z0-9.-]+(?:/[^\s?#@\\]*)?$")
    title: str = Field(min_length=1, max_length=160)


class EvidenceRef(_Strict):
    """Which tool a result relied on and how old its data was; never the data."""
    tool: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    as_of: str | float | None = None
    source_id: str | None = Field(None, pattern=r"^[A-Za-z0-9_-]{1,128}$")
    # "proposal" only so a page saved before proposals were left out of evidence still saves.
    kind: Literal["recorded", "fetched", "cached", "simulated", "replay", "saved", "proposal"] | None = None
    message: int | None = Field(None, ge=0)  # transcript index of the answer that used it
    state: Literal["ok", "unavailable", "partial", "stale"] | None = None
    links: list[EvidenceLink] | None = Field(None, max_length=8)

    @field_validator("links")
    @classmethod
    def web_references(cls, links: list[EvidenceLink] | None, info: ValidationInfo) -> list[EvidenceLink] | None:
        if links and info.data.get("tool") != "web_search":
            raise ValueError("only web searches have result links")
        return links


class Citation(_Strict):
    url: str = Field(max_length=500)
    publisher: str | None = Field(None, max_length=120)
    published_at: str | None = Field(None, max_length=40)
    title: str | None = Field(None, max_length=300)

    @field_validator("url")
    @classmethod
    def web_url(cls, value: str) -> str:
        if not value.startswith(("https://", "http://")):
            raise ValueError("citation url must be http(s)")
        return value


class Findings(_Strict):
    summary: str = Field(min_length=1, max_length=2000)
    key_findings: list[str] = Field(default_factory=list, max_length=12)
    counterpoints: list[str] = Field(default_factory=list, max_length=12)
    what_would_change: list[str] = Field(default_factory=list, max_length=8)
    citations: list[Citation] = Field(default_factory=list, max_length=30)
    # Jo's full research text (source "jo"): kept here, a tool result, never as a transcript answer.
    report: str | None = Field(None, max_length=12_000)
    # The market moment the evidence describes, when it is not "now" (a replay job): ISO 8601 with an offset.
    evidence_at: str | None = Field(None, max_length=40)

    @field_validator("evidence_at")
    @classmethod
    def aware_time(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("evidence_at must be an ISO 8601 time")
        if parsed.tzinfo is None:
            raise ValueError("evidence_at needs a UTC offset")
        return parsed.isoformat()

    @field_validator("key_findings", "counterpoints", "what_would_change")
    @classmethod
    def short_items(cls, items: list[str]) -> list[str]:
        if any(len(item) > 500 for item in items):
            raise ValueError("each item is at most 500 characters")
        return items


class InvestigationFields(_Strict):
    title: str = Field(min_length=1, max_length=120)
    symbol: str | None = Field(None, pattern=SYMBOL_PATTERN)
    status: Literal["open", "closed"] = "open"
    conclusion: str | None = Field(None, max_length=280)
    transcript: list[SavedMessage] = Field(default_factory=list, max_length=200)
    evidence: list[EvidenceRef] = Field(default_factory=list, max_length=400)
    findings: Findings | None = None  # None on an update keeps the saved findings

    @field_validator("transcript")
    @classmethod
    def one_card_per_id(cls, transcript: list[SavedMessage]) -> list[SavedMessage]:
        ids = [p["id"] for m in transcript for p in m.proposals or ()]
        if len(set(ids)) != len(ids):
            raise ValueError("each proposal in an investigation has its own id")  # its outcome is recorded by id
        return transcript


@contextmanager
def _session(session: Session | None) -> Iterator[Session]:
    if session is not None:
        yield session
        return
    from app.database import engine
    with Session(engine) as own:
        yield own


def _main_at_capacity(row: CopilotInvestigation) -> bool:
    # Leave room for a full new question/answer, its cards and evidence references.
    return bool(row.main_day and (len(json.loads(row.transcript_json)) >= 180
                or len(row.transcript_json) >= 300_000 or len(json.loads(row.evidence_json)) >= 320))


def main_chat(db: Session, day: date) -> dict:
    """Resolve the current segment. The primary key converges concurrent opens on both databases."""
    latest = db.exec(select(CopilotInvestigation).where(CopilotInvestigation.main_day == day)
                     .order_by(CopilotInvestigation.created_at.desc()).limit(1)).first()
    if latest and not _main_at_capacity(latest):
        return full(latest)
    # Derive the successor from the observed segment; a concurrent insert cannot skip a part.
    part = int(latest.title.rsplit(" · Part ", 1)[1]) + 1 if latest and " · Part " in latest.title else 2 if latest else 1
    key = uuid.uuid5(uuid.NAMESPACE_URL, f"tradejournal:desk:main:{day}:{part}")
    row = CopilotInvestigation(id=key, main_day=day, transcript_json="[]", evidence_json="[]",
                               title=f"Main chat · {day}" + (f" · Part {part}" if part > 1 else ""))
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.get(CopilotInvestigation, key)
        if existing is None:
            raise
        row = existing
    return full(row)


def main_history(db: Session, before: datetime | None = None) -> list[dict]:
    # A day the Desk was only opened on has an empty segment; the archive lists days with something said.
    query = select(CopilotInvestigation).where(CopilotInvestigation.main_day.is_not(None), CopilotInvestigation.transcript_json != "[]")
    if before:
        query = query.where(CopilotInvestigation.created_at < before)
    return [summary(row) for row in db.exec(query.order_by(CopilotInvestigation.created_at.desc()).limit(30))]


def summary(row: CopilotInvestigation) -> dict:
    return {"id": str(row.id), "main_day": row.main_day.isoformat() if row.main_day else None, "main_at_capacity": _main_at_capacity(row), "source": row.source, "title": row.title, "symbol": row.symbol, "status": row.status,
            "conclusion": row.conclusion, "revision": row.revision, "message_count": len(json.loads(row.transcript_json)),
            "has_findings": row.findings_json is not None,
            "created_at": row.created_at.isoformat() + "Z", "updated_at": row.updated_at.isoformat() + "Z"}


def full(row: CopilotInvestigation) -> dict:
    return {**summary(row), "transcript": json.loads(row.transcript_json), "evidence": json.loads(row.evidence_json),
            "findings": json.loads(row.findings_json) if row.findings_json else None}


def _outcomes(transcript: list[dict]) -> dict[str, dict]:
    return {p["id"]: p["outcome"] for m in transcript for p in m.get("proposals") or () if p.get("outcome")}


def _kept(outcome: dict | None, stored: dict | None) -> dict | None:
    """A saved outcome is never lost to a save from a window that had not seen it, and a confirmed card stays
    confirmed (a dismiss elsewhere cannot hide what was made)."""
    if stored is None or (outcome is not None and (outcome["state"] == "confirmed" or stored["state"] == "dismissed")):
        return outcome
    return stored


def _keep_legacy_references(previous: list[dict], transcript: list[dict], stored: list[dict], refs: list[dict]) -> None:
    """An old browser rewrites each read as just tool, time, kind and message on rename."""
    def grouped(items):
        groups = {}
        for ref in items:
            groups.setdefault(ref.get("message"), []).append(ref)
        return groups

    before, after = grouped(stored), grouped(refs)
    for i, (old, new) in enumerate(zip(previous, transcript)):
        if any(old.get(key) != new.get(key) for key in ("role", "content", "exchange_id", "plan_context")):
            break
        if new["role"] != "assistant" or i not in before or i not in after:
            continue
        # Compare the entire ordered list before restoring anything, including duplicate reads.
        projected = [{**{k: r[k] for k in ("message", "tool", "as_of") if k in r},
                      "kind": r.get("kind") or "cached"} for r in before[i]]
        if projected == after[i]:
            for incoming, original in zip(after[i], before[i]):
                incoming.clear()
                incoming.update(original)


def _fill(row: CopilotInvestigation, fields: InvestigationFields, stored: dict[str, dict] | None = None,
          stored_ratings: dict[int, tuple[str, str]] | None = None, previous: list[dict] | None = None,
          db: Session | None = None) -> None:
    transcript = [m.model_dump(exclude_none=True) for m in fields.transcript]
    for i, m in enumerate(transcript):  # a rating tapped in another window is not lost to a save that had not seen it
        kept = (stored_ratings or {}).get(i)
        if kept and "rating" not in m and m["role"] == "assistant" and m["content"] == kept[1]:
            m["rating"] = kept[0]
    for card in (p for m in transcript for p in m.get("proposals") or ()):
        if (outcome := _kept(card.get("outcome"), (stored or {}).get(card["id"]))) is not None:
            card["outcome"] = outcome
    same_scope = previous is None or fields.symbol == row.symbol
    if previous and same_scope:
        # A browser opened before this field shipped can still rename the investigation. Restore it only
        # on the unchanged prefix, never onto a new answer to a different question.
        for old, new in zip(previous, transcript):
            if any(old.get(key) != new.get(key) for key in ("role", "content", "exchange_id", "plan_context")):
                break
            if "original_wording" in old:
                new["original_wording"] = old["original_wording"]
    size = sum(len(m["content"]) + len(m.get("original_wording", ""))
               + (len(json.dumps(m["proposals"])) if "proposals" in m else 0) for m in transcript)
    if size > MAX_TRANSCRIPT_CHARS:
        raise InvestigationError("too_long", "This investigation is too long to save; start a new one.")
    row.title, row.symbol, row.status = fields.title.strip() or "Untitled", fields.symbol, fields.status
    row.conclusion = (fields.conclusion or "").strip() or None
    refs = [e.model_dump(exclude_none=True) for e in fields.evidence]
    if previous and refs and not any(e.model_fields_set & {"source_id", "links", "state"} for e in fields.evidence):
        _keep_legacy_references(previous, transcript, json.loads(row.evidence_json), refs)
    if db is not None and same_scope:
        from app.engine.copilot_quotes import bind
        bind(db, row, previous or [], transcript, creating=previous is None)
    row.transcript_json = json.dumps(transcript)
    row.evidence_json = json.dumps(refs)
    if fields.findings is not None:
        row.findings_json = json.dumps(fields.findings.model_dump(exclude_none=True))


def _link_turns(db: Session, row: CopilotInvestigation) -> None:
    """Point the saved answers' ``copilot_turn`` rows at this conversation (docs/copilot-lab.md § Measuring the copilot).
    Its own transaction after the save: a failure here never undoes the save."""
    from app.ai import copilot_spend
    ids = [m.get("metrics", {}).get("turn_id") for m in json.loads(row.transcript_json) if m.get("metrics", {}).get("turn_id")]
    if not ids:
        return
    try:
        copilot_spend.link(db, row.id, ids)
    except Exception:  # noqa: BLE001 - bookkeeping; the conversation is already saved
        db.rollback()
        log.warning("copilot turns not linked to %s", row.id, exc_info=True)


def _row(db: Session, investigation_id: str | uuid.UUID) -> CopilotInvestigation:
    try:
        key = investigation_id if isinstance(investigation_id, uuid.UUID) else uuid.UUID(str(investigation_id))
    except ValueError:
        raise InvestigationError("not_found", "No such investigation.")
    row = db.get(CopilotInvestigation, key)
    if row is None:
        raise InvestigationError("not_found", "No such investigation.")
    return row


def create(fields: InvestigationFields, source: Source = "copilot", session: Session | None = None) -> dict:
    with _session(session) as db:
        row = CopilotInvestigation(source=source, title=fields.title, transcript_json="[]", evidence_json="[]")
        _fill(row, fields, db=db)
        db.add(row)
        db.commit()
        db.refresh(row)
        _link_turns(db, row)
        return full(row)


def update(investigation_id: str | uuid.UUID, fields: InvestigationFields, revision: int,
           session: Session | None = None) -> dict:
    """Replace the record's fields; ``revision`` must be the one it was read at. The source never changes."""
    with _session(session) as db:
        row = _locked_row(db, investigation_id)
        if revision != row.revision:
            raise InvestigationError("stale", "This investigation changed in another window. Reload it before saving.")
        if row.main_day is not None:
            raise InvestigationError("stale", "Main chat saves new exchanges individually.")
        stored = json.loads(row.transcript_json)
        ratings = {i: (m["rating"], m["content"]) for i, m in enumerate(stored) if m.get("rating")}
        _fill(row, fields, _outcomes(stored), ratings, previous=stored, db=db)
        row.revision = revision + 1
        row.updated_at = datetime.utcnow()
        db.add(row)
        db.commit()
        db.refresh(row)
        _link_turns(db, row)
        return full(row)


def _locked_row(db: Session, investigation_id: str | uuid.UUID) -> CopilotInvestigation:
    row = _row(db, investigation_id)
    # Serialize all transcript writers before checking the revision or consuming a one-use receipt.
    db.execute(sql_update(CopilotInvestigation).where(CopilotInvestigation.id == row.id)
               .values(revision=CopilotInvestigation.revision).execution_options(synchronize_session=False))
    db.refresh(row)
    return row


def append_main(db: Session, key: str, exchange: InvestigationFields) -> dict:
    """Append to the committed transcript under the feedback/write lock; a device never replaces its peer's turns."""
    if [m.role for m in exchange.transcript] != ["user", "assistant"] or any(e.message not in (0, 1) for e in exchange.evidence):
        raise InvestigationError("invalid", "Expected one question and answer with their evidence.")
    row = _locked_row(db, key)
    if not row.main_day:
        raise InvestigationError("not_found", "No such Main chat.")
    receipt = exchange.transcript[1].exchange_id
    if not receipt:
        raise InvestigationError("invalid", "This Main exchange needs a replay key.")
    if any(m.get("exchange_id") == receipt for m in json.loads(row.transcript_json)):
        return full(row)
    if _main_at_capacity(row):
        # A lost response may have committed to a later part, which can itself be full by the retry.
        for other in db.exec(select(CopilotInvestigation).where(CopilotInvestigation.main_day == row.main_day,
                             CopilotInvestigation.created_at > row.created_at,
                             CopilotInvestigation.transcript_json.contains(receipt, autoescape=True))):
            if any(m.get("exchange_id") == receipt for m in json.loads(other.transcript_json)):
                return full(other)
        successor = main_chat(db, row.main_day)
        row = _locked_row(db, successor["id"])
    old = json.loads(row.transcript_json)
    if any(m.get("exchange_id") == receipt for m in old):
        return full(row)
    evidence = json.loads(row.evidence_json)
    incoming = [m.model_dump(exclude_none=True) for m in exchange.transcript]
    # Model card IDs can repeat in different simultaneous turns. Their saved positions never move.
    for i, card in enumerate(incoming[1].get("proposals", [])):
        card["id"] = f"main-{len(old) + 1}-{i}"
        if card.get("kind") == "trade_plan":
            # Store the actionable draft once, under the identity that confirmations, alerts and the board use.
            plan_key = uuid.uuid5(row.id, "plan:" + card["id"])
            child = CopilotInvestigation(id=plan_key, title=f"{card['symbol']} plan · {row.main_day}", transcript_json="[]", evidence_json="[]")
            _fill(child, InvestigationFields(title=child.title, symbol=card["symbol"], transcript=[incoming[0],
                  {"role": "assistant", "content": incoming[1]["content"], "plan_context": True, "proposals": [card]}],
                  evidence=exchange.evidence))
            db.add(child)
    evidence += [{**e.model_dump(exclude_none=True), "message": len(old) + e.message} for e in exchange.evidence]
    try:
        fields = InvestigationFields(title=row.title, transcript=old + incoming, evidence=evidence)
    except ValidationError as exc:
        raise InvestigationError("too_long", "This exchange exceeds the saved chat limits.") from exc
    _fill(row, fields)
    row.revision += 1
    row.updated_at = datetime.utcnow()
    db.add(row)
    db.commit()
    db.refresh(row)
    _link_turns(db, row)
    return full(row)


def main_plan_thread(db: Session, key: str, proposal_id: str) -> dict:
    """A daily plan card opens one stable, symbol-scoped plan thread. Opening it never confirms its actions."""
    row = _row(db, key)
    if not row.main_day:
        raise InvestigationError("not_found", "No such Main chat.")
    thread_id = uuid.uuid5(row.id, "plan:" + proposal_id)
    return full(_row(db, thread_id))


def set_outcome(investigation_id: str | uuid.UUID, proposal_id: str, outcome: ProposalOutcome,
                session: Session | None = None) -> dict:
    """Record what the owner did with one saved card (Confirm or Dismiss). It records a result and changes nothing
    the owner wrote, so it needs no revision and does not bump it: an open window's next save still fits, and keeps
    this outcome (``_kept``)."""
    with _session(session) as db:
        row = _locked_row(db, investigation_id)
        transcript = json.loads(row.transcript_json)
        card = next((p for m in transcript for p in m.get("proposals") or () if p.get("id") == proposal_id), None)
        if card is None:
            raise InvestigationError("not_found", "That card is not saved with this investigation.")
        kept = _kept(outcome.model_dump(exclude_none=True), card.get("outcome"))
        if kept != card.get("outcome"):
            card["outcome"] = kept
            row.transcript_json = json.dumps(transcript)
            row.updated_at = datetime.utcnow()
            db.add(row)
            db.commit()
            db.refresh(row)
        return full(row)


def set_rating(investigation_id: str | uuid.UUID, index: int, rating: str | None, session: Session | None = None) -> dict:
    """Record (or clear, with None) the owner's rating of the saved answer at ``index``. Like ``set_outcome`` it needs
    no revision and does not bump it; the next save from an open window keeps it."""
    with _session(session) as db:
        row = _locked_row(db, investigation_id)
        transcript = json.loads(row.transcript_json)
        if not 0 <= index < len(transcript) or transcript[index]["role"] != "assistant":
            raise InvestigationError("not_found", "That answer is not saved with this investigation.")
        if transcript[index].get("rating") != rating:
            if rating is None:
                transcript[index].pop("rating", None)
            else:
                transcript[index]["rating"] = rating
            row.transcript_json = json.dumps(transcript)
            row.updated_at = datetime.utcnow()
            db.add(row)
            db.commit()
            db.refresh(row)
        return full(row)


def get(investigation_id: str | uuid.UUID, session: Session | None = None) -> dict:
    with _session(session) as db:
        return full(_row(db, investigation_id))


def list_investigations(symbol: str | None = None, source: Source | None = None, limit: int = 20,
                        before: datetime | None = None, search: str | None = None, session: Session | None = None) -> list[dict]:
    """Newest first, summaries only. ``before`` (naive UTC) keeps records created at or before that moment. ``search``
    keeps records whose title, symbol or conclusion holds every word, ignoring case."""
    query = select(CopilotInvestigation)
    for word in (search or "").split():
        pattern = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.where(or_(*(column.ilike(pattern, escape="\\") for column in (
            CopilotInvestigation.title, CopilotInvestigation.symbol, CopilotInvestigation.conclusion))))
    if symbol:
        query = query.where(CopilotInvestigation.symbol == symbol.upper())
    if source:
        query = query.where(CopilotInvestigation.source == source)
    if before is not None:
        query = query.where(CopilotInvestigation.created_at <= before)
    query = query.order_by(CopilotInvestigation.updated_at.desc()).limit(max(1, min(limit, 50)))
    with _session(session) as db:
        return [summary(r) for r in db.exec(query).all()]


def save_research_result(*, title: str, symbol: str | None, findings: Findings | dict,
                         evidence: list[EvidenceRef | dict] = (), transcript: list[SavedMessage | dict] = (),
                         conclusion: str | None = None, evidence_at: str | None = None,
                         session: Session | None = None) -> dict:
    """Save one finished background research job as an open record for the owner to review. ``evidence_at`` is the
    frozen moment of a replay job, so a replay of that moment can see it. Validates everything; raises
    pydantic.ValidationError on bad input."""
    if evidence_at is not None:
        findings = {**(findings.model_dump(exclude_none=True) if isinstance(findings, Findings) else findings),
                    "evidence_at": evidence_at}
    fields = InvestigationFields(title=title, symbol=symbol, conclusion=conclusion, findings=findings,
                                 evidence=list(evidence), transcript=list(transcript))
    return create(fields, source="research_job", session=session)


def save_jo_result(*, investigation_id: uuid.UUID, title: str, symbol: str | None, findings: Findings | dict,
                   transcript: list[SavedMessage | dict], conclusion: str | None = None, also: list = (),
                   session: Session) -> dict:
    """Save one imported Jo research submission as a closed record (source ``jo``), committed together with ``also``
    (its import row and, for a red team, the answered request). Closed, because open records are what the thesis
    watch pings about, the research queue reassesses and the desk lists as the owner's threads; Jo's research is read
    through ``get_saved_research`` and the plan card instead. Raises pydantic.ValidationError on bad input."""
    fields = InvestigationFields(title=title, symbol=symbol, status="closed", conclusion=conclusion, findings=findings,
                                 transcript=list(transcript))
    row = CopilotInvestigation(id=investigation_id, source="jo", title=fields.title, transcript_json="[]", evidence_json="[]")
    _fill(row, fields)
    session.add(row)
    session.add_all(list(also))
    session.commit()
    session.refresh(row)
    return full(row)
