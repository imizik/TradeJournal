"""Private, sequential blind replay. The deck is never returned in full."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.engine import level_score

DATA = Path(__file__).resolve().parents[2] / "data"
DECK = DATA / "level_replay_v1.json"
PATH = DATA / "level_replay.sqlite3"
DIGEST = "96c729156d9f78a2eed864ee499b7509fbfc7b2c1efd346cb85b1fdc8394f833"


class Unavailable(Exception):
    pass


class Conflict(Exception):
    pass


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    id: int = Field(ge=1, le=100)
    kind: Literal["trade", "known", "pass"]
    side: Literal[1, -1] | None
    level: float | None = Field(default=None, gt=0, le=10000000)
    note: str = Field(default="", max_length=200)

    @field_validator("side", mode="before")
    @classmethod
    def integer_side(cls, value):
        if value is not None and type(value) is not int:
            raise ValueError("Side must be an integer.")
        return value

    @model_validator(mode="after")
    def consistent(self):
        if self.kind == "trade":
            if self.side is None or self.level is None:
                raise ValueError("A trade requires a level and side.")
        elif self.side is not None or self.level is not None:
            raise ValueError("Passes and recognized charts cannot have a level or side.")
        return self


def deck():
    return load_deck(DECK, DIGEST)


def load_deck(path, digest):
    try:
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError("digest")
        result = json.loads(raw)
        if len(result) != 100 or any(r["id"] != i for i, r in enumerate(result, 1)):
            raise ValueError("sequence")
        return result
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Unavailable("Replay deck is unavailable.") from exc


def records(db):
    if not db or not db.execute("SELECT 1 FROM sqlite_master WHERE name='choices'").fetchone():
        return []
    rows = db.execute("SELECT id, payload FROM choices ORDER BY id").fetchall()
    out = []
    for expected, (i, payload) in enumerate(rows, 1):
        if i != expected:
            raise Unavailable("Replay records are incomplete.")
        try:
            value = json.loads(payload)
            locked = value.pop("locked")
            stamp = datetime.fromisoformat(locked.replace("Z", "+00:00"))
            if stamp.utcoffset() != timezone.utc.utcoffset(stamp):
                raise ValueError("timestamp")
            choice = Choice.model_validate(value)
            if choice.id != i:
                raise ValueError("id")
            out.append(dict(choice.model_dump(), locked=locked))
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise Unavailable("Replay records are invalid.") from exc
    if len(out) > 100:
        raise Unavailable("Invalid replay records.")
    return out


def render(scenes, choices):
    rows = [level_score.outcome(scenes[i], c) for i, c in enumerate(choices)]
    n = len(choices)
    current = None
    if n < len(scenes):
        s = scenes[n]
        current = {"id": s["id"], "prior": s["prior"], "spy": s["spy"], "bars": s["bars"][:15]}
    return {"current": current, "rows": rows, "summary": level_score.summary(rows)}


def view():
    scenes = deck()
    if PATH.exists():
        with closing(sqlite3.connect(PATH, timeout=10)) as db:
            choices = records(db)
    else:
        choices = []
    return render(scenes, choices)


def save(choice: Choice):
    scenes = deck()
    with closing(sqlite3.connect(PATH, timeout=10)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS choices(id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
        choices = records(db)
        payload = choice.model_dump()
        if choice.id <= len(choices):
            old = choices[choice.id - 1]
            if any(old.get(k) != v for k, v in payload.items()):
                raise Conflict("This decision is already locked.")
        else:
            if choice.id != len(choices) + 1:
                raise Conflict("Complete the current morning first.")
            if choice.kind == "trade" and level_score.crossing(scenes[choice.id - 1], choice.level) is None:
                raise Conflict("Choose a price above or below the last close.")
            payload["locked"] = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            db.execute("INSERT INTO choices VALUES (?, ?)", (choice.id, json.dumps(payload, allow_nan=False)))
            choices.append(payload)
        result = render(scenes, choices)
    return result


def results():
    state = view()
    cleaned = []
    for r in state["rows"]:
        d, t = r["d"], r["t"]
        cleaned.append({"id": t["id"], "day": d["day"], "symbol": d["symbol"],
                        **{k: t[k] for k in ("kind", "side", "level", "locked")},
                        **{k: r[k] for k in ("a", "b", "delta", "delta6", "parts")}})
    return {"rows": cleaned, "summary": state["summary"]}
