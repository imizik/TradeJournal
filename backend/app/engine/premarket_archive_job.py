"""Prepare the dated roster before 09:00, then capture exactly one SIP snapshot pass.

Without real-time SIP entitlement (Alpaca's free plan refuses any request whose end is newer than ``DELAY``, with a
403), the 09:00 capture cannot run and the canonical day file stays open for a labelled reconstruction, as before.
The morning brief still needs the market's movers at 09:00, so in that case the job saves what the delay allows: the
same ranking from the same raw SIP minutes, through 08:44 instead of 08:59, labelled ``delayed-sip`` with ``as_of``
08:45, in ``DELAYED`` beside the canonical files (never among them: a canonical file is 09:00 data only). Until
December 3, 2026 the job had no such path and, on the free plan, had never saved a day."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import logging
import os

import httpx

from app.engine.premarket_archive import ET, ROOT, Market, at, inputs, rank_inputs, read_minutes, save

log = logging.getLogger(__name__)
DELAY = timedelta(minutes=15)  # the newest SIP data a plan without real-time entitlement may read
DELAYED = "delayed"  # ROOT / DELAYED / <day>.json


def now():
    return datetime.now(ET)


def realtime(market, day):
    """Whether this account may read SIP data newer than ``DELAY``: one small read of the last minutes, so the choice
    of path never depends on when the big warm-up read happens to run (an 08:44 end is refused at 08:50 and served at
    09:00 on the same plan)."""
    moment = now()
    try:
        for _ in market.bars(["SPY"], "1Min", moment - timedelta(minutes=5), moment, day):
            pass
        return True
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 403:
            raise
        return False


def prepare(day):
    with httpx.Client(timeout=30) as client:
        market = Market(client, os.environ)
        days = market.calendar(day - timedelta(days=14), day)
        if days[-1] == day:
            live = realtime(market, day)
            symbols = market.symbols(day)
            # Finish historical setup ahead of the time-critical 09:00 batch. Without real-time SIP, warm up with the
            # minutes the delay allows at 08:45; ``capture_delayed`` reads the rest.
            through = at(day, 9) - timedelta(minutes=16) - (timedelta(0) if live else DELAY)
            return symbols, *inputs(market, day, days[-2], symbols, through), live
    return None


def capture(day, symbols, closes, totals, market, root, clock=now):
    cutoff = at(day, 9)
    deadline = cutoff + timedelta(minutes=1)
    started = clock()
    if not cutoff <= started < deadline or (root / f"{day}.json").exists():
        return
    # Both independent read passes start at the checkpoint. The warmed-up
    # minute accumulator contains only 04:00..08:44. Never accept a late floor.
    with ThreadPoolExecutor(max_workers=1) as pool:
        tail = pool.submit(read_minutes, market, symbols, cutoff - timedelta(minutes=15),
                           cutoff - timedelta(minutes=1), totals)
        snapshots = market.snapshots(symbols)
        snapshot_end = clock()
        tail.result()
    observed = clock()
    if observed >= deadline:
        raise ValueError("09:00 market-data window expired")
    record = rank_inputs(day, symbols, closes, totals, snapshots)
    record.update(snapshot_started_at=started.isoformat(), snapshot_finished_at=snapshot_end.isoformat(),
                  inputs_finished_at=observed.isoformat(), saved_at=clock().isoformat())
    return save(root, day, record)


def capture_delayed(day, symbols, closes, totals, market, root, clock=now):
    """The 08:45 ranking, read once the delay has passed (from 09:00): the warmed-up minutes hold 04:00..08:29, this
    reads 08:30..08:44. Saved once under ``DELAYED``; never a canonical 09:00 file."""
    as_of = at(day, 9) - DELAY
    path = root / DELAYED / f"{day.isoformat()}.json"
    started = clock()
    if not as_of + DELAY <= started < as_of + DELAY + timedelta(minutes=2) or path.exists():
        return
    read_minutes(market, symbols, as_of - DELAY, as_of - timedelta(minutes=1), totals)
    record = rank_inputs(day, symbols, closes, totals, as_of=as_of, source="delayed-sip")
    record.update(inputs_finished_at=clock().isoformat(), saved_at=clock().isoformat())
    return save(root / DELAYED, day, record)


def collect(day, prepared):
    *warmed, live = prepared
    with httpx.Client(timeout=30) as client:
        (capture if live else capture_delayed)(day, *warmed, Market(client, os.environ), ROOT)


async def sleep_until(target):
    # Wall-clock subtraction across a weekend DST change can miss Monday's pass.
    await asyncio.sleep(max(0, target.timestamp() - now().timestamp()))


async def run():
    while True:
        current = now()
        day = current.date()
        cutoff = at(day, 9)
        if current >= cutoff + timedelta(minutes=1):
            day += timedelta(days=1)
        while day.weekday() >= 5:
            day += timedelta(days=1)
        cutoff = at(day, 9)
        await sleep_until(cutoff - timedelta(minutes=15))
        try:
            if now() < cutoff and not (ROOT / f"{day}.json").exists() and not (ROOT / DELAYED / f"{day}.json").exists():
                prepared = await asyncio.to_thread(prepare, day)
                if prepared:
                    # The delayed read asks for minutes through 08:44; a margin keeps its end clear of the 15 minutes.
                    await sleep_until(cutoff + timedelta(seconds=0 if prepared[-1] else 20))
                    await asyncio.to_thread(collect, day, prepared)
        except Exception:
            log.exception("Pre-market archive failed for %s", day)
        # No late catch-up can be called contemporaneous.
        await sleep_until(cutoff + timedelta(minutes=1))
