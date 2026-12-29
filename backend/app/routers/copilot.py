"""Owner-only Copilot Lab (docs/copilot-lab.md): status, open threads, one streamed, read-only conversation turn,
hold-to-talk transcription, shared screenshots, and saved investigations.

Off unless ``COPILOT_ENABLED=true``. Owner-only through the access middleware
(no route is in an assistant grant) and the frontend proxy. Prompts and answers
are never logged; only per-turn metrics are. A conversation is stored only as a
saved investigation the page writes: text transcript and evidence references. A spoken message's audio is deleted
as soon as it is transcribed and never logged. A shared screenshot is kept, processed, for one turn: deleted when
that turn ends, or after 24 hours if it is never sent.
"""
import asyncio
import contextlib
from datetime import UTC, datetime
import json
import logging
import time
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlmodel import Session

from app.ai import copilot, copilot_images, copilot_spend, providers
from app.database import engine, get_session
from app.engine import captures, copilot_quotes, spoken_tickers, transcribe
from app.engine import copilot_investigations as investigations
from app.engine.chart_math import ET

router = APIRouter()

MAX_HISTORY_CHARS = 40_000


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class ChatBody(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=24)
    symbol: str | None = Field(None, pattern=r"^[A-Z][A-Z0-9.\-]{0,9}$")
    model: str | None = Field(None, pattern=r"^[a-z0-9][a-z0-9.\-]{0,60}$")  # one of GET /status's ``models``
    # Screenshots from POST /images, sent with the last message and deleted when the turn ends.
    image_ids: list[str] = Field(default_factory=list, max_length=copilot_images.MAX_PER_TURN)
    backend: Literal["anthropic", "openai"] | None = None  # one of GET /status's ``backends``
    carry_id: str | None = Field(None, pattern=copilot.CARRY_ID)  # the previous turn's ``done`` event: its evidence, kept here
    source: Literal["desk", "charts", "radar", "panel"] | None = None  # where the question was asked; recorded with the turn
    investigation_id: str | None = Field(None, pattern=r"^[0-9a-f-]{36}$")  # the saved conversation, when the page has one
    revisit: bool = False  # the owner can edit the words without dropping the source check


class ProviderChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["openai", "anthropic"]


@router.get("/provider")
def provider_status():
    """Owner settings also serve reviews and workers when the interactive lab is off."""
    try:
        selected = providers.selected()
    except (OSError, ValueError):
        selected = None  # allow recovery by explicitly choosing again
    return {"provider": selected, "configured": {name: providers.configured(name) for name in providers.KEYS}}


@router.put("/provider")
def set_provider(choice: ProviderChoice):
    try:
        providers.save(choice.provider)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    except OSError:
        raise HTTPException(503, "Could not save the AI provider on the private backend.") from None
    return provider_status()


@router.get("/status")
def status():
    cfg = copilot.settings()
    if not cfg.enabled:
        return {"enabled": False, "reason": "Copilot Lab is off. Set COPILOT_ENABLED=true on the private backend to try it."}
    out = cfg.public()
    out["ai_provider"] = provider_status()
    speech = transcribe.status()
    try:
        out["spend_today_usd"] = copilot_spend.spent_today()
    except Exception:  # noqa: BLE001 - the status read must not fail on bookkeeping
        out["spend_today_usd"] = None
    out["monthly_budget_usd"] = copilot_spend.monthly_budget_usd()
    try:
        out["spend_this_month_usd"] = copilot_spend.spent_this_month()
    except Exception:  # noqa: BLE001 - the status read must not fail on bookkeeping
        out["spend_this_month_usd"] = None
    out["capabilities"] = {"copilot_alerts": copilot_alerts_supported(),
                           "transcriber": {"configured": speech.configured, "provider": speech.provider}}
    if cfg.evidence == "replay":
        try:
            out["replay"] = copilot.evidence_for(cfg).describe()
        except copilot.CopilotError as exc:
            out["replay"] = {"error": exc.message}
    return out


