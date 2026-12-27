"""Price-only, forward-only morning snapshots. One cache per API process.

The visible page drives reads. No worker, journal access, stored market data or
background loop. Earlier bars provide baselines only, never tomorrow's labels.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
import logging
from math import exp, isfinite, log, sqrt
from statistics import median
from threading import Lock
import time

from app.engine import alpaca
from app.engine.chart_calendar import chart_calendar
from app.engine.chart_math import ET
from app.engine.lens_model import FITS, LAST_SESSION, PERIOD, STOCKS

logbook = logging.getLogger(__name__)
SYMBOLS = (*STOCKS, "SPY", "QQQ")
CLOCKS = (3, 6, 12)  # Number of completed five-minute bars from 09:30.
OPEN = 570
WARM_PER_READ = 3


class Unavailable(Exception):
    """Safe message for the page."""


class Refused(Unavailable):
    """Fast provider reads return an empty object on a refusal."""


def _log(x):
    return log(max(x, 1e-8))


def _predict(fit, features):
    scaled = [
        max(-4, min(4, (x - mu) / sd))
        for x, mu, sd in zip(features, fit["mean"], fit["sd"], strict=True)
    ]
    return [
        1 / (1 + exp(-sum(a * b for a, b in zip([1, *scaled], weights, strict=True))))
        for weights in fit["weights"]
    ]


def _metrics(bars, k):
    # (open, high, low, close, volume) with consecutive offsets beginning at 0.
    window = bars[:k]
    if len(window) < k:
        return None
    ranges = [_log(b[1] / b[2]) for b in window]
    prices = [window[0][0], *(b[3] for b in window)]
    return (
        sqrt(sum(r * r for r in ranges)),
        sum(b[4] for b in window),
        sqrt(sum((_log(b) - _log(a)) ** 2 for a, b in zip(prices, prices[1:]))),
        _log(ranges[-1] / max(sum(ranges) / k, 1e-8)),
        prices[-1],
    )


def _panel(tape, k):
    stocks = {s: m for s in STOCKS if (m := _metrics(tape.get(s, []), k))}
    spy = _metrics(tape.get("SPY", []), k)
    if len(stocks) < 135 or not spy or not _metrics(tape.get("QQQ", []), k):
        raise Unavailable("Incomplete SIP bars for the stock list or index funds.")
    return stocks, spy[0]


def baseline(tape):
    return {
        k: {s: values[:2] for s, values in _panel(tape, k)[0].items()} for k in CLOCKS
    }


def features(tape, history, k):
    """The model's inputs per stock. Refits train on this same function."""
    if len(history) != 20:
        raise Unavailable("The 20-session baseline is incomplete.")
    stocks, spy_range = _panel(tape, k)
    market = median(v[0] for v in stocks.values())
    rows = {}
    for symbol, (rv, vol, cv, pace, price) in stocks.items():
        prior = [d[k][symbol] for d in history if symbol in d[k]]
        if len(prior) < 15 or not 20 <= price <= 1000:
            continue
        typical = median(row[0] for row in prior)
        relative = vol / median(row[1] for row in prior)
        inputs = [
            _log(cv),
            _log(rv),
            _log(typical),
            _log(relative),
            _log(market),
            _log(spy_range),
            pace,
        ]
        rows[symbol] = (inputs, relative, price)
    return rows


def predict(tape, history, k):
    results = {}
    fit = FITS[k]
    for symbol, (inputs, relative, _) in features(tape, history, k).items():
        move, raw = _predict(fit["main"], inputs)
        raw = max(1e-6, min(1 - 1e-6, raw))
        z = log(raw / (1 - raw))
        (both,) = _predict(fit["cal"], [z, z * z, z**3])
        results[symbol] = {"move": move, "both": both, "volume": relative}
    if not results:
        raise Unavailable("No stock has enough matching history.")
    return results


def fetch(day: date, k: int):
    start = datetime(day.year, day.month, day.day, 9, 30, tzinfo=ET)
    params = dict(
        symbols=",".join(SYMBOLS),
        timeframe="5Min",
        feed="sip",
        adjustment="raw",
        start=start.isoformat(),
        end=(start + timedelta(minutes=k * 5, seconds=-1)).isoformat(),
        limit=10000,
    )
    tape = {s: [] for s in SYMBOLS}
    for _ in range(3):
        page = alpaca._alpaca_get_fast("/v2/stocks/bars", params)
        if not page:
            raise Refused("Alpaca refused the SIP bars. Check market data access.")
        for s, rows in page["bars"].items():
            bars = tape[s]
            for row in rows:
                dt = datetime.fromisoformat(row["t"].replace("Z", "+00:00"))
                offset = (dt - start).total_seconds()
                if offset < 0 or offset >= k * 300 or offset % 300:
                    raise Unavailable("Unexpected SIP timestamp.")
                if offset != len(bars) * 300:
                    # Preserve a valid prefix, never compress a gap into a candle.
                    if offset < len(bars) * 300:
                        raise Unavailable("Duplicate or out-of-order SIP bar.")
                    break
                o, h, low, c, v = values = [
                    row[key] for key in ("o", "h", "l", "c", "v")
                ]
                if (
                    not all(isfinite(x) and x > 0 for x in values)
                    or not low <= min(o, c) <= max(o, c) <= h
                ):
                    break
                bars.append(values)
        if not page.get("next_page_token"):
            return tape
        params["page_token"] = page["next_page_token"]
    raise Unavailable("Incomplete SIP response.")


