"""Private Market Lens stock selections. No assistant grant, broker action or scheduled worker."""
import sqlite3
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response

from app.engine import contract_decisions, stock_choices

router = APIRouter()


def _run(response, fn, *args):
    response.headers["Cache-Control"] = "no-store"
    if not contract_decisions.allowed():
        raise HTTPException(503, "Stock choices require the live Copilot desk.")
    try:
        return fn(*args)
    except stock_choices.Unavailable as exc:
        raise HTTPException(409, str(exc)) from None
    except (OSError, sqlite3.Error):
        raise HTTPException(503, "Stock choice records are unavailable. Refresh before trying again.") from None


@router.get("/stock-choices")
def history(response: Response):
    return _run(response, stock_choices.history)


@router.post("/stock-choices")
def lock(pick: stock_choices.Pick, response: Response):
    return _run(response, stock_choices.lock, pick)


@router.post("/stock-choices/{operation}/review")
def review(operation: UUID, response: Response):
    return _run(response, stock_choices.review, operation)
