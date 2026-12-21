"""One Tradier market WebSocket shared by private chart viewers and level alerts.

Regular clients receive validated trade prices. An explicit diagnostic can also
measure the previous minute’s provisional trade size. REST candles
remain the authority for volume, studies, and recovery after a missed event.
Level alerts (C5.1) add their symbols to the same subscription and see every
validated trade before the 250 ms coalescing; the stream records when it
covered each symbol, so the alert sweep judges only the minutes it did not.
"""

import asyncio
from datetime import date, datetime
import json
import logging
import math
import time
from typing import Callable, Iterable

import httpx
from websockets.asyncio.client import connect

from app.engine import tradier
from app.engine.chart_math import ET, INTERVALS, session_part


_log = logging.getLogger(__name__)
RELAY_SECONDS = 0.25

_INTRADAY = {name: width for name, width in INTERVALS.items() if name not in ("1D", "1W")}


def trade_event(row: dict, *, now: float | None = None, calendar: Callable[[date], dict | None] | None = None) -> dict | None:
    """Reject stale, invalid and correction events before they reach a chart.

    `calendar` returns the cached market day (never a provider call); without
    one the clock hours apply, as they do for bars when the calendar is missing.
    """
    if row.get("type") != "timesale" or str(row.get("cancel")).lower() == "true" or str(row.get("correction")).lower() == "true":
        return None
    try:
        symbol = str(row["symbol"])
        price = float(row["last"])
        at = float(row["date"]) / 1000
        size = float(row["size"])
        if not symbol or not math.isfinite(price) or price <= 0 or not math.isfinite(size) or size <= 0:
            return None
        if not math.isfinite(at) or abs((now if now is not None else time.time()) - at) > 120:
            return None
        dt = datetime.fromtimestamp(at, ET)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    part = session_part(dt, calendar(dt.date()) if calendar else None)
    if part is None:
        return None
    minute = dt.hour * 60 + dt.minute
    buckets = {}
    for name, width in _INTRADAY.items():
        anchor = part[1] + ((minute - part[1]) // width) * width
        finish = min(anchor + width, part[2])
        buckets[name] = {
            "time": int(dt.replace(hour=anchor // 60, minute=anchor % 60, second=0, microsecond=0).timestamp()),
            "end_time": int(dt.replace(hour=finish // 60, minute=finish % 60, second=0, microsecond=0).timestamp()),
            "extended": part[0] != "regular",
        }
    return {"type": "tick", "symbol": symbol, "at": at, "price": price, "open": price, "high": price, "low": price,
            "minute": buckets["1m"]["time"], "session": part[0], "buckets": buckets}


def merge_ticks(first: dict, last: dict) -> dict:
    """Same symbol/minute only: preserve the first open and every extreme."""
    merged = {**last, "open": first["open"], "high": max(first["high"], last["high"]),
              "low": min(first["low"], last["low"])}
    for field in ("received_at", "_received_mono"):
        if field in first:
            merged[field] = first[field]
    return merged


class SizeSample:
    """One voluntary subscriber, up to three symbols. No additional upstream requests.

    Report provisional sums only, never feed charts, alerts or forecasts. Sequence
    semantics and trade eligibility must be checked against completed REST bars.
    """

    def __init__(self, client_id: int, symbols: frozenset[str], start: float):
        self.client_id = client_id
        self.symbols = symbols
        self.buckets: dict[tuple[str, int], dict] = {}
        self.reset(start, "partial_minute")

    def reset(self, now: float, reason: str = "stream_reset"):
        self.starts = dict.fromkeys(self.symbols, (now, reason))
        self.buckets.clear()

    def _invalidate(self, symbol: str, now: float, reason: str):
        # Discard both the previous and current buckets for this symbol. A
        # correction may refer to an earlier trade, even across a boundary.
        self.starts[symbol] = ((int(now // 60) + 1) * 60, reason)
        self.buckets = {k: v for k, v in self.buckets.items() if k[0] != symbol}

    def observe(self, row: dict, tick: dict | None, now: float):
        symbol = row.get("symbol")
        if row.get("type") != "timesale" or not isinstance(symbol, str) or symbol not in self.symbols:
            return
        if tick is None:
            reason = next((key for key in ("cancel", "correction")
                           if str(row.get(key)).lower() == "true"), "invalid_trade")
            self._invalidate(symbol, now, reason)
            return
        minute = tick["minute"]
        if minute < self.starts[symbol][0]:
            return
        if (symbol, minute) not in self.buckets:
            current = int(now // 60) * 60
            self.buckets = {k: v for k, v in self.buckets.items() if current-60 <= k[1] <= current}
            if not current-60 <= minute <= current:
                self._invalidate(symbol, now, "minute_outside_window")
                return
            self.buckets[symbol, minute] = {"shares": 0, "prints": 0, "last": -1, "issue": None,
                                            "sequence": {"integer": 0, "missing": 0, "other": 0}}
        bucket = self.buckets[symbol, minute]
        # Keep counting field presence after the first rejection, never the
        # rejected minute's volume. One bad print and a missing feed field
        # otherwise look identical. No raw sequence values leave the sampler.
        seq = row.get("seq")
        bucket["sequence"]["integer" if type(seq) is int else "missing" if seq is None else "other"] += 1
        if bucket["issue"]:
            return
        size = float(row["size"])  # already checked by trade_event
        if type(seq) is not int:
            bucket["issue"] = "missing_sequence" if seq is None else "invalid_sequence_type"
            return
        if seq <= bucket["last"]:
            bucket["issue"] = "repeated_sequence" if seq == bucket["last"] else "decreasing_sequence"
            return
        if not size.is_integer() or isinstance(row["size"], bool) or size > 1_000_000_000:
            bucket["issue"] = "invalid_size"
            return
        bucket["last"] = seq
        bucket["shares"] += int(size)
        bucket["prints"] += 1

    def issue(self, symbol: str, now: float) -> str | None:
        minute = int(now // 60) * 60 - 60
        if symbol not in self.starts:
            return "not_sampled"
        start, reason = self.starts[symbol]
        if minute < start:
            return reason
        bucket = self.buckets.get((symbol, minute))
        return bucket["issue"] if bucket else "no_prints"

    def previous(self, symbol: str, now: float) -> dict | None:
        if self.issue(symbol, now):
            return None
        minute = int(now // 60) * 60 - 60
        bucket = self.buckets[symbol, minute]
        return {"minute": minute, "shares": bucket["shares"], "prints": bucket["prints"], "as_of": now}

    def sequence_counts(self, symbol: str, now: float) -> dict | None:
        minute = int(now // 60) * 60 - 60
        bucket = self.buckets.get((symbol, minute))
        return {"minute": minute, **bucket["sequence"]} if bucket else None


class ChartMarketStream:
    """Demand-driven single connection, fan-out and bounded reconnects."""

    def __init__(self, calendar: Callable[[date], dict | None] | None = None, clock: Callable[[], float] = time.time):
        self._calendar = calendar
        self._clock = clock
        # Level alerts (C5.1): symbols() to subscribe, on_tick() for each validated trade.
        self._alerts = None
        self._sample: SizeSample | None = None
        # Per symbol, when the subscription carried it: [start, end or None while it does].
        self._coverage: dict[str, list[list]] = {}
        # Each client (one browser tab) follows up to three symbols; the one
        # upstream connection subscribes to the union of every client's set.
        self._clients: dict[int, tuple[frozenset[str], asyncio.Queue]] = {}
        self._next_id = 0
        self._task: asyncio.Task | None = None
        self._stopping = False
        self._pending: dict[tuple[str, int], dict] = {}
        self._latest_at: dict[str, float] = {}

    def subscribe(self, symbols: str | Iterable[str]) -> tuple[int, asyncio.Queue]:
        self._next_id += 1
        queue: asyncio.Queue = asyncio.Queue(maxsize=64)
        self._clients[self._next_id] = (frozenset([symbols] if isinstance(symbols, str) else symbols), queue)
        queue.put_nowait({"type": "status", "state": "connecting"})
        if self._task is None or self._task.done():
            self._stopping = False
            self._task = asyncio.create_task(self._run())
        return self._next_id, queue

    def sample_sizes(self, client_id: int) -> SizeSample | None:
        symbols, _ = self._clients[client_id]
        if self._sample is not None or not 1 <= len(symbols) <= 3:
            return None
        self._sample = SizeSample(client_id, symbols, self._clock())
        return self._sample

    def unsubscribe(self, client_id: int) -> None:
        if self._sample is not None and self._sample.client_id == client_id:
            self._sample = None
        self._clients.pop(client_id, None)

    def attach(self, alerts) -> None:
        """Carry the level alert monitor's symbols and hand it every validated trade."""
        self._alerts = alerts

    def ensure_running(self) -> None:
        """Start the connection when only alerts want it (no viewer has subscribed). Event loop only."""
        if (self._task is None or self._task.done()) and self._wanted() and not self._stopping:
            self._task = asyncio.create_task(self._run())

    def covered(self, symbol: str, start: float, end: float) -> bool:
        """Whether one connected subscription carried ``symbol`` from ``start`` through ``end``."""
        return any(s <= start and (e is None or e >= end) for s, e in self._coverage.get(symbol, ()))

    def _cover(self, subscribed: set[str]) -> None:
        now = self._clock()
        if self._sample is not None:
            self._sample.reset(now)
        for symbol, spans in self._coverage.items():
            if spans and spans[-1][1] is None and symbol not in subscribed:
                spans[-1][1] = now
        for symbol in subscribed:
            spans = self._coverage.setdefault(symbol, [])
            if not spans or spans[-1][1] is not None:
                spans.append([now, None])
        for symbol in list(self._coverage):
            # Two days is longer than any alert sweep looks back.
            self._coverage[symbol] = [span for span in self._coverage[symbol] if span[1] is None or span[1] > now - 2 * 86400]
            if not self._coverage[symbol]:
                del self._coverage[symbol]

    async def stop(self) -> None:
        self._stopping = True
        self._clients.clear()
        self._sample = None
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    def _publish(self, event: dict) -> None:
        for symbols, queue in self._clients.values():
            if event["type"] == "tick" and event["symbol"] not in symbols:
                continue
            if not queue.full():
                queue.put_nowait(event)
                continue
            # A slow browser may still need an earlier minute's high/low.
            # Compact identical buckets before considering a bounded eviction.
            ticks: dict[tuple[str, int], dict] = {}
            status = None
            resync = False
            backlog = [queue.get_nowait() for _ in range(queue.qsize())] + [event]
            for item in backlog:
                if item["type"] == "status":
                    status = item
                    resync |= item.get("resync", False)
                else:
                    key = (item["symbol"], item["minute"])
                    ticks[key] = merge_ticks(ticks[key], item) if key in ticks else item
            ordered = sorted(ticks.values(), key=lambda tick: tick["at"])
            if len(ordered) + int(status is not None) > queue.maxsize:
                resync = True
            if resync:
                status = {"type": "status", "state": "fallback", "resync": True}
            if status is not None:
                queue.put_nowait(status)
            available = queue.maxsize - int(status is not None)
            for item in ordered[-available:] if available else []:
                queue.put_nowait(item)

    def _receive(self, message: str | bytes) -> None:
        if isinstance(message, bytes):
            message = message.decode("utf-8", errors="replace")
        wanted = self._wanted()
        for line in message.splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                row = None
            if not isinstance(row, dict):
                if self._sample is not None:
                    self._sample.reset(self._clock(), "malformed_message")
                continue
            if row.get("error"):
                raise ValueError("Tradier rejected the market-stream subscription")
            tick = trade_event(row, calendar=self._calendar)
            if self._sample is not None:
                self._sample.observe(row, tick, self._clock())
            if tick is None or tick["symbol"] not in wanted:
                continue
            symbol = tick["symbol"]
            if tick["at"] < self._latest_at.get(symbol, 0):
                continue
            self._latest_at[symbol] = tick["at"]
            if self._alerts is not None:
                self._alerts.on_tick(tick)
            tick["received_at"] = self._clock()
            tick["provider_ms"] = (tick["received_at"] - tick["at"]) * 1000
            tick["_received_mono"] = time.monotonic()
            key = (symbol, tick["minute"])
            pending = self._pending.get(key)
            if pending is None:
                self._pending[key] = tick
            else:
                self._pending[key] = merge_ticks(pending, tick)

    def _wanted(self) -> set[str]:
        viewers = set().union(*(symbols for symbols, _ in self._clients.values()))
        return viewers | self._alerts.symbols() if self._alerts is not None else viewers

    def _flush(self) -> None:
        pending = sorted(self._pending.values(), key=lambda tick: tick["at"])
        self._pending.clear()
        for event in pending:
            received = event.pop("_received_mono", None)
            event["relay_ms"] = (time.monotonic() - received) * 1000 if received is not None else None
            self._publish(event)

    async def _session(self) -> tuple[str, str]:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(
                f"{tradier.TRADIER_BASE_URL}/v1/markets/events/session",
                headers={"Authorization": f"Bearer {tradier.TRADIER_API_KEY}", "Accept": "application/json"},
            )
            response.raise_for_status()
            stream = response.json()["stream"]
            session_id = stream["sessionid"]
            if not isinstance(session_id, str) or not session_id:
                raise ValueError("Invalid Tradier market-stream session")
        # The live session response supplies an HTTPS URL for HTTP streaming.
        # WebSocket clients use Tradier's separate, fixed wss endpoint.
        return "wss://ws.tradier.com/v1/markets/events", session_id

    async def _run(self) -> None:
        delay = 1
        try:
            while self._wanted() and not self._stopping:
                try:
                    url, session_id = await self._session()
                    async with connect(url, compression=None, proxy=None, open_timeout=10, ping_interval=20) as socket:
                        subscribed: set[str] = set()
                        detailed_for = None
                        session_started = time.monotonic()
                        last_flush = session_started
                        delay = 1
                        while not self._stopping:
                            wanted = self._wanted()
                            if not wanted:
                                break
                            probe = self._sample.client_id if self._sample else None
                            if wanted != subscribed or probe != detailed_for:
                                if subscribed and time.monotonic() - session_started > 240:
                                    break  # Renew the short-lived session before changing symbols.
                                payload = {"symbols": sorted(wanted), "filter": ["timesale"],
                                           "sessionid": session_id, "linebreak": True, "validOnly": True}
                                # Tradier defaults to basic timesales. Request extended
                                # fields for the diagnostic even on an unchanged watchlist.
                                if probe is not None or detailed_for is not None:
                                    payload["advancedDetails"] = probe is not None
                                await socket.send(json.dumps(payload))
                                subscribed = wanted
                                detailed_for = probe
                                self._cover(subscribed)
                                self._publish({"type": "status", "state": "connected"})
                            try:
                                message = await asyncio.wait_for(socket.recv(), timeout=max(0.001, RELAY_SECONDS - (time.monotonic() - last_flush)))
                            except asyncio.TimeoutError:
                                message = None
                            if message is not None:
                                self._receive(message)
                            if time.monotonic() - last_flush >= RELAY_SECONDS:
                                self._flush()
                                last_flush = time.monotonic()
                        self._flush()
                        self._cover(set())
                except asyncio.CancelledError:
                    self._cover(set())
                    raise
                except Exception as exc:
                    # Provider errors never contain a token or session ID in logs.
                    _log.warning("Tradier chart stream disconnected (%s)", type(exc).__name__)
                    self._cover(set())
                    self._pending.clear()
                    self._publish({"type": "status", "state": "fallback"})
                    if self._wanted() and not self._stopping:
                        await asyncio.sleep(delay)
                        delay = min(delay * 2, 30)
        finally:
            self._pending.clear()
            self._task = None
            # A new viewer may have subscribed just as the previous viewer left.
            if self._wanted() and not self._stopping:
                self._task = asyncio.create_task(self._run())
