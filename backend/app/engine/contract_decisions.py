"""Private, on-demand Contract Lab comparisons. Never a fill, broker order or paper position.

The decision ledger lives beside the proving ground on the single server's persistent
data volume. Each owner save buys one bounded set of timers, no continuous polling.
"""
from __future__ import annotations

from contextlib import closing
from datetime import date
import json
import logging
import math
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.engine import desk_chain

PATH = Path(__file__).resolve().parents[2] / "data" / "contract_decisions.sqlite3"
GRACE = 45
DELAY = 12
LOG = logging.getLogger(__name__)


class Invalid(ValueError):
    pass


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Leg(Input):
    expiry: date
    strike: float = Field(gt=0, lt=100000)
    bid: float = Field(gt=0)
    ask: float = Field(gt=0)
    quoted: int
    key: str = Field(max_length=30)
    iv: float = Field(gt=0, le=6)
    # What the owner saw for one contract. Zero means no positive cent price.
    max_entry_cents: int | None = Field(default=None, strict=True, ge=0, le=1_000_000)


class LensView(Input):
    """What the owner saw, independent of the grading prices."""

    start: int
    base: float = Field(gt=0)
    move: float = Field(ge=0, le=1)
    both: float = Field(ge=0, le=1)
    delayed: bool


class Intent(Input):
    prior_help: bool
    match: Literal["same", "alternative", "none"]


class Choice(Input):
    operation: UUID
    choice: Literal["keep", "switch", "pass", "undecided"]


class Decision(Input):
    operation: UUID
    symbol: str = Field(pattern=r"^[A-Z]{1,6}$")
    side: Literal["call", "put"]
    spot: float = Field(gt=0)
    trade_at: float
    target: float = Field(gt=0)
    wrong: float = Field(gt=0)
    minutes: int = Field(ge=1, le=390)
    fee: float = Field(ge=0, le=20)
    goal: float = Field(ge=.1, le=1000)
    budget: float = Field(ge=1, le=1_000_000)
    loss: float = Field(ge=0, le=100)
    spread: float = Field(ge=1, le=10)
    ivShift: float = Field(ge=-100, le=100)
    lens: LensView | None
    intent: Intent | None = None
    legs: list[Leg] = Field(min_length=1, max_length=3)


def allowed():
    from app.ai import copilot
    cfg = copilot.settings()
    return (cfg.enabled and cfg.evidence == "live" and os.getenv("TJ_SANDBOX") != "true"
            and os.getenv("TJ_DOT_TRIAL_ENABLED") != "true")


