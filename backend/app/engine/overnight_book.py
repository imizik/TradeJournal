"""QQQ overnight paper book: the rule that passed ``qqq-overnight-20261114-v1`` (research/notes/qqq-overnight-2026-11-14.md),
recorded live with the same fills before any money.

Each full session (the market calendar's regular close at 16:00), the first pass at or after 15:59:00 buys QQQ at the
ask of a fresh quote; the first pass at or after 09:30:00 on the next open session sells it at the bid of a fresh quote (the regular
session only: a position whose exit cannot fill waits for the next session rather than selling after hours).
Early closes have no entry, as in the study. A quote is fresh when its bid and ask are above zero, the ask is at or
above the bid and both were updated within ``QUOTE_AGE_SECONDS`` of the pass. When this process tried during 15:59 on a
session the calendar confirms but found no fresh quote before 16:00:00, the night is ``missed`` (counted, never filled);
a 15:59 the process never saw (switched on or restarted later, the calendar unreadable) leaves no row. An exit keeps
trying, at most once a minute, until it fills, and records its own time, so a late exit shows as late instead of being
dropped; while it is unsold no new night starts and the skipped entry day leaves no row. An exit after a whole session
passed (the book switched off or the process down that long) is recorded ``missed`` with a note, never counted: the
Dec 4, 2026 night sold Dec 11 after the book was off read as one -333 bp night.

Tradier first: only when its quote call fails or gives no fresh quote does a pass ask Alpaca's latest IEX quote
(``qqq_backup``), under the same freshness rule. Each leg records where its price came from (``entry_source``,
``exit_source``: ``tradier`` or ``alpaca_iex``; rows from before the backup read as ``tradier``); a night neither
gives a fresh quote for is missed exactly as before, and a past missed night is never filled in.

Paper only: normally one to three quote requests at 15:59 and one at the open (an unfilled exit, once a minute),
nothing placed anywhere, no message sent.
Storage is a SQLite file of its own (``OVERNIGHT_BOOK_PATH``), not the journal database: no migration. Everything is
derived from the rows, so a restart neither loses nor repeats a night. Off unless ``OVERNIGHT_BOOK_ENABLED=true`` (the
owner's switch); it runs on the level alert monitor's loop and never raises into it.
"""

from __future__ import annotations

from contextlib import closing
from datetime import date, datetime, timedelta
import logging
import os
from pathlib import Path
import sqlite3
import time
from typing import Callable

from app.engine import qqq_backup, tradier
from app.engine.chart_math import ET

log = logging.getLogger(__name__)

SYMBOL = "QQQ"
PROTOCOL_ID = "qqq-overnight-20261114-v1"
ENTRY_MINUTE = 15 * 60 + 59  # the buy goes at 15:59:00
FULL_CLOSE = 16 * 60  # entries only on sessions that close at 16:00
OPEN_MINUTE = 9 * 60 + 30  # the sell goes at 09:30:00
QUOTE_AGE_SECONDS = 60
RUN_SECONDS = 5  # the monitor passes every 20 s; this only stops a double pass
EXIT_RETRY_SECONDS = 60  # an exit that cannot fill asks again at most once a minute
STAKE = 10_000.0  # dollars a night, for the desk's dollar line (results are in basis points)
BACKTEST = {"protocol_id": PROTOCOL_ID, "mean_bp": 4.2, "interval_bp": [1.1, 7.13], "nights": 2711,
            "years": "2016-2026", "note": "research/notes/qqq-overnight-2026-11-14.md"}