def copilot_alerts_supported() -> bool:
    """Whether the level-alert route accepts alerts the owner confirms here (``source_kind="copilot"``). Asked of the
    route's own request model, so the lab's Confirm turns on by itself once that route allows it."""
    from pydantic import ValidationError
    from app.routers.level_alerts import AlertCreate
    try:
        AlertCreate(symbol="SPY", price=1.0, reference=2.0, condition="touches", source_kind="copilot",
                    source_id="00000000-0000-4000-8000-000000000000")  # shaped like the investigation id Confirm sends
    except ValidationError:
        return False
    return True


QUOTE_FRESH_S = 60


@router.get("/quote")
def quote(symbol: str = Query(..., pattern=r"^[A-Z][A-Z0-9.\-]{0,9}$")):
    """A fresh last price for confirming a watch: the side an alert waits on comes from it. ``fresh`` is false when
    the read is older than a minute (a provider outage serving a kept copy) or there is no price."""
    from app.engine.chart_feed import ChartFeedError, chart_feed
    _enabled()
    try:
        rows, fetched_at, issue = chart_feed.quote_rows([symbol])
    except ChartFeedError as exc:
        raise HTTPException(503, str(exc)) from None
    row = next((r for r in rows if r.get("symbol") == symbol), {})
    last = row.get("last")
    age = None if fetched_at is None else max(0.0, time.time() - fetched_at)
    fresh = isinstance(last, (int, float)) and last > 0 and age is not None and age <= QUOTE_FRESH_S and not issue
    return {"symbol": symbol, "last": last, "trade_time": row.get("trade_time"), "fetched_at": fetched_at,
            "age_s": None if age is None else round(age, 1), "issue": issue, "fresh": fresh}


# What the lab's home shows of a position: no account, no plan wording, no entry/mark detail.
THREAD_POSITION_FIELDS = ("symbol", "instrument", "option", "direction", "quantity", "unrealized_pct", "giveback",
                          "peak_gain_pct", "days_to_expiry", "expires_today", "days_held", "held_minutes")


@router.get("/threads")
def threads():
    """The lab's Open threads: the no-symbol owner context pack's positions, open investigations and watches (armed
    level alerts and waiting research jobs). Never memories or habits; the only ids are investigations'. Fixture mode
    serves the simulated pack and replay says it is unavailable, as for a turn. A page read, not a turn, so the pack's
    size cap does not apply (``bounded=False``); its sections keep their row caps."""
    _enabled()
    try:
        pack = copilot.evidence_for(copilot.settings()).owner_context(None, bounded=False)
    except copilot.CopilotError as exc:
        raise HTTPException(503, exc.message) from None

    def section(name: str) -> dict:
        part = pack.get(name)
        if not isinstance(part, dict) or part.get("state") != "ok":
            return {"state": "unavailable"}
        return {"state": "ok", name: part.get(name, [])}

    held, investigations_, watches = section("positions"), section("investigations"), section("watches")
    if held["state"] == "ok":
        held.update(count=pack["positions"].get("count", 0),
                    positions=[{k: row[k] for k in THREAD_POSITION_FIELDS if k in row} for row in held["positions"]])
    if investigations_["state"] == "ok" and investigations_["investigations"]:
        # The last few thesis-watch triggers for each open investigation (docs/copilot-lab.md § Thesis watch).
        try:
            from app.engine import thesis_watch
            with Session(engine) as db:
                recent = thesis_watch.recent_for(db, [r["id"] for r in investigations_["investigations"]])
            for row in investigations_["investigations"]:
                row["watch"] = recent.get(row["id"], [])
        except Exception:  # the triggers are extra; the threads stand
            logging.getLogger(__name__).warning("Open threads: thesis watch triggers unavailable", exc_info=True)
    return {"positions": held, "investigations": investigations_, "watches": watches, "as_of": pack.get("as_of")}


