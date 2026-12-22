"""Owner-only blind replay endpoints."""
import sqlite3
from fastapi import APIRouter, HTTPException, Response
from app.engine import level_replay as replay
from app.engine import step_replay as step

router = APIRouter()


def respond(response: Response, fn, *args):
    response.headers["Cache-Control"] = "no-store"
    try:
        return fn(*args)
    except replay.Conflict as exc:
        raise HTTPException(409, str(exc), headers={"Cache-Control": "no-store"}) from exc
    except (replay.Unavailable, sqlite3.Error, ValueError) as exc:
        raise HTTPException(503, "Replay storage is unavailable.", headers={"Cache-Control": "no-store"}) from exc


@router.get("/level-replay")
def view(response: Response):
    return respond(response, replay.view)


@router.post("/level-replay")
def save(body: replay.Choice, response: Response):
    return respond(response, replay.save, body)


@router.get("/level-replay/results")
def results(response: Response):
    return respond(response, replay.results)


@router.get("/level-replay/step")
def step_view(response: Response):
    return respond(response, step.view)


@router.post("/level-replay/step/wait")
def step_wait(body: step.Wait, response: Response):
    return respond(response, step.save, body)


@router.post("/level-replay/step")
def step_lock(body: step.Decision, response: Response):
    return respond(response, step.save, body)


@router.get("/level-replay/step/results")
def step_results(response: Response):
    return respond(response, step.results)
