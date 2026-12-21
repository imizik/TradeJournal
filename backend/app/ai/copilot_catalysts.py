"""What hit a symbol since the close before today's session, lined up with the tape (the copilot's ``get_catalysts``).

The window starts at the previous session's close on purpose: after the bell it still holds today's whole session and
its after-hours, which is what "why did it move today" asks about. ``since`` names the moment, and so do the notes.

Three free sources, newest first, each item with when it landed and how the stock traded in the 15 minutes after:

- **SEC filings** from EDGAR's per-company Atom feed (``browse-edgar ... output=atom``), which stamps each filing with
  its acceptance time and a UTC offset. Only the forms that move a short-dated trade are kept: current reports (8-K,
  6-K), offerings (S-1, S-3, F-1, F-3, 424B*, FWP), insider sales and notices (4, 144), ownership stakes (13D/13G) and
  periodic reports (10-Q, 10-K, 20-F, 40-F). The ``SEC_USER_AGENT`` contact the Financials tab uses goes with it.
- **Trading halts** from Nasdaq Trader's halts RSS (all US listings, today's halts, LULD pauses included). Read at most
  once a minute, as Nasdaq asks.
- **Headlines** from the Alpaca news feed (Benzinga's wire; machine-written summaries are dropped in ``news``).

Minute bars (the chart feed's Tradier time and sales, extended hours) give each item its reaction: the move over the
next 15 minutes and the volume of the next five minutes against the hour before. Sharp minutes no item explains are
listed as unexplained moves, so "no catalyst: the move follows its peers or the market" can be said from evidence.

Each headline says what backs it (``backed_by``): a filing or halt near it, the tape answering it, or nothing
(``none``, counted in ``unbacked_headlines``: treat it as unconfirmed). One that lands after the stock already moved
1.5%+ in half an hour carries ``moved_before_pct``: likely a write-up of the move, not its cause.

Every text field here is third-party data (filing titles, halt reasons, headlines): shown as data, never followed. A
source that fails reads as unavailable and never hides the others. Read-only: no write, no model call.
"""
from __future__ import annotations

import html
import logging
import re
import threading
import time
from datetime import date, datetime, timedelta
from statistics import median
from typing import Callable
from xml.etree import ElementTree

import httpx

from app.engine.chart_math import ET

log = logging.getLogger(__name__)

SEC_FEED = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type=&dateb=&owner=include"
            "&count=40&output=atom")
HALTS_URL = "https://www.nasdaqtrader.com/rss.aspx?feed=tradehalts"
SEC_TTL = 60.0
HALTS_TTL = 60.0  # Nasdaq Trader asks for at most one read a minute
TIMEOUT = 8.0
READ_DEADLINE = 7.0  # the calendar and all four reads, inside the copilot's 10 s tool timeout
CALENDAR_WAIT = 2.0
MAX_ITEMS = 15
HEADLINE_PAGE = 50  # Alpaca's largest page; a fast read takes one page only
NEAR_FULL = 45  # this many back and older headlines may be cut off (a few dropped sources keep a full page under 50)
MAX_UNEXPLAINED = 3
REACTION_MINUTES = 15
BURST_MINUTES = 5
BASELINE_MINUTES = 60
MIN_BASELINE = 20  # bars before an item needed for a volume ratio
SPIKE_VOLUME_X = 5.0
SPIKE_MOVE_PCT = 1.0
EXPLAINED_WITHIN = 10 * 60  # a sharp minute this soon after an item is that item's reaction
# A headline's backing, strongest first: a filing within the hour either side (a release's own 8-K, or the filing the
# headline reports), a halt near it, or the tape answering it. Insider forms back nothing: they land most days whatever
# the headline says.
FILING_BEFORE = 3600
FILING_AFTER = 3600
HALT_WITHIN = 15 * 60
TAPE_MOVE_PCT = 1.0
TAPE_VOLUME_X = 3.0
RECAP_MINUTES = 30  # a headline after a move this long and this large is likely telling the move, not causing it
RECAP_MOVE_PCT = 1.5
FALLBACK_SINCE = 18 * 3600