def _connect():
    PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(PATH, timeout=4)
    PATH.chmod(0o600)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS decisions (
            id TEXT PRIMARY KEY, saved REAL NOT NULL, request TEXT NOT NULL, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS checks (
            id TEXT NOT NULL, minutes INTEGER NOT NULL, due REAL NOT NULL, result TEXT,
            PRIMARY KEY(id, minutes));
        CREATE INDEX IF NOT EXISTS checks_pending ON checks(due) WHERE result IS NULL;
    """)
    return db


def _fresh(stamp, now, age, due=0):
    return stamp is not None and stamp >= due and -2 <= now - stamp <= age


def _market(symbol, expiries, ttl):
    return {e: desk_chain._live_read(symbol, date.fromisoformat(e), ttl) for e in sorted(expiries)}


def _quote(symbol, side, leg, source, now, due=0):
    chain = source.get("chain")
    if (source.get("simulated") or source.get("issue") or not chain or chain.provider != "tradier"
            or chain.underlying != symbol
            or chain.expiration.isoformat() != leg["expiry"] or not _fresh(source.get("fetched"), now, 45, due)):
        return None
    matches = [c for c in chain.contracts if c.symbol == leg["key"] and c.root == symbol and c.underlying == symbol
               and c.option_type == side and c.strike == leg["strike"] and c.expiration == chain.expiration]
    if len(matches) != 1:
        return None
    c = matches[0]
    bid_at, ask_at = desk_chain._epoch(c.bid_time), desk_chain._epoch(c.ask_time)
    if (c.multiplier != 100 or not c.bid or not c.ask or not 0 < c.bid <= c.ask or not math.isfinite(c.ask)
            or not all(_fresh(t, now, 45 if due else desk_chain.LAB_QUOTE_S, due) for t in (bid_at, ask_at))):
        return None
    return dict(bid=c.bid, ask=c.ask, bid_at=bid_at, ask_at=ask_at, spread=round(c.ask-c.bid, 6),
                bid_size=c.bid_size, ask_size=c.ask_size,
                fetched=source["fetched"], delta=c.delta, gamma=c.gamma, theta=c.theta, vega=c.vega,
                provider_iv=c.iv, greeks_at=c.greeks_updated_at)


def _spot(source, now, due=0):
    if (not source.get("spot_issue") and source.get("spot_type") in {"stock", "etf"}
            and _fresh(source.get("spot_at"), now, 45) and _fresh(source.get("trade_at"), now, 45, due)
            and source.get("spot") and source["spot"] > 0):
        return source["spot"]
    return None


def _freeze(d: Decision):
    req = d.model_dump(mode="json")
    expiries = {x["expiry"] for x in req["legs"]}
    sign = 1 if d.side == "call" else -1
    if d.intent and (d.minutes < 2 or len(d.legs) != (2 if d.intent.match == "alternative" else 1)):
        raise Invalid("Check the original contract, alternative and horizon.")
    if (len(expiries) > 2 or len({x.key for x in d.legs}) != len(d.legs)
            or not 0 < sign*(d.target/d.spot-1) <= .300001 or not 0 < sign*(1-d.wrong/d.spot) <= .300001):
        raise Invalid("Check your levels and selected contracts.")
    for leg in d.legs:
        if leg.max_entry_cents is not None and (
            not d.intent or (leg.max_entry_cents > 0 and leg.max_entry_cents + d.fee > d.budget + 1e-8)
        ):
            raise Invalid("Check the original modeled entry limit.")
        occ = f"{d.symbol}{leg.expiry:%y%m%d}{d.side[0].upper()}{round(leg.strike * 1000):08d}"
        if leg.key != occ:
            raise Invalid("Only standard listed contracts can be tracked.")
    if desk_chain._session(time.time())[0] != "regular":
        raise Invalid("The regular session is closed.")
    sources = _market(d.symbol, expiries, desk_chain.LIVE_TTL)
    now = time.time()
    phase, regular = desk_chain._session(now)
    if phase != "regular" or not regular or now + d.minutes*60 + DELAY >= regular[1]:
        raise Invalid("Choose a horizon ending before today's close.")
    if not _fresh(d.trade_at, now, 45) or not any(
        _spot(s, now) == d.spot and s.get("trade_at") == d.trade_at for s in sources.values()
    ):
        raise Invalid("Stock price refreshed. Review the latest prices and save again.")
    if d.lens and not d.lens.start <= now < d.lens.start+3600:
        raise Invalid("Lens checkpoint expired. Refresh before saving.")
    for leg in req["legs"]:
        q = _quote(d.symbol, d.side, leg, sources[leg["expiry"]], now)
        if (not q or q["bid"] != leg["bid"] or q["ask"] != leg["ask"]
                or int(min(q["bid_at"], q["ask_at"])) != leg["quoted"] or q["ask"]*100+d.fee > d.budget+1e-8):
            raise Invalid("Option quotes changed or expired. Review the latest comparison and save again.")
        leg.update(q)
    return dict(**req, saved=now, close=regular[1])


def _one(db, row, now):
    record = json.loads(row[0])
    marks = {}
    for m, due, value in db.execute("SELECT minutes,due,result FROM checks WHERE id=?", (record["operation"],)):
        if m == 0:
            if value:
                record.update(json.loads(value))
            continue
        marks[m] = json.loads(value) if value else {"state": "missed" if now > due+GRACE else "pending"}
    minutes = {5, 15, 30, 60, record["minutes"]}
    if record.get("intent"):
        minutes.add(1)
    record["marks"] = {m: marks.get(m, {"state": "closed"}) for m in sorted(minutes)}
    return record


def history():
    if not PATH.exists():
        return []
    with closing(_connect()) as db:
        return [_one(db, row, time.time()) for row in db.execute("SELECT body FROM decisions ORDER BY saved DESC LIMIT 50")]


def save(d: Decision):
    # Preserve the exact request bytes for retries of older saves (including lens=null).
    exclude = {"legs": {i: {"max_entry_cents"} for i, leg in enumerate(d.legs) if leg.max_entry_cents is None}}
    if d.intent is None:
        exclude["intent"] = True
    key, text = str(d.operation), d.model_dump_json(exclude=exclude)
    with closing(_connect()) as db:
        def existing():
            row = db.execute("SELECT body,request FROM decisions WHERE id=?", (key,)).fetchone()
            if row and row[1] != text:
                raise Invalid("This save already has different inputs.")
            return _one(db, row, time.time()) if row else None

        found = existing()
        if found:
            return found
        record = _freeze(d)
        with db:
            db.execute("BEGIN IMMEDIATE")
            found = existing()
            if found:
                return found
            if db.execute("SELECT COUNT(*) FROM decisions WHERE saved>?", (record["saved"]-3600,)).fetchone()[0] >= 12:
                raise Invalid("Tracking limit reached (12 decisions per hour).")
            db.execute("INSERT INTO decisions VALUES (?,?,?,?)",
                       (key, record["saved"], text, json.dumps(record, allow_nan=False)))
            minutes = {5, 15, 30, 60, d.minutes}
            if d.intent:
                minutes.add(1)
            for m in sorted(minutes):
                due = record["saved"] + m*60
                if due + DELAY < record["close"]:
                    db.execute("INSERT INTO checks VALUES (?,?,?,NULL)", (key, m, due))
        return existing()


def choose(d: Choice):
    """Minute zero is a non-timer receipt for the owner's final choice."""
    key = str(d.operation)
    with closing(_connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT body FROM decisions WHERE id=?", (key,)).fetchone()
        if not row:
            raise Invalid("Decision not found.")
        record = json.loads(row[0])
        if not record.get("intent"):
            raise Invalid("This decision has no recorded intent.")
        prior = db.execute("SELECT result FROM checks WHERE id=? AND minutes=0", (key,)).fetchone()
        if prior:
            if json.loads(prior[0])["choice"] != d.choice:
                raise Invalid("The final choice was already recorded.")
            return _one(db, row, time.time())
        now = time.time()
        if not record["saved"] <= now < record["saved"]+60:
            raise Invalid("The choice window has closed.")
        if d.choice == "switch" and record["intent"]["match"] != "alternative":
            raise Invalid("No alternative was recorded.")
        db.execute("INSERT INTO checks VALUES (?,?,?,?)",
                   (key, 0, now, json.dumps({"choice": d.choice, "chosen_at": now})))
        return _one(db, row, now)


def observe(record, due):
    now = time.time()
    if now < due or now > due + GRACE or now >= record["close"]:
        return {"state": "missed"}
    if not allowed() or desk_chain._session(now)[0] != "regular":
        return {"state": "unavailable"}
    symbol, legs = record["symbol"], record["legs"]
    data = _market(symbol, {x["expiry"] for x in legs}, 0)
    now = time.time()
    if now > due + GRACE or now >= record["close"]:
        return {"state": "missed"}
    quotes = [_quote(symbol, record["side"], x, data[x["expiry"]], now, due) for x in legs]
    source = next((s for s in data.values() if _spot(s, now, due) is not None), {})
    for q, leg in zip(quotes, legs, strict=True):
        if q:
            fee = record["fee"]
            q["net"] = 100*(max(0, q["bid"]*100-fee)/(leg["ask"]*100+fee)-1)
    return dict(state="observed" if all(quotes) else "partial" if any(quotes) else "unavailable",
                observed=now, spot=_spot(source, now, due), quotes=quotes)


def _run(key, minutes, due):
    with closing(_connect()) as db:
        with db:
            # Claim once before reading. An interrupted read stays unavailable.
            claim = db.execute("UPDATE checks SET result=? WHERE id=? AND minutes=? AND result IS NULL",
                               (json.dumps({"state": "unavailable"}), key, minutes))
            if not claim.rowcount:
                return
        record = json.loads(db.execute("SELECT body FROM decisions WHERE id=?", (key,)).fetchone()[0])
        try:
            result = json.dumps(observe(record, due), allow_nan=False)
        except Exception:
            LOG.warning("Contract decision quote unavailable")
            return
        with db:
            db.execute("UPDATE checks SET result=? WHERE id=? AND minutes=?", (result, key, minutes))


_lock = threading.Lock()
_timers: dict[tuple[str, int], threading.Timer] = {}


def resume():
    """Only run owner-requested observations. Restore pending timers on API restart."""
    if not PATH.exists() or not allowed():
        return
    with _lock, closing(_connect()) as db:
        for k, m, due in db.execute("SELECT id,minutes,due FROM checks WHERE result IS NULL AND due>=?",
                                    (time.time()-GRACE,)):
            if (k, m) in _timers:
                continue

            def fire(key=k, minute=m, at=due):
                try:
                    _run(key, minute, at)
                finally:
                    with _lock:
                        _timers.pop((key, minute), None)

            timer = threading.Timer(max(0, due+DELAY-time.time()), fire)
            timer.daemon = True
            _timers[k, m] = timer
            timer.start()
