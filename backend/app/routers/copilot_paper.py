"""The owner's own paper book on the desk (``engine/paper_book.py``, docs/copilot-lab.md § Paper).

``GET /copilot/paper``: the paper account, its open positions at the desk's newest prices, closed trades and the
scorecard beside his real closed trades over the same dates, and ``review``: the newest Friday paper review
(``engine/paper_review.py``), shown until the next one. One of the desk's minute reads; it settles an expired option at
its close and otherwise only reads.
``GET /copilot/paper/equity?range=1D|1W|1M|ALL``: the paper account's value over time for the Paper home's graph
(``engine/paper_equity.py``): one point a minute in the regular session, a missing price as null and an old one as
``stale``, never a zero; reads ``paper_equity`` rows only.
``POST /copilot/paper/runs``: start the paper account (``starting_cash``, default $10,000), or with ``reset`` a new run;
every older run keeps its history. ``challenge`` starts the paper challenge (``engine/paper_challenge.py``): $10,000, a
+10% target, a daily loss limit that locks paper opens, and a max drawdown that fails the run (no new run for 7 days).
``POST /copilot/paper/orders``: open (``action: open``) or close/trim (``action: close``) a paper position at the live
quote (an opening order names whose idea it was: ``source`` mine, copilot, radar or scanner, and ``idea_id``), or with ``order_type: limit`` and ``limit_price`` place a day limit order that works until a fresh quote crosses
it, the close or a cancel; ``preview`` answers what it would fill at (or hold) and stores nothing. A market order is
refused outside the regular session, on a stale quote, or without the buying power. Buying a call or put is also refused
over his size cap and without an exit (``exit_price`` or ``stop``; ``PAPER_TICKET_RULES``), which works from the fill.
``POST /copilot/paper/orders/cancel``: cancel a working paper limit order.
``POST /copilot/paper/auto``: turn a position's "Close automatically at stop/target" switch on or off.
``PATCH /copilot/paper/positions/{position_id}``: change an open position's stop, target or note after entry (the desk's
Position panel); never a fill or a close by itself.

His own trading rules (``engine/trading_rules.py``): ``GET /copilot/rules`` his list and the automatic checks it may use;
``PUT /copilot/rules`` saves the list (up to 8). ``POST /copilot/rules/check``: the checklist for an entry he is about
to make (``side`` paper or real), before he answers its tick-boxes; database reads and the market calendar only, no quote. ``POST /copilot/rules/ticket``:
keeps a real order's checklist when he copies it from the Ticket, keyed to its saved plan. An opening paper order
carries his tick-box answers (``rule_answers``) and is checked at its fill. A broken rule never refuses an order.

His weekly goals (``engine/weekly_goals.py``): ``PUT /copilot/goals`` saves one or two (an empty list clears them);
``GET /copilot/paper`` carries ``goals`` (his goals and this week's progress, computed from his trades and the paper
book) and the review's ``goals`` row (the goals in force that week, measured over it). No ping, no quote.

Paper only: nothing here places an order anywhere, calls Robinhood, or writes fills, trades or accounts. Owner-only like
every ``/copilot`` route; refuses while the lab is off, and fills only on live evidence.
"""
import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlmodel import Session

from app.ai import copilot
from app.database import get_session
from app.engine import paper_book, paper_equity, paper_replay, paper_review, replay_redo, trading_rules, weekly_goals

router = APIRouter()


def _settings():
    found = copilot.settings()
    if not found.enabled:
        raise HTTPException(503, "Copilot Lab is off.")
    return found


class RunAsk(BaseModel):
    starting_cash: float | None = None
    reset: bool = False
    challenge: bool = False  # the paper challenge: $10,000, +10% target, 3% daily lock, 8% max drawdown