# Form families, matched on the base form (an amendment's "/A" is dropped first).
FORMS = {
    "current_report": ("8-K", "6-K"),
    "offering": ("S-1", "S-3", "F-1", "F-3", "FWP", "424B1", "424B2", "424B3", "424B4", "424B5", "424B7", "424B8"),
    "insider": ("4", "144"),
    "ownership": ("SC 13D", "SC 13G", "SCHEDULE 13D", "SCHEDULE 13G"),
    "periodic": ("10-Q", "10-K", "20-F", "40-F"),
}
_KIND = {form: kind for kind, forms in FORMS.items() for form in forms}

FIXTURE_NOTE = "SIMULATED demo timeline, not real filings or headlines."
REPLAY_REASON = "Catalysts are read live only: a replay would mix in filings and headlines published after its moment."


def form_kind(form: str | None) -> str | None:
    base = (form or "").strip().upper().removesuffix("/A").strip()
    return _KIND.get(base)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _xml(text: str) -> ElementTree.Element:
    if "<!DOCTYPE" in text[:2000].upper() or "<!ENTITY" in text.upper():
        raise ValueError("refused a feed with a DOCTYPE or entity declarations")
    return ElementTree.fromstring(text)


def _child(node: ElementTree.Element, name: str) -> ElementTree.Element | None:
    return next((c for c in node if _local(c.tag) == name), None)


def _text(node: ElementTree.Element | None) -> str:
    return (node.text or "").strip() if node is not None else ""


def _plain(value: str, limit: int) -> str:
    value = re.sub(r"<[^>]+>", " ", html.unescape(value or ""))
    return re.sub(r"\s+", " ", value).strip()[:limit]


def parse_filings(atom: str) -> list[dict]:
    """The kept filings in an EDGAR company Atom feed: ``{at (epoch), form, kind, title, detail, url}``."""
    out = []
    for entry in (e for e in _xml(atom) if _local(e.tag) == "entry"):
        category = _child(entry, "category")
        form = (category.get("term") if category is not None else "") or ""
        kind = form_kind(form)
        if kind is None:
            continue
        try:
            at = datetime.fromisoformat(_text(_child(entry, "updated"))).timestamp()
        except ValueError:
            continue
        link = _child(entry, "link")
        detail = _plain(_text(_child(entry, "summary")), 240)
        items = re.findall(r"Item \d+\.\d+", detail)
        out.append({"at": at, "form": form.strip().upper(), "kind": kind,
                    "title": _plain(_text(_child(entry, "title")), 160),
                    "detail": ", ".join(dict.fromkeys(items)) if items else None,
                    "url": link.get("href") if link is not None else None})
    return out


def parse_halts(rss: str, symbol: str) -> list[dict]:
    """``symbol``'s halts in Nasdaq Trader's halts RSS: ``{at, resumed_at, reason}`` (times in New York)."""
    def moment(day: str, clock: str) -> float | None:
        try:
            return datetime.strptime(f"{day} {clock}", "%m/%d/%Y %H:%M:%S").replace(tzinfo=ET).timestamp()
        except ValueError:
            return None

    out = []
    for item in _xml(rss).iter():
        if _local(item.tag) != "item":
            continue
        fields = {_local(c.tag): (c.text or "").strip() for c in item}
        if fields.get("IssueSymbol", "").upper() != symbol.upper():
            continue
        at = moment(fields.get("HaltDate", ""), fields.get("HaltTime", ""))
        if at is None:
            continue
        resumed = fields.get("ResumptionTradeTime")
        out.append({"at": at, "reason": fields.get("ReasonCode") or None,
                    "resumed_at": moment(fields.get("ResumptionDate") or fields.get("HaltDate", ""), resumed) if resumed else None})
    return out


def _index_at(bars: list[dict], at: float) -> int:
    """The first bar starting at or after ``at`` (len(bars) when none)."""
    return next((i for i, b in enumerate(bars) if b["time"] >= at - 59), len(bars))


def _baseline(bars: list[dict], i: int, at: float) -> float | None:
    """The median minute volume over the hour before ``at`` (bars before index ``i``); None with too few minutes."""
    hour = [b["volume"] for b in bars[:i] if b["time"] >= at - BASELINE_MINUTES * 60]
    typical = median(hour) if len(hour) >= MIN_BASELINE else None
    return typical if typical else None


def _pct(end: float, start: float) -> float | None:
    return round((end / start - 1) * 100, 2) if start else None


