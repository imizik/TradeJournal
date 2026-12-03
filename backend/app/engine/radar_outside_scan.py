"""Four optional whole-market checkpoints. Kept outside the Radar recorder and its alert pipeline.

The roster, its 20-session liquidity and the previous closes come from raw SIP daily bars (historical, so any Alpaca
plan reads them). The checkpoint itself reads Tradier's live quotes (``read_quotes``) since December 3, 2026: the
batched SIP snapshot it used before needs real-time SIP entitlement, and without it every checkpoint since the scan
shipped (71 of 71) was saved ``unavailable``."""
import asyncio
from datetime import date, datetime, time, timedelta
import logging
import os
from pathlib import Path

import httpx

from app.ai.copilot_breadth import members
from app.engine import tradier
from app.engine.premarket_archive import ET, Market
from app.engine.premarket_archive_job import now, sleep_until
from app.engine.radar_store import load_universe
from app.engine.radar_whole_market import LOOKBACK, MIN_PRICE, daily_inputs, sessions
from app.engine.scalp_shortlist_store import publish_once, read_record

CHECKPOINTS = (time(9, 45), time(10, 30), time(12), time(14))
FRESH = timedelta(minutes=5)  # a stock counts only on a trade this long before the read: an older price is not the checkpoint's
SKEW = timedelta(seconds=2)  # a trade stamped this far past our own clock is still the read's (two clocks, one market)
QUOTE_BATCH = 1000  # symbols a Tradier quote request (about 2,000 liquid outside-list stocks: two or three requests)
ROOT = Path(__file__).resolve().parents[2] / "data" / "radar_outside_list"
log = logging.getLogger(__name__)


def enabled():
    return os.getenv("RADAR_WHOLE_MARKET_ENABLED", "").lower() == "true" and os.getenv("TJ_DOT_TRIAL_ENABLED") != "true"


def archive_path(slot):
    return ROOT / slot.date().isoformat() / f"{slot:%H%M}.json"


def feed_sessions():
    return sorted((p.name for p in ROOT.glob("????-??-??") if p.is_dir()), reverse=True)[:30]


def checkpoints(session):
    day = date.fromisoformat(session)
    records = []
    for t in reversed(CHECKPOINTS):
        slot = datetime.combine(day, t, ET)
        try:
            record = read_record(archive_path(slot))
        except (OSError, ValueError):
            record = dict(as_of=slot.isoformat(), status="unavailable", rows=[])
        if record is not None:
            records.append(record)
    return records


def prepare(day):
    with httpx.Client(timeout=30) as client:
        market = Market(client, os.environ)
        calendar = sessions(market, day - timedelta(days=45), day)
        if day not in calendar:
            return None
        adv, previous, _ = daily_inputs(market, day, list(calendar)[:-1][-LOOKBACK:])
    tracked = {r["symbol"] for r in load_universe()["symbols"]}
    outside = {s: avg for s, avg in adv.items() if s not in tracked and s != "SPY"}
    if not outside:
        raise ValueError("No liquid outside-list stocks")
    return calendar[day], outside, previous, members()[0]


def read_quotes(symbols):
    """Tradier's live quote for each symbol, keyed as asked (Tradier writes BRK.B as BRK/B). One it does not know is
    absent. A failed request raises, and so does a batch that comes back with no quote at all (a fault body under
    HTTP 200 parses as none): the checkpoint is then saved unavailable, never ranked on part of the market."""
    asked = {s.replace(".", "/"): s for s in symbols}
    names, quotes = sorted(asked), {}
    for i in range(0, len(names), QUOTE_BATCH):
        found = tradier.get_quotes(names[i:i + QUOTE_BATCH])
        if not found:
            raise ValueError("Tradier returned no quotes for a batch")
        for name, quote in found.items():
            if name in asked:
                quotes[asked[name]] = quote
    return quotes


def rank(slot, quotes, outside, previous, sectors, observed):
    # ``slot`` is the checkpoint's label; ``observed`` is when the quotes were read, a few seconds into its minute.
    # SPY and every ranked name are priced on a trade inside the same FRESH before that read. Day dollar volume is the
    # last price times the day's volume so far (Tradier's quote carries no VWAP).
    def current(symbol):
        quote = quotes.get(symbol)
        if quote is None or not quote.last or quote.last <= 0 or not quote.volume or quote.volume <= 0 or not quote.trade_date:
            return None
        traded = datetime.fromtimestamp(quote.trade_date / 1000, ET)
        if not observed - FRESH <= traded <= observed + SKEW:
            return None
        return float(quote.last), float(quote.last) * quote.volume

    spy = current("SPY")
    if spy is None:
        raise ValueError("No fresh SPY quote")
    spy_return = (spy[0] / previous["SPY"] - 1) * 100
    rows = []
    covered = 0
    for symbol, avg in outside.items():
        reading = current(symbol)
        if reading is None:
            continue
        covered += 1
        price, dollars = reading
        relative = (price / previous[symbol] - 1) * 100 - spy_return
        if price >= MIN_PRICE and abs(round(relative, 8)) >= 4.5:
            rows.append(dict(kind="outside_list", symbol=symbol, price=price, move_vs_spy_pp=round(relative, 4),
                             dollar_volume=dollars, avg_dollar_volume=avg, sector=sectors.get(symbol)))
    if not covered:
        raise ValueError("No fresh outside-list quotes")
    rows.sort(key=lambda r: (-abs(r["move_vs_spy_pp"]), r["symbol"]))
    return dict(as_of=slot.isoformat(), status="ok", source="tradier-quotes", observed_at=observed.isoformat(),
                covered=covered, requested=len(outside), rows=rows[:10])


def capture(slot, prepared, quotes=read_quotes, clock=now):
    path = archive_path(slot)
    if path.exists():
        return
    close, outside, previous, sectors = prepared
    deadline = slot + timedelta(minutes=1)
    if slot.time() >= close:
        return
    if not slot <= clock() < deadline:
        raise ValueError("Outside the checkpoint minute")
    read = quotes(sorted({*outside, "SPY"}))
    observed = clock()
    if not slot <= observed < deadline:
        raise ValueError("Quote pass missed the checkpoint")
    return publish_once(path, rank(slot, read, outside, previous, sectors, observed))


def collect(slot, prepared):
    capture(slot, prepared)


async def scan_day(day):
    prepared = None
    for t in CHECKPOINTS:
        slot = datetime.combine(day, t, ET)
        if now() >= slot + timedelta(minutes=1) or archive_path(slot).exists():
            continue
        try:
            if prepared is None:
                await sleep_until(slot - timedelta(minutes=20))
                prepared = await asyncio.to_thread(prepare, day)
            if not prepared or t >= prepared[0]:
                break  # holiday or early close
            # A few seconds past the minute, so the checkpoint's own trades are in the quotes.
            await sleep_until(slot + timedelta(seconds=5))
            await asyncio.to_thread(collect, slot, prepared)
        except Exception as exc:
            # A failed quote read (or missing input) never becomes an empty ranking.
            log.warning("Outside-list checkpoint unavailable at %s (%s)", slot, type(exc).__name__)
            await sleep_until(slot)
            publish_once(archive_path(slot), dict(as_of=slot.isoformat(), status="unavailable", rows=[]))


async def run():
    while True:
        day = now().date()
        if day.weekday() < 5:
            try:
                await scan_day(day)
            except OSError:
                log.exception("Could not save outside-list checkpoints for %s", day)
        await sleep_until(datetime.combine(day + timedelta(days=1), time(0), ET))
