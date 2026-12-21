"""ES and NQ before the open: the desk's pre-market futures line.

No connected provider carries futures (Tradier and Alpaca are stocks and options), so this reads Yahoo's free
front-month quotes (``ES=F``, ``NQ=F``) through ``yfinance``, already the source of the VIX/10Y gauges. Unofficial and
delayed about ten minutes under CME's rules: display only, never a price to act on, record or alert from. Each row's
``at`` is the quote's own time, so a stale read shows its age. Read only in the pre-market (the desk's caller decides),
kept a minute, and a failed read waits five before the next try. Both symbols read at once, bounded by ``WAIT_SECONDS``;
one failing or slow symbol leaves the other.
"""

from __future__ import annotations

import logging
import math
from concurrent.futures import ThreadPoolExecutor, wait
import threading
import time

log = logging.getLogger(__name__)

SYMBOLS = (("ES", "ES=F"), ("NQ", "NQ=F"))
SOURCE = "Yahoo, delayed ~10 min"
KEEP_SECONDS = 60
RETRY_SECONDS = 300
TIMEOUT_SECONDS = 3
# The whole line's wait, well under the desk minute's per-read deadline (desk_minute.py): a slow Yahoo omits the line,
# never the session read. A read still running finishes on its worker and fills the cache for the next minute.
WAIT_SECONDS = 3.5
_pool = ThreadPoolExecutor(max_workers=len(SYMBOLS), thread_name_prefix="futures-line")

_lock = threading.Lock()
_kept: dict[str, tuple[float, dict | None]] = {}  # symbol -> (good until, row or None after a failure)


def _number(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def _quote(yahoo: str) -> dict | None:
    """The last trade, its time and the prior session's close from one Yahoo chart read; None when any is missing."""
    import yfinance as yf

    ticker = yf.Ticker(yahoo)
    bars = ticker.history(period="1d", interval="1m", prepost=True, auto_adjust=False, timeout=TIMEOUT_SECONDS)
    meta = ticker.history_metadata or {}
    last, at = _number(meta.get("regularMarketPrice")), meta.get("regularMarketTime")
    if (last is None or not at) and bars is not None and not bars.empty:
        closes = bars["Close"].dropna()
        if not closes.empty:
            last, at = _number(closes.iloc[-1]), closes.index[-1].timestamp()
    previous = _number(meta.get("previousClose")) or _number(meta.get("chartPreviousClose"))
    if hasattr(at, "timestamp"):  # yfinance 1.8 gives regularMarketTime as a pandas Timestamp, older ones as epoch seconds
        at = at.timestamp()
    if last is None or previous is None or not at:
        return None
    return {"last": round(last, 2), "previous_close": round(previous, 2),
            "change_pct": round((last - previous) / previous * 100, 2), "at": int(at)}


def _read(name: str, yahoo: str, now: float) -> dict | None:
    with _lock:
        kept = _kept.get(name)
        if kept and kept[0] > now:
            return kept[1]
    try:
        row = _quote(yahoo)
    except Exception:  # noqa: BLE001 - an unofficial source: any failure is a missing row, never a broken desk
        log.warning("Yahoo futures quote failed for %s", yahoo, exc_info=True)
        row = None
    with _lock:
        _kept[name] = (now + (KEEP_SECONDS if row else RETRY_SECONDS), row)
    return row


def rows(now: float | None = None) -> dict:
    """``{"source", "rows": [{"symbol", "last", "previous_close", "change_pct", "at"}]}``, only the symbols that read."""
    moment = time.time() if now is None else now
    reads = [(name, _pool.submit(_read, name, yahoo, moment)) for name, yahoo in SYMBOLS]
    wait([future for _, future in reads], timeout=WAIT_SECONDS)
    out = []
    for name, future in reads:
        row = future.result() if future.done() else None
        if row:
            out.append({"symbol": name, **row})
    return {"source": SOURCE, "rows": out}


def clear() -> None:
    with _lock:
        _kept.clear()