@router.post("/chat")
async def chat(body: ChatBody):
    asked_at = datetime.now(UTC)
    cfg = copilot.settings()
    if not cfg.enabled:
        raise HTTPException(503, "Copilot Lab is off.")
    roles = [m.role for m in body.messages]
    if roles[-1] != "user" or any(r == roles[i - 1] for i, r in enumerate(roles) if i) or roles[0] != "user":
        raise HTTPException(422, "Messages must alternate, starting and ending with the trader.")
    if sum(len(m.content) for m in body.messages) > MAX_HISTORY_CHARS:
        raise HTTPException(413, "This conversation is too long for the lab; start a new one.")
    try:
        cfg = copilot.with_model(copilot.with_backend(cfg, body.backend), body.model)
    except copilot.CopilotError as exc:
        raise HTTPException(422, exc.message)
    if cfg.backend in copilot.BACKENDS:
        exceeded, monthly_spent, monthly_cap = copilot_spend.monthly_status()
        if exceeded:
            copilot_spend.record_refused(kind="ask", source=body.source or "desk", backend=cfg.backend,
                                         code="monthly_budget", symbol=body.symbol, evidence=cfg.evidence, asked_at=asked_at)
            raise HTTPException(429, f"{copilot_spend.monthly_budget_message(monthly_spent, monthly_cap)} "
                                     "Raise AI_MONTHLY_BUDGET_USD to keep going.")
        spent = copilot_spend.spent_today()
        if spent >= cfg.daily_budget_usd:
            copilot_spend.record_refused(kind="ask", source=body.source or "desk", backend=cfg.backend,
                                         code="daily_budget", symbol=body.symbol, evidence=cfg.evidence, asked_at=asked_at)
            raise HTTPException(429, f"Today's API budget (${cfg.daily_budget_usd:.2f}) is spent: ${spent:.2f} so far. "
                                     "Raise COPILOT_DAILY_BUDGET_USD to keep going today.")
    try:
        evidence = copilot.evidence_for(cfg)
        if cfg.followup_model and body.carry_id and len(body.messages) > 1 and not body.revisit:
            # A follow-up whose earlier evidence is still carried runs on the follow-up model unless the owner picked one.
            carry = await asyncio.to_thread(copilot.carried, body.carry_id, getattr(evidence, "label", ""))
            cfg = copilot.as_followup(cfg, body.model, carry)
        adapter = await asyncio.to_thread(copilot.adapter_for, cfg)
    except copilot.CopilotError as exc:
        raise HTTPException(503, exc.message)
    history = [m.model_dump() for m in body.messages]
    try:
        images = [copilot_images.block(copilot_images.load(i)) for i in dict.fromkeys(body.image_ids)]
    except copilot_images.ImageError as exc:
        raise HTTPException(422, str(exc)) from None

    async def events():
        try:
            now = datetime.now(ET)
            turn = copilot_spend.recorded_turn(history, body.symbol, cfg, adapter, evidence, now, kind=None, source=body.source or "desk",
                                               images=images, carry_id=body.carry_id, investigation_id=body.investigation_id,
                                               web=True, asked_at=asked_at, revisit=body.revisit)  # the owner asked: the turn may search the web
            async with contextlib.aclosing(turn) as events_:
                async for event in events_:
                    yield f"event: {event['type']}\ndata: {json.dumps(event, default=str)}\n\n"
        finally:
            for image_id in body.image_ids:
                copilot_images.delete(image_id)
            if hasattr(adapter, "aclose"):
                await adapter.aclose()

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# --------------------------------------------------------------------------- hold-to-talk