class OrderAsk(BaseModel):
    action: Literal["open", "close"]
    order_type: Literal["market", "limit"] = "market"
    limit_price: float | None = None
    preview: bool = False
    order_key: str | None = Field(None, max_length=64)
    # open
    symbol: str | None = Field(None, max_length=12)
    instrument: Literal["stock", "option", "spread"] | None = None
    option_type: Literal["call", "put"] | None = None
    expiry: str | None = Field(None, max_length=10)
    strike: float | None = None
    long_strike: float | None = None
    short_strike: float | None = None
    note: str | None = Field(None, max_length=2000)
    stop: float | None = None
    target: float | None = None
    # an option's own exit price: sell all once it trades there; ``exit_after_hour``: not in the first hour held
    exit_price: float | None = None
    exit_after_hour: bool = False
    # whose idea: his own ticket (default), or Paper it on a copilot, Radar or scanner idea, with that idea's id
    source: Literal["mine", "copilot", "radar", "scanner"] | None = None
    idea_id: str | None = Field(None, max_length=64)
    rule_answers: dict[str, bool] | None = None  # his tick-box rules: id to ticked
    # both
    quantity: int | None = None
    # close
    position_id: str | None = Field(None, max_length=40)


@router.get("/paper")
def paper(db: Session = Depends(get_session)):
    _settings()
    now = time.time()
    review = paper_review.latest()
    if review is not None:
        review = {**review, "goals": weekly_goals.for_review(db, review["monday"], now)}
    return {**paper_book.view(db, now), "review": review, "goals": weekly_goals.desk(db, now)}


@router.get("/paper/equity")
def paper_equity_series(span: Literal["1D", "1W", "1M", "ALL"] = Query("1D", alias="range"), db: Session = Depends(get_session)):
    _settings()
    return paper_equity.series(db, span, time.time())


@router.post("/paper/runs")
def start(body: RunAsk, db: Session = Depends(get_session)):
    _settings()
    try:
        paper_book.start_run(db, body.starting_cash, body.reset, time.time(), challenge=body.challenge)
    except paper_book.PaperError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    return paper_book.view(db, time.time())


@router.post("/paper/orders")
def order(body: OrderAsk, db: Session = Depends(get_session)):
    found = _settings()
    if getattr(found, "evidence", "live") != "live":
        raise HTTPException(409, "Paper fills need live quotes, and the desk is on simulated evidence.")
    ask = body.model_dump()
    try:
        if body.order_type == "limit":
            return paper_book.place_limit(db, ask, time.time(), preview=body.preview)
        if body.action == "open":
            return paper_book.open_order(db, ask, time.time(), preview=body.preview)
        return paper_book.close_order(db, ask, time.time(), preview=body.preview)
    except paper_book.PaperError as exc:
        raise HTTPException(exc.status, str(exc)) from None


class CancelAsk(BaseModel):
    order_id: str = Field(..., max_length=40)


@router.post("/paper/orders/cancel")
def cancel(body: CancelAsk, db: Session = Depends(get_session)):
    _settings()
    try:
        return paper_book.cancel_order(db, body.model_dump(), time.time())
    except paper_book.PaperError as exc:
        raise HTTPException(exc.status, str(exc)) from None


class AutoAsk(BaseModel):
    position_id: str = Field(..., max_length=40)
    on: bool
    order_key: str | None = Field(None, max_length=64)


@router.post("/paper/auto")
def auto(body: AutoAsk, db: Session = Depends(get_session)):
    _settings()
    try:
        return paper_book.set_auto(db, body.model_dump(), time.time())
    except paper_book.PaperError as exc:
        raise HTTPException(exc.status, str(exc)) from None


class LevelsAsk(BaseModel):
    stop: float | None = None
    target: float | None = None
    note: str | None = Field(None, max_length=2000)
    order_key: str | None = Field(None, max_length=64)


@router.patch("/paper/positions/{position_id}")
def levels(position_id: str, body: LevelsAsk, db: Session = Depends(get_session)):
    """Change an open paper position's stop, target or note after entry: only the fields sent change (null clears one).
    Never fills or closes anything; the position's close-automatically switch still decides what a touch does."""
    _settings()
    ask = {k: v for k, v in body.model_dump().items() if k in body.model_fields_set or k == "order_key"}
    try:
        return paper_book.set_levels(db, {**ask, "position_id": position_id[:40]}, time.time())
    except paper_book.PaperError as exc:
        raise HTTPException(exc.status, str(exc)) from None


# --- paper replay: practice on a past day (``engine/paper_replay.py``) -------------------------------------------------
class RuleCheck(BaseModel):
    kind: str = Field(..., max_length=20)
    n: float | None = None


class RuleAsk(BaseModel):
    id: str | None = Field(None, max_length=20)
    text: str = Field("", max_length=400)
    check: RuleCheck | None = None


class RulesAsk(BaseModel):
    rules: list[RuleAsk] = Field(..., max_length=20)


