"""Owner's first morning call. No provider, portfolio, timer or study-ledger access."""
from contextlib import closing
from datetime import date, datetime
import json
from pathlib import Path
import sqlite3
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.engine.contract_decisions import Invalid

BOARD = Path("/var/lib/tj-morning-board")
PATH = Path(__file__).resolve().parents[2] / "data" / "morning_decisions.sqlite3"
ET = ZoneInfo("America/New_York")
Symbol = Annotated[str, Field(pattern=r"^[A-Z]{1,6}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Price = Annotated[float, Field(gt=0, strict=True, allow_inf_nan=False)]


class Board(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: date
    watch: Digest
    published: datetime
    prices: dict[Symbol, list[Price]] = Field(min_length=4, max_length=4)


class MorningChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["morning"]
    day: date
    watch: Digest
    symbol: Symbol | None
    side: Literal["up", "down", "pass"]

    @model_validator(mode="after")
    def check_symbol(self):
        if (self.side == "pass") != (self.symbol is None):
            raise ValueError("Choose one stock and direction or pass on the morning.")
        return self


def now():
    return datetime.now(ET)


def _board(start, stamp):
    try:
        board = Board.model_validate_json((BOARD / f"{stamp.date()}.json").read_bytes())
        if (board.day == stamp.date() and board.published.tzinfo is not None
                and start <= board.published <= stamp
                and board.published < start.replace(minute=3, second=20)
                and all(len(series) == 16 for series in board.prices.values())):
            return board
    except (OSError, ValueError):
        pass
    return None


def _view(db, stamp):
    day = stamp.date()
    start = stamp.replace(hour=10, minute=2, second=10, microsecond=0)
    cutoff = start.replace(minute=4, second=20)
    info = dict(day=day, now=stamp.timestamp(), start=start.timestamp(), cutoff=cutoff.timestamp())
    if db is not None and db.execute("SELECT 1 FROM sqlite_master WHERE name='calls'").fetchone():
        row = db.execute("SELECT watch, symbol, side, saved FROM calls WHERE day=?", (str(day),)).fetchone()
        if row:
            return dict(info, state="locked", watch=row[0], symbol=row[1], side=row[2], saved=row[3])
    try:
        days = json.loads((BOARD / "sessions.json").read_bytes())
        if not isinstance(days, list) or not days:
            raise ValueError
        sessions = sorted(date.fromisoformat(d) for d in days)
    except (ValueError, TypeError, OSError):
        return dict(info, state="offline")
    if day not in sessions:
        return dict(info, state="off", next=next((d for d in sessions if d > day), None))
    if stamp < start:
        return dict(info, state="scheduled")
    board = _board(start, stamp)
    if not board:
        return dict(info, state="collecting" if stamp < start.replace(minute=3, second=25) else "unavailable")
    if stamp >= cutoff:
        return dict(info, state="missed")
    return dict(info, state="open", watch=board.watch, prices=dict(sorted(board.prices.items())))


def view():
    if not PATH.exists():
        return _view(None, now())
    with closing(sqlite3.connect(PATH)) as db:
        return _view(db, now())


def save(choice: MorningChoice):
    with closing(sqlite3.connect(PATH)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS calls(
            day TEXT PRIMARY KEY, watch TEXT NOT NULL, symbol TEXT, side TEXT NOT NULL, saved REAL NOT NULL)""")
        current = _view(db, now())
        if choice.day != current["day"] or choice.watch != current.get("watch"):
            raise Invalid("This board is no longer open.")
        if current["state"] == "locked":
            if (choice.symbol, choice.side) == (current["symbol"], current["side"]):
                return current
            raise Invalid("Today's call is already locked.")
        if current["state"] != "open" or (choice.symbol and choice.symbol not in current["prices"]):
            raise Invalid("Choose from the current board before the deadline.")
        stamp = now()
        if not current["start"] <= stamp.timestamp() < current["cutoff"]:
            raise Invalid("The decision window has closed.")
        db.execute("INSERT INTO calls VALUES(?,?,?,?,?)",
                   (str(choice.day), choice.watch, choice.symbol, choice.side, stamp.timestamp()))
        return _view(db, stamp)
