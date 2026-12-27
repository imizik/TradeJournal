"""Owner's two live stock ideas. Separate immutable receipts and delayed bar comparisons, never orders."""
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
import sqlite3
import time
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.engine import alpaca, desk_sparks, tradier

PATH = Path(__file__).resolve().parents[2] / "data" / "stock_choices.sqlite3"
READY_AFTER = 17 * 60  # completed exit minute plus 16 minutes for delayed SIP
COST = Decimal("0.03")  # hypothetical adverse move per share per side


class Unavailable(ValueError):
    pass


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class Idea(Input):
    symbol: str = Field(pattern=r"^[A-Z]{1,5}(\.[A-Z])?$")
    side: Literal["long", "short"]
    distance: Decimal = Field(gt=0, le=30, decimal_places=2, max_digits=4)


class Pick(Input):
    operation: UUID
    a: Idea
    b: Idea
    choice: Literal["a", "b", "pass"]
    assisted: bool = Field(strict=True)
    minutes: Literal[15, 30, 60]
    budget: int = Field(strict=True, ge=1, le=1_000_000)
    risk: int = Field(strict=True, ge=1, le=1_000_000)
    reason: str = Field(max_length=180, default="")

    @model_validator(mode="after")
    def check(self):
        if self.a.symbol == self.b.symbol or self.risk > self.budget:
            raise ValueError("Choose different stocks and a risk amount within budget.")
        return self


def _connect():
    PATH.parent.mkdir(exist_ok=True, parents=True)
    db = sqlite3.connect(PATH, timeout=4)
    db.row_factory = sqlite3.Row
    PATH.chmod(0o600)
    db.execute("""CREATE TABLE IF NOT EXISTS picks(
        id TEXT PRIMARY KEY, pair TEXT NOT NULL, request TEXT NOT NULL, saved REAL NOT NULL,
        entry INTEGER NOT NULL, finish INTEGER NOT NULL, quotes TEXT NOT NULL, result TEXT)""")
    return db


def _view(row, now):
    result = json.loads(row["result"]) if row["result"] else None
    ready = row["finish"] + READY_AFTER
    return {**json.loads(row["request"]), "saved": row["saved"], "entry": row["entry"],
            "finish": row["finish"], "ready": ready, "quotes": json.loads(row["quotes"]),
            "state": result["state"] if result else "due" if now >= ready else "waiting",
            "result": result}


def history():
    if not PATH.exists():
        return []
    with closing(_connect()) as db:
        now = time.time()
        return [_view(r, now) for r in db.execute("SELECT * FROM picks ORDER BY saved DESC")]


def _session(now):
    _, phase, hours, regular = desk_sparks._session(now)
    if (not regular or phase != "regular" or not hours or hours.get("status") != "open"
            or hours.get("open") != 570 or hours.get("close") not in (780, 960)
            or not regular[0] <= now < regular[1]):
        raise Unavailable("Lock during a confirmed regular US session.")
    return regular


def lock(pick: Pick):
    key = str(pick.operation)
    request = pick.model_dump_json()
    names = [pick.a.symbol, pick.b.symbol]
    pair = "/".join(sorted(names))
    with closing(_connect()) as db, db:
        def existing():
            row = db.execute("SELECT * FROM picks WHERE id=?", (key,)).fetchone()
            if row and row["request"] != request:
                raise Unavailable("That choice is already locked. Refresh your records.")
            return row

        row = existing()
        if row:
            return _view(row, time.time())
        start, end = _session(time.time())
        try:
            raw = tradier.get_quotes_once(names)
        except tradier.TradierError:
            raise Unavailable("Live prices unavailable. Neither idea was saved.") from None
        db.execute("BEGIN IMMEDIATE")
        row = existing()
        saved = time.time()
        if row:
            return _view(row, saved)
        entry = math.ceil(saved / 60) * 60 + 60
        finish = entry + pick.minutes * 60
        if not start <= saved < end or finish >= end:
            raise Unavailable("Choose a shorter hold that ends before the close.")
        quotes = {}
        for s in names:
            q = raw.get(s)
            if (not q or q.symbol != s or not q.last or not math.isfinite(q.last) or q.last <= 0
                    or not q.trade_date or not max(start, saved - 60) <= q.trade_date / 1000 <= saved + 2):
                raise Unavailable(f"No fresh regular-session price for {s}. Neither idea was saved.")
            quotes[s] = {"last": q.last, "at": q.trade_date / 1000}
        if db.execute("SELECT 1 FROM picks WHERE pair=? AND finish>=?", (pair, saved)).fetchone():
            raise Unavailable("This pair is already locked through its exit minute.")
        db.execute("INSERT INTO picks VALUES(?,?,?,?,?,?,?,NULL)",
                   (key, pair, request, saved, entry, finish, json.dumps(quotes)))
        return _view(existing(), saved)


def _iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def _opens(names, entry, finish):
    """One bounded read. Never choose a nearby price or mix feeds."""
    try:
        page = alpaca._alpaca_get_fast("/v2/stocks/bars", dict(
            symbols=",".join(names), timeframe="1Min", feed="sip", adjustment="raw",
            start=_iso(entry), end=_iso(finish + 59), limit=1000))
        bars = page["bars"]
        if page.get("next_page_token") or not isinstance(bars, dict) or set(bars) - set(names):
            raise ValueError
        opens = {}
        for symbol, rows in bars.items():
            for r in rows:
                dt = datetime.fromisoformat(r["t"].replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    raise ValueError
                stamp = dt.timestamp()
                if stamp not in (entry, finish):
                    continue
                k = (symbol, stamp)
                if k in opens or type(r["o"]) not in (int, float) or not math.isfinite(r["o"]) or r["o"] <= 0:
                    raise ValueError
                opens[k] = Decimal(str(r["o"]))
        return opens
    except (alpaca.AlpacaFastFailure, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        raise Unavailable("Consolidated bars unavailable. Your lock is safe. Try checking again later.") from None


def _score(row):
    p = Pick.model_validate_json(row["request"])
    entry, finish = row["entry"], row["finish"]
    data = _opens([p.a.symbol, p.b.symbol], entry, finish)
    legs = {}
    problems = []
    for label, idea in (("a", p.a), ("b", p.b)):
        s = idea.symbol
        price, end = (data.get((s, t)) for t in (entry, finish))
        if price is None or end is None:
            problems.append(f"{s} missing " + ("entry and exit" if not price and not end else "entry" if not price else "exit"))
            continue
        move = (end - price) * (1 if idea.side == "long" else -1) - 2 * COST
        count = int(min(p.budget // (price + COST), p.risk // (price * idea.distance / 100 + 2 * COST)))
        if not count:
            problems.append(f"{s} cannot fit one share")
            continue
        legs[label] = dict(entry=float(price), exit=float(end), shares=count, dollars=float(move * count),
                           pct=float(move / price * 100))
    if problems:
        return {"state": "incomplete", "reason": " · ".join(problems)}
    return {"state": "scored", **legs}


def review(key: UUID):
    with closing(_connect()) as db, db:
        def read():
            return db.execute("SELECT * FROM picks WHERE id=?", (str(key),)).fetchone()
        row = read()
        if not row or time.time() < row["finish"] + READY_AFTER:
            raise Unavailable("This comparison is not due yet.")
        if not row["result"]:
            result = _score(row)
            result["checked"] = time.time()
            db.execute("UPDATE picks SET result=? WHERE id=? AND result IS NULL", (json.dumps(result), str(key)))
        return _view(read(), time.time())