DEFAULT_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "overnight_book.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS night (
    day TEXT PRIMARY KEY,            -- the entry session, New York date
    status TEXT NOT NULL,            -- open | closed | missed
    entry_at REAL, entry_bid REAL, entry_ask REAL,
    exit_day TEXT, exit_at REAL, exit_bid REAL, exit_ask REAL,
    note TEXT
);
"""


def enabled() -> bool:
    return os.environ.get("OVERNIGHT_BOOK_ENABLED", "").lower() == "true"


def store_path() -> Path:
    return Path(os.environ.get("OVERNIGHT_BOOK_PATH") or DEFAULT_PATH)


# ------------------------------------------------------------------ store


def add_column(db: sqlite3.Connection, table: str, column: str) -> None:
    """Add a TEXT column; another opener (the monitor beside a desk read) that added it first is fine."""
    try:
        db.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
    except sqlite3.OperationalError as exc:
        if "duplicate column" not in str(exc):
            raise


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.executescript(SCHEMA)
            have = {r[1] for r in db.execute("PRAGMA table_info(night)")}
            for column in ("entry_source", "exit_source"):  # added with the Alpaca backup; older rows are Tradier's
                if column not in have:
                    add_column(db, "night", column)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def nights(self) -> list[dict]:
        with closing(self._connect()) as db:
            return [_sourced(dict(r)) for r in db.execute("SELECT * FROM night ORDER BY day")]

    def night(self, day: str) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM night WHERE day = ?", (day,)).fetchone()
        return None if row is None else _sourced(dict(row))

    def open_night(self) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM night WHERE status = 'open' ORDER BY day DESC LIMIT 1").fetchone()
        return None if row is None else _sourced(dict(row))

    def enter(self, day: str, at: float, bid: float, ask: float, source: str = "tradier") -> None:
        with closing(self._connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO night (day, status, entry_at, entry_bid, entry_ask, entry_source) "
                       "VALUES (?, 'open', ?, ?, ?, ?)", (day, at, bid, ask, source))

    def miss(self, day: str, note: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO night (day, status, note) VALUES (?, 'missed', ?)", (day, note))

    def exit(self, day: str, exit_day: str, at: float, bid: float, ask: float, source: str = "tradier",
             note: str | None = None) -> None:
        """Sell the night; with ``note`` it is recorded ``missed`` instead (held past a whole session: not a night)."""
        with closing(self._connect()) as db, db:
            db.execute("UPDATE night SET status = ?, exit_day = ?, exit_at = ?, exit_bid = ?, exit_ask = ?, "
                       "exit_source = ?, note = COALESCE(?, note) WHERE day = ? AND status = 'open'",
                       ("closed" if note is None else "missed", exit_day, at, bid, ask, source, note, day))


def _sourced(night: dict) -> dict:
    """A filled leg recorded before the backup existed came from Tradier; a leg not filled has no source."""
    if night.get("entry_at") is not None and not night.get("entry_source"):
        night["entry_source"] = "tradier"
    if night.get("exit_at") is not None and not night.get("exit_source"):
        night["exit_source"] = "tradier"
    return night


# ------------------------------------------------------------------ rules (pure)


def fresh(quote, now: float) -> tuple[float, float] | None:
    """(bid, ask) when the quote is usable at ``now``, else None."""
    if quote is None or quote.bid is None or quote.ask is None or quote.bid <= 0 or quote.ask < quote.bid:
        return None
    for stamp in (quote.bid_date, quote.ask_date):
        if stamp is None or not now - QUOTE_AGE_SECONDS <= stamp / 1000 <= now + QUOTE_AGE_SECONDS:
            return None
    return float(quote.bid), float(quote.ask)


def result_bp(night: dict) -> float | None:
    if night.get("status") != "closed":
        return None
    return (night["exit_bid"] - night["entry_ask"]) / night["entry_ask"] * 10_000


def summary(nights: list[dict], now: float, on: bool, state: str) -> dict:
    """What the desk shows: the state now, the recorded nights newest first, and the running result."""
    closed = [n for n in nights if n["status"] == "closed"]
    bps = [result_bp(n) for n in closed]
    rows = []
    for n in reversed(nights):
        bp = result_bp(n)
        rows.append({"day": n["day"], "status": n["status"], "entry_at": n.get("entry_at"), "entry": n.get("entry_ask"),
                     "exit_day": n.get("exit_day"), "exit_at": n.get("exit_at"), "exit": n.get("exit_bid"),
                     "bp": None if bp is None else round(bp, 2), "dollars": None if bp is None else round(STAKE * bp / 10_000, 2),
                     "note": n.get("note"),
                     "entry_source": n.get("entry_source"), "exit_source": n.get("exit_source")})
    return {
        "enabled": on, "state": state, "symbol": SYMBOL, "stake": STAKE, "now": now, "backtest": BACKTEST,
        "nights": rows,
        "totals": {"closed": len(closed), "missed": sum(1 for n in nights if n["status"] == "missed"),
                   "mean_bp": round(sum(bps) / len(bps), 2) if bps else None,
                   "dollars": round(sum(STAKE * b / 10_000 for b in bps), 2) if bps else None,
                   "up": sum(1 for b in bps if b > 0)},
    }


# ------------------------------------------------------------------ the recorder


class OvernightBook:
    def __init__(self, calendar=None, *, clock: Callable[[], float] = time.time,
                 quote: Callable = tradier.get_quotes_once, backup: Callable = qqq_backup.quote,
                 store: Store | None = None):
        self.calendar = calendar
        self.clock = clock
        self.quote = quote
        self.backup = backup  # Alpaca's IEX quote, asked only when Tradier gives no fresh quote
        self.store = store or Store(store_path())
        self._last_run = 0.0
        self._last_exit_try = 0.0
        self._tried: set[str] = set()  # entry days whose 15:59 minute this process saw on a confirmed full session

    def deliver(self) -> None:
        """Nothing to send; present so the monitor can treat it like its other stages."""

    def hours(self, day: date) -> tuple[int, int, bool] | None:
        """(open, close, confirmed) in New York minutes, or None when the market is shut that day. Without the calendar
        a weekday is taken as a full session but not confirmed: it can enter on a fresh quote, never record a miss."""
        if day.weekday() >= 5:
            return None
        found = self.calendar.hours(day) if self.calendar is not None else None
        if not found:
            return OPEN_MINUTE, FULL_CLOSE, False
        if found.get("status") not in (None, "open") or found.get("close") is None:
            return None
        return int(found.get("open") or OPEN_MINUTE), int(found["close"]), True

    def _late(self, entry_day: str, today: date) -> str | None:
        """A note when a whole session passed between the entry and this exit (the book was off or the process down):
        that hold is not one night, so it is kept for the record but never counted. None for a normal next-open exit."""
        day = date.fromisoformat(entry_day) + timedelta(days=1)
        while day < today:
            hours = self.hours(day)
            if hours is not None and hours[2]:  # a calendar-confirmed session: an unread calendar never voids a night
                return f"Held through the {day:%b %-d} session (book off or process down): not a night, not counted"
            day += timedelta(days=1)
        return None

    def _quote(self, now: float) -> tuple[float, float, str] | None:
        """(bid, ask, source) from a fresh Tradier quote, else from a fresh Alpaca IEX quote, else None (the next pass
        tries again)."""
        try:
            got = fresh(self.quote([SYMBOL]).get(SYMBOL), now)
        except Exception as exc:  # a provider failure: the backup is asked
            log.warning("Overnight book quote failed: %s", exc)
            got = None
        if got is not None:
            return (*got, "tradier")
        try:
            got = fresh(self.backup(SYMBOL), now)
        except Exception as exc:
            log.warning("Overnight book backup quote failed: %s", exc)
            return None
        return None if got is None else (*got, qqq_backup.SOURCE)

    def run(self) -> None:
        try:
            self._run()
        except Exception:
            log.exception("Overnight book pass failed")

    def _run(self) -> None:
        now = self.clock()
        if now - self._last_run < RUN_SECONDS:
            return
        self._last_run = now
        moment = datetime.fromtimestamp(now, ET)
        today, minute = moment.date(), moment.hour * 60 + moment.minute
        hours = self.hours(today)
        if hours is None:
            return
        held = self.store.open_night()
        if held is not None:
            # Sold only in a regular session after the entry day; never bought again before it is sold.
            if (held["day"] < today.isoformat() and hours[0] <= minute < hours[1]
                    and now - self._last_exit_try >= EXIT_RETRY_SECONDS):
                self._last_exit_try = now
                got = self._quote(now)
                if got is not None:
                    self.store.exit(held["day"], today.isoformat(), now, *got, note=self._late(held["day"], today))
            return
        if hours[1] != FULL_CLOSE or self.store.night(today.isoformat()) is not None:
            return
        if minute == ENTRY_MINUTE:
            if hours[2]:
                self._tried.add(today.isoformat())
            got = self._quote(now)
            if got is not None:
                self.store.enter(today.isoformat(), now, *got)
        elif minute >= FULL_CLOSE and today.isoformat() in self._tried:
            self.store.miss(today.isoformat(), "no fresh QQQ quote between 15:59 and 16:00")


def read(now: float | None = None) -> dict:
    """The desk's view, from the store alone (no provider call). Off: an empty book that says so."""
    from app.engine import qqq_paper_coverage

    now = time.time() if now is None else now
    on = enabled()
    path = store_path()
    if not path.exists():
        return {**summary([], now, on, "flat"), "coverage": None}
    store = Store(path)
    nights = store.nights()
    state = "holding" if any(n["status"] == "open" for n in nights) else "flat"
    receipts = {(n["day"], ENTRY_MINUTE) for n in nights}
    coverage = qqq_paper_coverage.report(now, receipts, ((ENTRY_MINUTE, FULL_CLOSE),)) if on else None
    return {**summary(nights, now, on, state), "coverage": coverage}