class EntryAsk(BaseModel):
    side: Literal["paper", "real"] = "paper"
    instrument: Literal["stock", "option", "spread"]
    expiry: str | None = Field(None, max_length=10)
    size: float | None = Field(None, ge=0, lt=1e9)  # the most it can lose at entry, dollars
    stop: float | None = Field(None, ge=0, lt=1e6)
    last4: str | None = Field(None, max_length=4)  # real: the Ticket's account, to find its value on the account line


class TicketRulesAsk(EntryAsk):
    side: Literal["real"] = "real"
    investigation_id: str = Field(..., max_length=80)
    order_key: str = Field(..., max_length=64)
    symbol: str | None = Field(None, max_length=12)
    answers: dict[str, bool] | None = None


@router.get("/rules")
def rules(db: Session = Depends(get_session)):
    _settings()
    return {"rules": trading_rules.current(db), "max": trading_rules.MAX_RULES,
            "checks": [{"kind": k, "words": v["words"], "n": "min" in v} for k, v in trading_rules.CHECKS.items()]}


@router.put("/rules")
def save_rules(body: RulesAsk, db: Session = Depends(get_session)):
    _settings()
    try:
        return {"rules": trading_rules.save(db, [r.model_dump() for r in body.rules], time.time())}
    except trading_rules.RulesError as exc:
        raise HTTPException(exc.status, str(exc)) from None


class GoalAsk(BaseModel):
    kind: str = Field(..., max_length=20)
    n: float
    book: Literal["real", "paper"] = "real"


class GoalsAsk(BaseModel):
    goals: list[GoalAsk] = Field(..., max_length=5)


@router.put("/goals")
def save_goals(body: GoalsAsk, db: Session = Depends(get_session)):
    _settings()
    try:
        weekly_goals.save(db, [g.model_dump() for g in body.goals], time.time())
    except weekly_goals.GoalsError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    return weekly_goals.desk(db, time.time())


@router.post("/rules/check")
def check_rules(body: EntryAsk, db: Session = Depends(get_session)):
    _settings()
    return trading_rules.check_entry(db, body.model_dump(), time.time())


@router.post("/rules/ticket")
def ticket_rules(body: TicketRulesAsk, db: Session = Depends(get_session)):
    _settings()
    try:
        return trading_rules.record_ticket(db, body.model_dump(), time.time())
    except trading_rules.RulesError as exc:
        raise HTTPException(exc.status, str(exc)) from None


# ``GET /copilot/paper/replay``: the replay scorecard, and with ``with_days`` the past trading days offered (every replay run's closed trades,
# apart from live paper and real trades). ``GET /copilot/paper/replay/day?day=``: the tickers to suggest for a day.
# ``GET /copilot/paper/replay/bars?day=&symbol=``: that day's minute bars from the Charts history store (refused with the
# reason when they cannot be read). ``POST /copilot/paper/replay/runs``: start a replay run on a day. ``.../step``: bring
# a run to the replay clock (limits, stop and target worked bar by bar; at the close, or with ``end``, everything sold).
# ``.../orders``, ``.../orders/cancel``, ``.../auto``: the paper book's own orders at the replay clock, shares or one
# call or put. ``GET .../options``: the option picker (candidate expirations; the strikes whose contracts traded that
# day). Shares never read Tradier; an option's own trades are read once each through the chart feed
# (``engine/replay_options.py``). Never Robinhood; writes only replay runs' paper rows.

def _replay(call):
    _settings()
    try:
        return call()
    except paper_book.PaperError as exc:
        raise HTTPException(exc.status, str(exc)) from None


@router.get("/paper/replay")
def replay_home(with_days: bool = False, db: Session = Depends(get_session)):
    def call():
        found = {**paper_replay.scorecard(db), "spread_bps": paper_replay.SPREAD_BPS, "options": paper_replay.OPTIONS_RULE}
        if with_days:  # the market calendar: only when he opens replay, never on the desk's own read
            found["days"] = paper_replay.days(time.time())
            found["worst"] = replay_redo.worst(db, found["days"])  # Redo my worst: his biggest real losses on those days
        return found
    return _replay(call)


@router.get("/paper/replay/day")
def replay_day(day: str = Query(..., max_length=10), db: Session = Depends(get_session)):
    def call():
        found = paper_replay._past_day(day, time.time())
        return {"day": found.isoformat(), "symbols": paper_replay.suggestions(db, found)}
    return _replay(call)