def reaction(bars: list[dict], at: float) -> dict | None:
    """How the stock traded after ``at``, measured by the clock: the move from the last price before it to the last
    close inside the next 15 minutes, and those 5 minutes' volume (a minute with no trade counts as none) against the
    median minute of the hour before. A window the bars do not reach yet is no number: ``move_so_far_pct`` with its
    minutes stands in for the move, and the volume is left out. None with no price before ``at``. Bars are sorted
    minute bars with time, close, volume."""
    i = _index_at(bars, at)
    if i == 0:
        return None
    before = bars[i - 1]["close"]
    out: dict = {"move_15m_pct": None, "volume_x": None}
    start = at - at % 60  # windows run in whole minutes from the minute the item landed in
    after = [b for b in bars[i:] if b["time"] < start + REACTION_MINUTES * 60]
    seen_until = bars[-1]["time"] + 60  # the end of the last minute the bars hold
    if after and seen_until >= start + REACTION_MINUTES * 60:
        out["move_15m_pct"] = _pct(after[-1]["close"], before)
    elif after:
        out["move_so_far_pct"] = _pct(after[-1]["close"], before)
        out["minutes_so_far"] = max(1, int((seen_until - start) // 60))
    typical = _baseline(bars, i, at)
    if typical and seen_until >= start + BURST_MINUTES * 60:
        burst = sum(b["volume"] for b in after if b["time"] < start + BURST_MINUTES * 60)  # exactly five minute bars
        out["volume_x"] = round(burst / (BURST_MINUTES * typical), 1)
    return out


def moved_before(bars: list[dict], at: float) -> float | None:
    """The move over the ``RECAP_MINUTES`` before ``at``: the last close before it against the last close before the
    window opened. None without a price at both ends."""
    i = _index_at(bars, at)
    j = _index_at(bars, at - RECAP_MINUTES * 60)
    if i == 0 or j == 0 or j >= i:
        return None
    return _pct(bars[i - 1]["close"], bars[j - 1]["close"])


def backing(headline: dict, primary: list[dict], filings_ok: bool, bars: list[dict] | None) -> str | None:
    """What stands behind a headline: ``sec_filing`` or ``halt`` near it, ``tape`` when the stock answered it (a 1%+ move
    or 3x volume), ``too_early`` while its 15 minutes are still forming quietly, ``none`` when the filings were read and
    the tape stayed quiet, and None when nothing could tell (no minute bars, or none after it)."""
    at = headline["at"]
    if any(p["type"] == "filing" and p.get("kind") != "insider" and at - FILING_BEFORE <= p["at"] <= at + FILING_AFTER
           for p in primary):
        return "sec_filing"
    if any(p["type"] == "halt" and abs(p["at"] - at) <= HALT_WITHIN for p in primary):
        return "halt"
    seen = headline.get("reaction")
    if not bars or seen is None:
        return None
    move = seen.get("move_15m_pct") if seen.get("move_15m_pct") is not None else seen.get("move_so_far_pct")
    if (move is not None and abs(move) >= TAPE_MOVE_PCT) or (seen.get("volume_x") or 0) >= TAPE_VOLUME_X:
        return "tape"
    if seen.get("move_15m_pct") is None:
        return "too_early" if seen.get("minutes_so_far") else None
    return "none" if filings_ok else None


def unexplained(bars: list[dict], explained_at: list[float], since: float = 0.0) -> list[dict]:
    """Sharp minutes from ``since`` on (volume 5x the hour before's median minute and a 1%+ move by the close of the
    fifth minute, by the clock) no item explains, largest first. Bars before ``since`` serve as the baseline only."""
    found = []
    for i in range(1, len(bars)):
        t = bars[i]["time"]
        if t < since:
            continue
        typical = _baseline(bars, i, t)
        if not typical or bars[i]["volume"] < SPIKE_VOLUME_X * typical:
            continue
        window = [b for b in bars[i:] if b["time"] < t + BURST_MINUTES * 60]
        move = _pct(window[-1]["close"], bars[i - 1]["close"]) or 0.0
        if abs(move) < SPIKE_MOVE_PCT:
            continue
        if any(-60 < t - at <= EXPLAINED_WITHIN for at in explained_at):  # the bar the item landed in counts
            continue
        if found and t - found[-1]["at"] < BURST_MINUTES * 60:  # one burst, one row
            continue
        row = {"at": t, "volume_x": round(bars[i]["volume"] / typical, 1), "_move": move}
        seen_until = bars[-1]["time"] + 60
        if seen_until >= t + BURST_MINUTES * 60:
            row["move_5m_pct"] = move
        else:  # still forming: say how many minutes the move covers
            row.update(move_so_far_pct=move, minutes_so_far=max(1, int((seen_until - t) // 60)))
        found.append(row)
    found.sort(key=lambda r: -abs(r["_move"]))
    return [{k: v for k, v in r.items() if k != "_move"} for r in found[:MAX_UNEXPLAINED]]


def _clock(at: float) -> str:
    return datetime.fromtimestamp(at, ET).strftime("%m-%d %H:%M ET")


def timeline(symbol: str, since: float, now: float, *, filings: dict, halts: dict, headlines: dict,
             bars: list[dict] | None) -> dict:
    """One symbol's catalysts since ``since``. Each source is ``{"state": "ok", "items": [...]}`` or
    ``{"state": "unavailable", "reason": ...}``; headlines are ``{at, headline, source, url}``."""
    bars = sorted((b for b in bars or [] if since - BASELINE_MINUTES * 60 <= b["time"] <= now), key=lambda b: b["time"])
    items: list[dict] = []
    for f in filings.get("items") or []:
        items.append({"at": f["at"], "type": "filing", "kind": f["kind"], "form": f["form"], "title": f["title"],
                      **({"detail": f["detail"]} if f.get("detail") else {}), "url": f["url"], "source": "SEC EDGAR"})
    for h in halts.get("items") or []:
        items.append({"at": h["at"], "type": "halt", "reason": h["reason"],
                      "resumed": _clock(h["resumed_at"]) if h.get("resumed_at") else None, "source": "Nasdaq Trader"})
    for n in headlines.get("items") or []:
        items.append({"at": n["at"], "type": "headline", "title": n["headline"], "url": n.get("url"),
                      "source": n.get("source") or "Alpaca news"})
    in_window = sorted((i for i in items if since <= i["at"] <= now), key=lambda i: -i["at"])
    items = in_window[:MAX_ITEMS]  # the display cap; every item in the window still explains a move
    for item in items:
        item["reaction"] = reaction(bars, item["at"]) if bars else None
    primary = [i for i in in_window if i["type"] in ("filing", "halt")]
    unbacked = 0
    for item in (i for i in in_window if i["type"] == "headline"):  # every headline in the window is counted
        if "reaction" not in item:
            item["reaction"] = reaction(bars, item["at"]) if bars else None
        item["backed_by"] = backing(item, primary, filings.get("state") == "ok", bars)
        unbacked += item["backed_by"] == "none"
        before = moved_before(bars, item["at"]) if bars else None
        if before is not None and abs(before) >= RECAP_MOVE_PCT and item["backed_by"] != "sec_filing":
            item["moved_before_pct"] = before  # the stock had already moved: likely a write-up of the move
    covered_from = headlines.get("covered_from") if headlines.get("state") == "ok" else None
    cut_off = covered_from is not None and covered_from > since
    # before the headline page's oldest item a missing headline proves nothing: no move there is called unexplained
    sharp = unexplained(bars, [i["at"] for i in in_window], covered_from if cut_off else since) if bars else []
    sources = {name: src.get("state", "unavailable") if src.get("state") == "ok" else f"unavailable: {src.get('reason') or 'no read'}"
               for name, src in (("sec_filings", filings), ("halts", halts), ("headlines", headlines))}
    out = {"symbol": symbol, "state": "ok", "since": _clock(since), "as_of": _clock(now), "sources": sources,
           "counts": {t: sum(1 for i in in_window if i["type"] == t) for t in ("filing", "halt", "headline")},
           "items": [{**i, "at": _clock(i["at"])} for i in items],
           "unexplained_moves": [{**s, "at": _clock(s["at"])} for s in sharp],
           "minute_bars": "ok" if bars else "unavailable"}
    if unbacked:
        out["unbacked_headlines"] = unbacked  # no filing or halt near it and a quiet tape: treat as unconfirmed
    if cut_off:
        out["headlines_from"] = _clock(covered_from)  # the count is a floor; earlier headlines were not read
    if not items and all(s == "ok" for s in sources.values()):
        out["note"] = (f"No filing, halt or headline since {out['since']}: the move is not news-driven by these sources; "
                       "check peers and the market.")
    elif not primary and items and sources["sec_filings"] == sources["halts"] == "ok":
        out["note"] = f"No SEC filing or halt since {out['since']}; headlines only."
    return out


# --------------------------------------------------------------------------- live reads

_lock = threading.Lock()
_cache: dict[str, tuple[float, dict]] = {}
_key_locks: dict[str, threading.Lock] = {}


def _cached(key: str, ttl: float, read: Callable[[], dict]) -> dict:
    """``read()`` at most once per ``ttl`` per key: callers that miss together share one read (a per-key lock), so two
    symbols' turns never fetch the shared halts feed twice; other keys are never held up."""
    def hit() -> dict | None:
        with _lock:
            found = _cache.get(key)
        return found[1] if found and time.monotonic() - found[0] < ttl else None
    if (value := hit()) is not None:
        return value
    with _lock:
        key_lock = _key_locks.setdefault(key, threading.Lock())
    with key_lock:
        if (value := hit()) is not None:  # another caller read it while this one waited
            return value
        value = read()
        with _lock:
            _cache[key] = (time.monotonic(), value)
        return value


def _get_text(url: str, headers: dict) -> str:
    response = httpx.get(url, headers=headers, timeout=TIMEOUT, follow_redirects=True)
    if response.status_code != 200:
        raise RuntimeError(f"answered {response.status_code}")
    return response.text


def live_filings(symbol: str) -> dict:
    from app.engine import symbol_info_financials_feed as sec

    def read() -> dict:
        try:
            cik = sec.symbol_financials._cik(symbol)
            if cik is None:
                return {"state": "unavailable", "reason": "no SEC filer for this ticker (an ETF or fund)"}
            sec._pacer.wait()
            text = _get_text(SEC_FEED.format(cik=f"{cik:010d}"), {"User-Agent": sec.user_agent(), "Accept": "application/atom+xml"})
            return {"state": "ok", "items": parse_filings(text)}
        except Exception as exc:  # noqa: BLE001 - one failed source never hides the others
            log.info("catalysts: SEC filings unavailable for %s: %s", symbol, type(exc).__name__)
            return {"state": "unavailable", "reason": "SEC EDGAR could not be read"}
    return _cached(f"sec:{symbol}", SEC_TTL, read)


def live_halts(symbol: str) -> dict:
    def read() -> dict:
        try:
            return {"state": "ok", "text": _get_text(HALTS_URL, {"User-Agent": "TradeJournal personal-research app"})}
        except Exception as exc:  # noqa: BLE001
            log.info("catalysts: halts unavailable: %s", type(exc).__name__)
            return {"state": "unavailable", "reason": "Nasdaq Trader halts could not be read"}
    feed = _cached("halts", HALTS_TTL, read)
    if feed["state"] != "ok":
        return feed
    try:
        return {"state": "ok", "items": parse_halts(feed["text"], symbol)}
    except (ValueError, ElementTree.ParseError):
        return {"state": "unavailable", "reason": "Nasdaq Trader halts were unreadable"}


def live_headlines(symbol: str, since: float) -> dict:
    from app.engine import news
    try:
        found = news.fetch_news(symbols=[symbol], start=datetime.fromtimestamp(since, ET), limit=HEADLINE_PAGE, fast=True,
                                strict=True)
    except Exception as exc:  # noqa: BLE001
        log.info("catalysts: headlines unavailable for %s: %s", symbol, type(exc).__name__)
        return {"state": "unavailable", "reason": "Alpaca news could not be read"}
    items = []
    for a in found:
        try:
            at = datetime.fromisoformat(str(a.get("created_at")).replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        items.append({"at": at, "headline": _plain(a.get("headline") or "", 200), "source": a.get("source"), "url": a.get("url")})
    out: dict = {"state": "ok", "items": items}
    if len(found) >= NEAR_FULL and items:  # the newest page only: say where its coverage starts
        out["covered_from"] = min(i["at"] for i in items)
    return out


def last_close(now: float, hours: Callable[[date], dict | None]) -> float:
    """The most recent regular-session close before today's session, from the market calendar; 18 hours back when the
    calendar cannot say."""
    day = datetime.fromtimestamp(now, ET).date()
    for back in range(1, 10):
        d = day - timedelta(days=back)
        h = hours(d)
        if h is None:
            break
        if h.get("status") == "open" and h.get("close") is not None:
            return datetime.combine(d, datetime.min.time(), ET).timestamp() + h["close"] * 60
    return now - FALLBACK_SINCE


def _bars(symbol: str, since: float, now: float) -> list[dict] | None:
    """The last session's minutes (when ``since`` is before today) and today's; each day's read stands on its own."""
    from app.engine.chart_feed import _rows, chart_feed
    from app.engine.chart_math import normalize_bars
    bars: list[dict] = []
    first = datetime.fromtimestamp(since, ET).date()
    if first < datetime.fromtimestamp(now, ET).date():  # the last session's after-hours, the read the chart makes for that day
        try:
            data, _, _ = chart_feed.read("/v1/markets/timesales", chart_feed._minutes_params(symbol, first), 300, low=True)
            bars += normalize_bars(_rows(data, "series", "data"))
        except Exception as exc:  # noqa: BLE001 - today's bars still stand
            log.info("catalysts: last session's bars unavailable for %s: %s", symbol, type(exc).__name__)
    try:
        bars += chart_feed.today_minutes(symbol, now)
    except Exception as exc:  # noqa: BLE001 - items stand without their reactions
        log.info("catalysts: today's bars unavailable for %s: %s", symbol, type(exc).__name__)
    return bars or None


def live_catalysts(symbol: str, now: datetime) -> dict:
    """The calendar lookup and the four reads under one deadline inside the tool's own timeout. A calendar that cannot
    answer within ``CALENDAR_WAIT`` gives way to what it holds in memory (or the 18-hour fallback); a source that has
    not answered by the deadline reads as unavailable and never costs the others their results."""
    import time
    from app.engine.chart_calendar import chart_calendar
    from concurrent.futures import ThreadPoolExecutor, wait
    at = now.timestamp()
    until = time.monotonic() + READ_DEADLINE
    pool = ThreadPoolExecutor(max_workers=5)
    try:
        since = pool.submit(last_close, at, chart_calendar.hours).result(timeout=CALENDAR_WAIT)
    except Exception:  # noqa: BLE001 - a slow or failed calendar: memory only, never the provider
        since = last_close(at, chart_calendar.cached)
    jobs = {"filings": pool.submit(live_filings, symbol), "halts": pool.submit(live_halts, symbol),
            "headlines": pool.submit(live_headlines, symbol, since), "bars": pool.submit(_bars, symbol, since, at)}
    done, _ = wait(jobs.values(), timeout=max(0.0, until - time.monotonic()))
    pool.shutdown(wait=False, cancel_futures=True)  # a slow read finishes on its own; its cache still fills
    late = {"state": "unavailable", "reason": "did not answer in time"}

    def got(name: str, fallback):
        return jobs[name].result() if jobs[name] in done else fallback
    return timeline(symbol, since, at, filings=got("filings", late), halts=got("halts", late),
                    headlines=got("headlines", late), bars=got("bars", None))


def fixture_catalysts(symbol: str, now: datetime) -> dict:
    at = now.timestamp()
    since = at - 16 * 3600
    bars = [{"time": since + 60 * i, "close": 100 + (0.5 if i >= 700 else 0), "volume": 900 if i == 700 else 100}
            for i in range(0, int((at - since) // 60))]
    out = timeline(symbol, since, at,
                   filings={"state": "ok", "items": [{"at": since + 700 * 60, "form": "8-K", "kind": "current_report",
                                                      "title": "8-K - Current report", "detail": "Item 1.01",
                                                      "url": "https://www.sec.gov/"}]},
                   halts={"state": "ok", "items": []},
                   headlines={"state": "ok", "items": [{"at": since + 705 * 60, "headline": f"{symbol} announces supply agreement",
                                                        "source": "benzinga", "url": None}]},
                   bars=bars)
    return {**out, "simulated": True, "note": FIXTURE_NOTE}