def _sessions(today):
    days = []
    for i in range(50):
        day = today - timedelta(days=i)
        if day.weekday() >= 5:
            continue
        hours = chart_calendar.hours(day)
        if not hours:
            raise Unavailable(
                "Trading calendar unavailable. Session dates have not been guessed."
            )
        if (hours["open"], hours["close"]) == (OPEN, 960):
            days.append(day)
            if len(days) == 21:
                return days
    raise Unavailable("Incomplete calendar history.")


def _due(minutes, lag=1):
    return max((k for k in CLOCKS if minutes >= OPEN + k * 5 + lag), default=0)


class Lens:
    def __init__(self):
        self.lock = Lock()
        self.history = {}
        self.session = None
        self.panels = {}
        self.reads = {}
        self.tape = {}
        self.next_try = 0
        self.note = ""
        self.delayed = False

    def _update(self, now, minute):
        days = _sessions(now.date())
        day = days[0]
        if day > LAST_SESSION:
            raise Unavailable(
                f"Odds expired. The {PERIOD} model stopped after "
                f"{LAST_SESSION:%B} {LAST_SESSION.day}, {LAST_SESSION.year} and needs a refit."
            )
        review = day != now.date()
        if self.session != day:
            self.session = day
            self.panels = {}
            self.reads = {}
            self.tape = {}
            self.delayed = False
            self.history = {d: h for d, h in self.history.items() if d in days[1:]}
        # A weekend/holiday can reuse the previous session's partially loaded
        # panels. Its wall clock must never delay an already completed morning.
        if review:
            self.delayed = False
        if not review and minute < OPEN:
            return
        missing = [d for d in days[1:] if d not in self.history]
        for d in missing[:WARM_PER_READ]:
            self.history[d] = baseline(fetch(d, 12))
        if len(missing) > WARM_PER_READ:
            return
        due = 12 if review else _due(minute)
        if not due or due in self.panels:
            return
        if self.delayed:
            due = _due(minute, 16)
            if not due or due in self.panels:
                return
        try:
            tape = fetch(day, due)
        except Refused:
            if review or self.delayed or minute >= OPEN + due * 5 + 16:
                raise
            self.delayed = True
            due = _due(minute, 16)
            if not due or due in self.panels:
                return
            tape = fetch(day, due)
        # Validate the entire incoming tape before publishing anything. A fresh
        # fetch may correct an earlier candle. Keep each first reading paired
        # with its own close, but use the full current tape for new checkpoints.
        history = [self.history[d] for d in days[1:]]
        current = {k: predict(tape, history, k) for k in CLOCKS if k <= due}
        panels = {**current, **self.panels}
        reads = dict(self.reads)
        for k, panel in current.items():
            if k not in reads:
                reads[k] = {
                    "requested": now.isoformat(),
                    "prices": {s: tape[s][k - 1][3] for s in panel},
                }
        self.tape = {
            s: bars
            for s, bars in tape.items()
            if s in ("SPY", "QQQ") or any(s in p for p in panels.values())
        }
        self.panels = panels
        self.reads = reads

    def read(self, now: datetime):
        minute = now.hour * 60 + now.minute
        meta = {"now": now.isoformat(), "symbols": STOCKS, "period": PERIOD}
        if not alpaca.alpaca_configured():
            return {
                **meta,
                "state": "unavailable",
                "note": "Alpaca SIP is not configured.",
            }
        if not self.lock.acquire(blocking=False):
            return {
                **meta,
                "state": "loading",
                "note": "Another screen is fetching the morning data.",
            }
        try:
            if time.monotonic() >= self.next_try:
                self.note = ""
                try:
                    self._update(now, minute)
                except Unavailable as exc:
                    self.note = str(exc)
                except Exception as exc:
                    logbook.warning("Lens data unavailable (%s)", type(exc).__name__)
                    self.note = "Could not verify market data. Retrying automatically."
                self.next_try = time.monotonic() + (30 if self.note else 1)
            if self.note:
                return {**meta, "state": "unavailable", "note": self.note}
            review = self.session != now.date()
            state = "review" if review else "expired" if minute >= 690 else "active"
            if not self.panels:
                if len(self.history) < 20 and (review or minute >= OPEN):
                    return {
                        **meta,
                        "state": "loading",
                        "note": f"Preparing volume history · {len(self.history)} of 20 sessions",
                    }
                state = "waiting"
            return {
                **meta,
                "state": state,
                "session": self.session.isoformat(),
                "delayed": self.delayed,
                "panels": self.panels,
                "reads": self.reads,
                "bars": self.tape,
            }
        finally:
            self.lock.release()


lens = Lens()