@router.get("/paper/replay/bars")
def replay_bars(day: str = Query(..., max_length=10), symbol: str = Query(..., max_length=12)):
    def call():
        found = paper_replay._past_day(day, time.time())
        name = paper_replay.ticker(symbol)
        bars, hours = paper_replay.session_bars(name, found)
        keep = ("time", "open", "high", "low", "close", "volume")
        return {"symbol": name, "day": found.isoformat(), "open_at": hours[0], "close_at": hours[1],
                "bars": [{k: b[k] for k in keep} for b in bars]}
    return _replay(call)


@router.get("/paper/replay/options")
def replay_options(day: str = Query(..., max_length=10), symbol: str = Query(..., max_length=12), at: float = Query(...),
                   option_type: str | None = Query(None, max_length=4), expiry: str | None = Query(None, max_length=10),
                   strike: float | None = None):
    """The replay ticket's option picker at the replay clock: candidate expirations, and for a type and an expiration
    the strikes whose contracts traded that day, each read once (Tradier time and sales through the chart feed)."""
    return _replay(lambda: paper_replay.options(day, symbol, at, option_type, expiry, strike, time.time()))


class ReplayStart(BaseModel):
    day: str = Field(..., max_length=10)
    starting_cash: float | None = None


@router.post("/paper/replay/runs")
def replay_start(body: ReplayStart, db: Session = Depends(get_session)):
    def call():
        run = paper_replay.start(db, body.model_dump(), time.time())
        return paper_replay.view(db, run, paper_replay.regular(run.replay_day)[0])
    return _replay(call)


class ReplayStep(BaseModel):
    run_id: str = Field(..., max_length=40)
    at: float
    end: bool = False


@router.post("/paper/replay/step")
def replay_step(body: ReplayStep, db: Session = Depends(get_session)):
    return _replay(lambda: paper_replay.step(db, body.model_dump(), time.time()))


class ReplayOrder(OrderAsk):
    run_id: str = Field(..., max_length=40)
    at: float
    auto: bool = False


@router.post("/paper/replay/orders")
def replay_order(body: ReplayOrder, db: Session = Depends(get_session)):
    return _replay(lambda: paper_replay.order(db, body.model_dump(), time.time()))


class ReplayCancel(BaseModel):
    run_id: str = Field(..., max_length=40)
    at: float
    order_id: str = Field(..., max_length=40)


@router.post("/paper/replay/orders/cancel")
def replay_cancel(body: ReplayCancel, db: Session = Depends(get_session)):
    return _replay(lambda: paper_replay.cancel(db, body.model_dump(), time.time()))


class ReplayAuto(AutoAsk):
    run_id: str = Field(..., max_length=40)
    at: float


@router.post("/paper/replay/auto")
def replay_auto(body: ReplayAuto, db: Session = Depends(get_session)):
    return _replay(lambda: paper_replay.set_auto(db, body.model_dump(), time.time()))


# --- redo a real trade in replay (``engine/replay_redo.py``) ---------------------------------------------------------
# ``GET /copilot/paper/replay/redo?trade_id=``: what Replay needs to redo a closed real trade (its day, ticker, start
# times and the contract to preselect, or shares with the reason); nothing about how it went. ``POST
# /copilot/paper/replay/redo``: start the redo, a replay run linked to the trade. ``GET
# /copilot/paper/replay/redo/compare?run_id=``: the real trade beside the redo. Reads ``trade`` rows, never writes them.

@router.get("/paper/replay/redo")
def redo_plan(trade_id: str = Query(..., max_length=40), db: Session = Depends(get_session)):
    return _replay(lambda: replay_redo.plan(db, trade_id, time.time()))


class RedoStart(BaseModel):
    trade_id: str = Field(..., max_length=40)
    start: Literal["open", "before"] = "open"


@router.post("/paper/replay/redo")
def redo_start(body: RedoStart, db: Session = Depends(get_session)):
    return _replay(lambda: replay_redo.start(db, body.model_dump(), time.time()))


@router.get("/paper/replay/redo/compare")
def redo_compare(run_id: str = Query(..., max_length=40), db: Session = Depends(get_session)):
    return _replay(lambda: replay_redo.compare(db, run_id))
