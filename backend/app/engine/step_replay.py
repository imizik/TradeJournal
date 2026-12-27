"""Private, forward-only practice. Separate dates and append-only log from Blind replay."""
from contextlib import closing
from datetime import datetime, timezone
import sqlite3
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.engine import level_replay as replay
from app.engine import level_score

DECK = replay.DATA / "step_replay_v1.json"
PATH = replay.DATA / "step_replay_v1.sqlite3"
DIGEST = "659d7b31aefbe2c566c7d2cf02c395ad853bd7fe814b06b2f8702727d06a843c"
FIRST = level_score.OPENING
LAST = 60


class Decision(replay.Choice):
    minute: int = Field(ge=FIRST, le=LAST)


class Wait(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: int = Field(ge=1, le=100)
    minute: int = Field(ge=FIRST, lt=LAST)
    by: Literal[1, 5]

    @field_validator("by", mode="before")
    @classmethod
    def integer_step(cls, value):
        if type(value) is not int:
            raise ValueError("Step must be an integer.")
        return value


def _read(db):
    """A cursor can advance only via the complete sequence of saved waits and locks."""
    choices, minute = [], FIRST
    if db is None:
        return choices, minute
    entries = db.execute("SELECT seq, kind, payload, stamp FROM actions ORDER BY seq")
    for expected, (seq, kind, payload, stamp) in enumerate(entries, 1):
        model = Wait if kind == "wait" else Decision
        action = model.model_validate_json(payload)
        if seq != expected or kind not in ("wait", "lock") or action.id != len(choices) + 1 or action.minute != minute:
            raise replay.Unavailable("Incomplete replay log.")
        if not isinstance(stamp, str) or datetime.fromisoformat(stamp).utcoffset() != timezone.utc.utcoffset(None):
            raise replay.Unavailable("Invalid replay timestamp.")
        if kind == "wait":
            minute = min(LAST, minute + action.by)
        else:
            choices.append(dict(action.model_dump(), locked=stamp))
            minute = FIRST
    return choices, minute


def _render(scenes, choices, minute):
    rows = []
    for scene, choice in zip(scenes, choices):
        at = choice["minute"]
        locked = dict(scene, minute=at, spy=scene["spy"][:at])
        rows.append(level_score.outcome(locked, choice, minute=at))
    current = None
    if len(rows) < len(scenes):
        s = scenes[len(rows)]
        current = dict(id=s["id"], minute=minute, prior=s["prior"], extended=s["extended"],
                       bars=s["bars"][:minute], spy=s["spy"][:minute])
    return {"current": current, "rows": rows}


def view():
    scenes = replay.load_deck(DECK, DIGEST)
    if not PATH.exists():
        return _render(scenes, [], FIRST)
    with closing(sqlite3.connect(PATH, timeout=10)) as db:
        return _render(scenes, *_read(db))


def save(action: Wait | Decision):
    scenes = replay.load_deck(DECK, DIGEST)
    with closing(sqlite3.connect(PATH, timeout=10)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS actions(
            seq INTEGER PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL, stamp TEXT NOT NULL
        )""")
        db.execute("BEGIN IMMEDIATE")
        choices, minute = _read(db)
        if action.id != len(choices) + 1 or action.minute != minute:
            # An identical retry of a lock can recover a lost response. A stale wait
            # can never advance again. Refresh will show the committed position.
            if isinstance(action, Decision) and action.id <= len(choices):
                old = choices[action.id - 1]
                if all(old[k] == v for k, v in action.model_dump().items()):
                    return _render(scenes, choices, minute)
            raise replay.Conflict("Refresh to load your saved progress.")
        stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        if isinstance(action, Wait):
            kind = "wait"
            minute = min(LAST, minute + action.by)
        else:
            kind = "lock"
            if action.kind == "trade" and level_score.crossing(
                scenes[action.id - 1], action.level, minute=minute
            ) is None:
                raise replay.Conflict("Choose a price above or below the last close.")
            choices.append(dict(action.model_dump(), locked=stamp))
            minute = FIRST
        db.execute("INSERT INTO actions(kind,payload,stamp) VALUES(?,?,?)",
                   (kind, action.model_dump_json(), stamp))
        state = _render(scenes, choices, minute)
    return state


def results():
    """Read only completed decisions, excluding notes, future assignments and candles."""
    rows = []
    for r in view()["rows"]:
        rows.append({"symbol": r["d"]["symbol"], "day": r["d"]["day"],
                     **{k: r["t"][k] for k in ("id", "minute", "kind", "side", "level", "locked")},
                     **{k: r[k] for k in ("a", "b", "delta", "delta6", "parts")}})
    return {"rows": rows}