@router.post("/transcribe")
async def transcribe_message(audio: UploadFile | None = File(None), audio_ms: int | None = Form(None),
                             text: str | None = Form(None, max_length=4000), session: Session = Depends(get_session)):
    """A spoken message as text for the composer, spoken tickers written as symbols. ``audio`` (a 30-second clip at
    most, as for voice plans) goes through this server's transcriber and is deleted; ``text`` is what the browser's
    own speech recognition heard, when the server has no transcriber, and only has its tickers mapped."""
    _enabled()
    if (audio is None) == (text is None):
        raise HTTPException(422, "Send either a recording or the browser's transcript.")
    traded = spoken_tickers.traded(session)
    known = spoken_tickers.known_symbols(traded)
    provider = "browser"
    if audio is not None:
        speech = transcribe.status()
        if not speech.configured:
            raise HTTPException(503, speech.note.replace(" Recordings are saved and can be played back.", " Type the message instead."))
        data = await audio.read(captures.AUDIO_MAX + 1)
        try:
            kind = captures.sniff_audio(data)
            captures.check_clip_ms(audio_ms)
        except captures.CaptureError as exc:
            raise HTTPException(413 if len(data) > captures.AUDIO_MAX else 422, str(exc)) from None
        try:
            text = await asyncio.to_thread(transcribe.transcribe_bytes, data, captures.AUDIO_TYPES[kind],
                                           spoken_tickers.prompt_for(known, traded))
        except transcribe.TranscriptionError as exc:
            raise HTTPException(502, str(exc)) from None
        provider = speech.provider
    heard = (text or "").strip()
    mapped, tickers = spoken_tickers.map_tickers(heard, known)
    return {"text": mapped, "heard": heard, "tickers": tickers, "provider": provider}


# --------------------------------------------------------------------------- shared screenshots

@router.post("/images", status_code=201)
async def upload_image(image: UploadFile = File(...)):
    """A screenshot for the next turn (8 MB at most; PNG, JPEG or WebP), stored processed: metadata stripped, the longest
    side 1568 px, JPEG. Its id goes in POST /chat's ``image_ids``; it is deleted when that turn ends, or after a day."""
    _enabled()
    data = await image.read(copilot_images.MAX_IN + 1)
    if len(data) > copilot_images.MAX_IN:
        raise HTTPException(413, "The image is larger than 8 MB.")
    try:
        return await asyncio.to_thread(copilot_images.store, data)
    except copilot_images.ImageError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/images/{image_id}")
