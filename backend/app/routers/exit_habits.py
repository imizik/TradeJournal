"""Exit habits: what happened after each phone alert, and the audit's four exit habits vs. baseline; see app/engine/exit_habits.py.
Plan proof: planned against unplanned trades since the plan card went live; see app/engine/plan_proof.py.
Outcomes: what followed each ping, plan, Radar event, Jo research record and Shadow decision; see app/engine/outcomes.py.
Leak bill: one week's Sunday leak bill broken down, the Sunday ping's tap destination; see app/engine/leak_bill.py.
Expressions: the expression recorder's paired scorecard (his contract against a spread and the other alternatives); see
app/engine/expression_recorder.py.
Paper ticket: the trades made through the paper order ticket's rules; see app/engine/paper_ticket_score.py."""

import time
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlmodel import Session

from app.database import get_session
from app.engine import exit_habits, expression_recorder, outcomes, paper_ticket_score, plan_proof

router = APIRouter()


@router.get("/exit-habits")
def get_exit_habits(db: Session = Depends(get_session)):
    return exit_habits.build(db)


@router.get("/leak-bill")
def get_leak_bill(week: date, db: Session = Depends(get_session)):
    """The week (Monday to Sunday) holding ``week``, as the Sunday leak bill reads it. Minute bars as the day report
    reads them (``day_card.fast_bars``: held ten minutes, one try each, a five-second budget); the Sunday run's own
    reads are cached, so a sent week normally prices the same."""
    from app.engine import day_card, leak_bill
    return leak_bill.breakdown(db, week, day_card.fast_bars())


@router.get("/plan-proof")
def get_plan_proof(db: Session = Depends(get_session)):
    return plan_proof.build(db)


@router.get("/outcomes")
def get_outcomes(kind: Literal["ping", "plan", "radar_event", "research", "shadow_decision", "companion_update"] | None = None,
                 since: date | None = None, symbol: str | None = Query(default=None, max_length=15),
                 db: Session = Depends(get_session)):
    return outcomes.build(db, kind, since, symbol)


@router.get("/expressions")
def get_expressions():
    return expression_recorder.report()


@router.get("/paper-ticket")
def get_paper_ticket(db: Session = Depends(get_session)):
    return paper_ticket_score.summary(db, time.time())
