"""Owner-only, explicitly saved comparisons. Never create a plan, fill, order or model turn."""
from fastapi import APIRouter, HTTPException, Response

from app.engine import contract_decisions as tracker
from app.engine import morning_decision

router = APIRouter()


@router.get("/contract-decisions")
def history(response: Response, morning: bool = False):
    if not tracker.allowed():
        raise HTTPException(503, "Tracking requires the live Copilot desk.")
    response.headers["Cache-Control"] = "no-store"
    if morning:
        return morning_decision.view()
    return {"decisions": tracker.history()}


@router.post("/contract-decisions")
def save(decision: tracker.Decision | tracker.Choice | morning_decision.MorningChoice):
    if not tracker.allowed():
        raise HTTPException(503, "Tracking requires the live Copilot desk.")
    try:
        if isinstance(decision, morning_decision.MorningChoice):
            return morning_decision.save(decision)
        record = tracker.choose(decision) if isinstance(decision, tracker.Choice) else tracker.save(decision)
    except tracker.Invalid as exc:
        raise HTTPException(409, str(exc)) from None
    tracker.resume()
    return record