def get_image(image_id: str):
    """A stored screenshot, for the panel's thumbnail when it arrived from the phone's share sheet."""
    _enabled()
    try:
        return Response(copilot_images.load(image_id), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    except copilot_images.ImageError as exc:
        raise HTTPException(404, str(exc)) from None


# --------------------------------------------------------------------------- saved investigations

class InvestigationUpdate(investigations.InvestigationFields):
    revision: int  # the revision this save was based on


def _enabled():
    if not copilot.settings().enabled:
        raise HTTPException(503, "Copilot Lab is off.")


@router.get("/answer-scorecard")
def answer_scorecard(days: int = Query(7, ge=1, le=90), session: Session = Depends(get_session)):
    """How the copilot's answers went over the last ``days`` (docs/copilot-lab.md § The answer scorecard): Helped / Didn't
    by kind, source, model and tools, pushback and follow-up rates, latency, failures, spend by day and cost per thread.
    Counts only; owner-only, refused while the lab is off."""
    _enabled()
    from app.engine import copilot_scorecard
    return copilot_scorecard.answer_scorecard(session, datetime.utcnow(), days)


@router.get("/brief-scorecard")
def brief_scorecard(days: int = Query(7, ge=1, le=30), session: Session = Depends(get_session)):
    """How many symbols the morning brief named over the last ``days`` and how many moved 3+ points vs SPY by the close
    (docs/copilot-lab.md § The brief scorecard). Stored bars only; counts only; owner-only, refused while the lab is off."""
    _enabled()
    from app.engine import brief_scorecard as scorecard
    return scorecard.brief_scorecard(session, datetime.now(ET), days)


def _http(exc: investigations.InvestigationError) -> HTTPException:
    return HTTPException({"not_found": 404, "stale": 409, "too_long": 413, "invalid": 422}[exc.code], str(exc))


@router.post("/main-chat")
def open_main_chat(session: Session = Depends(get_session)):
    _enabled()
    return investigations.main_chat(session, datetime.now(ET).date())


@router.post("/main-chat/{investigation_id}/exchange")
def append_main_chat(investigation_id: str, body: investigations.InvestigationFields, session: Session = Depends(get_session)):
    _enabled()
    try:
        return investigations.append_main(session, investigation_id, body)
    except investigations.InvestigationError as exc:
        raise _http(exc)


@router.post("/main-chat/{investigation_id}/plans/{proposal_id}")
def open_main_plan(investigation_id: str, proposal_id: str, session: Session = Depends(get_session)):
    _enabled()
    try:
        return investigations.main_plan_thread(session, investigation_id, proposal_id)
    except investigations.InvestigationError as exc:
        raise _http(exc)


@router.get("/main-chat/history")
def main_chat_history(before: datetime | None = None, session: Session = Depends(get_session)):
    _enabled()
    return {"chats": investigations.main_history(session, before.astimezone(UTC).replace(tzinfo=None) if before and before.tzinfo else before)}


@router.get("/investigations")
def list_investigations(limit: int = 20, symbol: str | None = None, q: str | None = None, session: Session = Depends(get_session)):
    _enabled()
    rows = investigations.list_investigations(symbol=symbol, limit=limit, search=q, session=session)
    from app.engine import desk_radar_setups
    radar = desk_radar_setups.thread_ids(session, [r["id"] for r in rows])  # "From Radar" in the desk's thread list
    return {"investigations": [{**r, "origin": "radar" if r["id"] in radar else None} for r in rows]}


@router.post("/investigations", status_code=201)
def create_investigation(body: investigations.InvestigationFields, session: Session = Depends(get_session)):
    """The lab page saves interactive conversations only; research jobs save in-process."""
    _enabled()
    try:
        return copilot_quotes.for_display(session, investigations.create(body, source="copilot", session=session))
    except investigations.InvestigationError as exc:
        raise _http(exc)


@router.get("/investigations/{investigation_id}")
def get_investigation(investigation_id: str, session: Session = Depends(get_session)):
    _enabled()
    try:
        config = copilot.settings()
        return copilot_quotes.for_display(session, investigations.get(investigation_id, session=session),
                                          simulated=config.backend == "fake" and config.evidence == "fixture")
    except investigations.InvestigationError as exc:
        raise _http(exc)


@router.put("/investigations/{investigation_id}/proposals/{proposal_id}/outcome")
def set_proposal_outcome(investigation_id: str, proposal_id: str, body: investigations.ProposalOutcome,
                         session: Session = Depends(get_session)):
    """What the owner did with a saved card, so it comes back as left: the result of a Confirm that already ran on the
    page, or a dismiss. It creates nothing itself."""
    _enabled()
    try:
        saved = investigations.set_outcome(investigation_id, proposal_id, body, session=session)
        return copilot_quotes.for_display(session, saved)
    except investigations.InvestigationError as exc:
        raise _http(exc)


class RatingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rating: Literal["helped", "didnt"] | None = None


@router.put("/investigations/{investigation_id}/messages/{index}/rating")
def set_message_rating(investigation_id: str, index: int, body: RatingBody, session: Session = Depends(get_session)):
    """The owner's Helped / Didn't on one saved answer (null clears it)."""
    _enabled()
    try:
        saved = investigations.set_rating(investigation_id, index, body.rating, session=session)
        return copilot_quotes.for_display(session, saved)
    except investigations.InvestigationError as exc:
        raise _http(exc)


@router.put("/investigations/{investigation_id}")
def update_investigation(investigation_id: str, body: InvestigationUpdate, session: Session = Depends(get_session)):
    _enabled()
    # Preserve omitted vs explicitly cleared evidence fields on older clients.
    fields = investigations.InvestigationFields(**body.model_dump(exclude={"revision"}, exclude_unset=True))
    try:
        saved = investigations.update(investigation_id, fields, body.revision, session=session)
        return copilot_quotes.for_display(session, saved)
    except investigations.InvestigationError as exc:
        raise _http(exc)
