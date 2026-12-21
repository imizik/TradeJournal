"""Crowd tape (docs/copilot-lab.md § Crowd tape): what people are saying about the market right now, from free public
sources that answer live (seconds to a couple of minutes old), behind the desk Feed's own **Market › Crowd** pick.
Isaac asked on December 8, 2026 for a WSB-style live thread inside the app: free sources only, nothing delayed. Off
unless ``CROWD_TAPE_ENABLED=true``; while off nothing is read.

- **StockTwits** (``stocktwits``): its public streams API (no key): the trending stream, plus each held or planned
  symbol's stream (at most ``MAX_SYMBOL_STREAMS``, held first). Its own Bullish/Bearish tag is kept as the author set it.
- **/biz/** (``biz``): 4chan's official read-only JSON API: the live "/smg/" (Stock Market General) thread, its newest
  replies. Posts with slurs are dropped.
- **Bluesky** (``bluesky``): the own posts (no replies, no reposts) of a curated list of markets accounts
  (``BLUESKY_ACCOUNTS``), kept apart so a busy search never pushes them out, plus its public AppView search
  (``api.bsky.app``; ``public.api.bsky.app`` refuses search) for the cashtag of each held or planned symbol and $SPY. A post naming more than ``MAX_CASHTAGS`` cashtags
  (a bot's list) is dropped.
- **Telegram** (``telegram``): the public web preview (``t.me/s/<channel>``, no login) of each channel in
  ``CROWD_TELEGRAM_CHANNELS`` (comma-separated; ``financialjuice`` when unset).

Reddit is not here: since 2026 it refuses every unauthenticated read and approves no new API apps; the only free route
(the Arctic Shift archive) runs 10-30 minutes behind, which he ruled out. r/wallstreetbets buzz counts stay in Chatter.
X has no free route.

One pass every ``PASS_SECONDS``, from ``READ_FROM`` to ``READ_UNTIL`` New York, every day. A source that fails keeps
its last rows and is named under the pick. What is read is saved in ``backend/data/chatter/crowd.json`` (no table);
the Feed reads that file only. Third-party text is data shown as data: it never reaches a model's context, never
pings, never shows in Mine, All, the position card or a symbol's story.
"""

from __future__ import annotations

from datetime import datetime, time as dtime
import html
import logging
import os
import re

import httpx

from app.engine import chatter
from app.engine.chart_math import ET

log = logging.getLogger(__name__)

STATE = "crowd"
PASS_SECONDS = 60
READ_FROM = dtime(6, 0)
READ_UNTIL = dtime(23, 0)
KEEP_SECONDS = 6 * 3600  # rows older than this are not shown
STALE_SECONDS = 10 * 60
PER_SOURCE = 80  # rows kept per source per pass
MAX_FEED = 150
MAX_SYMBOL_STREAMS = 4
# Seconds between reads of a source; StockTwits' unauthenticated limit is about 200 calls an hour, and one pass is
# 1 + MAX_SYMBOL_STREAMS calls.
EVERY = {"stocktwits": 120}
MAX_BLUESKY_QUERIES = 4
MAX_CASHTAGS = 4
MAX_TEXT = 320
UA = "linux:tradejournal-crowd:v1 (personal use)"

SOURCES = ("stocktwits", "biz", "bluesky", "telegram")
NAMES = {"stocktwits": "StockTwits", "biz": "/biz/", "bluesky": "Bluesky", "telegram": "Telegram"}

BLUESKY = "https://api.bsky.app/xrpc/app.bsky.feed.searchPosts"
BLUESKY_AUTHOR = "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed"
# Markets people who post through the session (December 8, 2026): Isaac's picks first (index breadth, rates, AI/tech),
# then ones from Bluesky's own markets roundup. Override with CROWD_BLUESKY_ACCOUNTS (comma-separated handles).
BLUESKY_ACCOUNTS = (
    "michaelsantoli.bsky.social", "peark.es", "conorsen.bsky.social", "carlquintanilla.bsky.social",
    "unusualwhales.bsky.social", "fullcarry.net", "edwardnh.bsky.social", "downtownjoshbrown.bsky.social",
    "firstadopter.bsky.social", "josephpolitano.bsky.social", "jc-econ.bsky.social", "roryjohnston.bsky.social",
)
PER_ACCOUNT = 15
STOCKTWITS = "https://api.stocktwits.com/api/2/streams"
BIZ = "https://a.4cdn.org/biz"

_TAG = re.compile(r"<[^>]+>")
_QUOTELINK = re.compile(r">>\d+")
_CASHTAG = re.compile(r"\$([A-Z]{1,5})\b")
_WORD = re.compile(r"\b[A-Z]{2,5}\b")
# Dropped rather than shown: a short list of slurs that /biz/ (and sometimes WSB) is full of. Not a moderation system.
_SLURS = re.compile(r"(?i)\b(n[i1]gg?(?:er|a|ers|as|uh)s?|f[a4]gg?(?:ot|ots|y)?|tr[a4]nn(?:y|ies)|k[i1]kes?|ch[i1]nks?|"
                    r"sp[i1]cs?)\b")


def enabled() -> bool:
    return chatter._on("CROWD_TAPE_ENABLED")


def sources() -> tuple[str, ...]:
    """The sources read: ``CROWD_SOURCES`` (comma-separated: stocktwits, biz, bluesky, telegram), all when unset."""
    said = os.environ.get("CROWD_SOURCES", "").strip().lower()
    if not said:
        return SOURCES
    wanted = {s.strip() for s in said.split(",")}
    return tuple(s for s in SOURCES if s in wanted)


def bluesky_accounts() -> list[str]:
    said = os.environ.get("CROWD_BLUESKY_ACCOUNTS")
    handles = BLUESKY_ACCOUNTS if said is None else [h.strip().lstrip("@") for h in said.split(",")]
    return [h for h in handles if re.fullmatch(r"[A-Za-z0-9.-]{3,253}", h)]


def telegram_channels() -> list[str]:
    said = os.environ.get("CROWD_TELEGRAM_CHANNELS", "").strip() or "financialjuice"
    return [c.strip().lstrip("@") for c in said.split(",") if re.fullmatch(r"@?[A-Za-z0-9_]{4,64}", c.strip())]


# --------------------------------------------------------------------------- text

def clean(text: str | None) -> str:
    """Plain text: HTML tags and entities gone, 4chan quote links gone, whitespace folded."""
    words = _QUOTELINK.sub(" ", html.unescape(_TAG.sub(" ", str(text or ""))))
    return " ".join(words.split())


def tickers(text: str, known: frozenset[str]) -> list[str]:
    """Cashtags of any known symbol, then bare known symbols in capitals (``NVDA`` yes, ``ON``/``A`` only as $ON)."""
    found: list[str] = []
    for symbol in _CASHTAG.findall(text):
        if symbol in known and symbol not in found:
            found.append(symbol)
    for symbol in _WORD.findall(text):
        if len(symbol) >= 3 and symbol in known and symbol not in found:
            found.append(symbol)
    return found


def _row(source: str, key: str, at: float, text: str, known: frozenset[str], *, author: str | None = None,
         url: str | None = None, mood: str | None = None, symbols: list[str] | None = None, score: int | None = None):
    """One saved row; ``tags`` keeps every symbol the source tagged (known or not) so a ticker set to not followed is
    left out even when the app does not know it."""
    text = clean(text)
    if not text or _SLURS.search(text) or text in ("[deleted]", "[removed]"):
        return None
    found = list(dict.fromkeys([*(s for s in (symbols or []) if s in known), *tickers(text, known)]))
    tags = sorted({*(s for s in (symbols or []) if s), *_CASHTAG.findall(text.upper())})
    return {"source": source, "id": f"{source}:{key}", "at": int(at), "text": text[:MAX_TEXT * 2],
            "author": author or None, "url": url, "mood": mood, "symbols": found[:5], "tags": tags, "score": score}


# --------------------------------------------------------------------------- readers

def _get(client: httpx.Client, url: str, **params) -> dict:
    response = client.get(url, params=params or None, headers={"User-Agent": UA, "Accept": "application/json"},
                          follow_redirects=True)
    response.raise_for_status()
    body = response.json()
    if not isinstance(body, dict):
        raise ValueError("not an object")
    return body


def parse_bluesky(body: dict, known: frozenset[str]) -> list[dict]:
    """``app.bsky.feed.searchPosts`` posts; a post naming more than ``MAX_CASHTAGS`` cashtags (a bot's list) is dropped."""
    rows = []
    for post in body.get("posts") or []:
        if not isinstance(post, dict) or not isinstance(post.get("record"), dict):
            continue
        record, author = post["record"], post.get("author") if isinstance(post.get("author"), dict) else {}
        text = str(record.get("text") or "")
        if len(_CASHTAG.findall(text)) > MAX_CASHTAGS:
            continue
        try:
            at = datetime.fromisoformat(str(record.get("createdAt")).replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        uri, handle = str(post.get("uri") or ""), str(author.get("handle") or "")
        if not uri or not handle:
            continue
        url = f"https://bsky.app/profile/{handle}/post/{uri.rsplit('/', 1)[-1]}"
        likes = post.get("likeCount") if isinstance(post.get("likeCount"), int) else None
        row = _row("bluesky", uri.rsplit("/", 1)[-1], at, text, known, author=handle, url=url, score=likes)
        if row:
            rows.append(row)
    return rows


def parse_author_feed(body: dict, handle: str, known: frozenset[str]) -> list[dict]:
    """``app.bsky.feed.getAuthorFeed``: the account's own posts only (reposts of others left out)."""
    posts = [item["post"] for item in body.get("feed") or []
             if isinstance(item, dict) and isinstance(item.get("post"), dict) and not item.get("reason")
             and _dict(item["post"].get("author")).get("handle") == handle]
    return parse_bluesky({"posts": posts}, known)


def read_bluesky(client: httpx.Client, mine: list[str], known: frozenset[str]) -> dict:
    """The curated accounts' own posts (kept apart, so a busy cashtag search never pushes them out), then the cashtag
    searches."""
    curated: list[dict] = []
    for handle in bluesky_accounts():
        try:
            body = _get(client, BLUESKY_AUTHOR, actor=handle, filter="posts_no_replies", limit=PER_ACCOUNT)
            curated += parse_author_feed(body, handle, known)
        except Exception as error:  # noqa: BLE001 - one account failing leaves the rest
            log.info("Crowd Bluesky account unavailable (%s)", type(error).__name__)
    rows: list[dict] = []
    for symbol in [*mine[:MAX_BLUESKY_QUERIES - 1], "SPY"][:MAX_BLUESKY_QUERIES]:
        try:
            rows += parse_bluesky(_get(client, BLUESKY, q=f"${symbol}", sort="latest", limit=25), known)
        except Exception as error:  # noqa: BLE001 - one search failing leaves the rest
            log.info("Crowd Bluesky %s unavailable (%s)", symbol, type(error).__name__)
    unique: dict[str, dict] = {}
    for row in curated:
        unique.setdefault(row["id"], {**row, "curated": True})
    searched = [r for r in sorted(rows, key=lambda r: -r["at"]) if r["id"] not in unique][:PER_SOURCE]
    return {"rows": sorted([*unique.values(), *searched], key=lambda r: -r["at"])}


_TG_POST = re.compile(r'data-post="([A-Za-z0-9_]+)/(\d+)"')
# The message's own text (``js-message_text``), not a reply's quote of another (``js-message_reply_text``), which
# comes first in the markup.
_TG_TEXT = re.compile(r'<div class="[^"]*\bjs-message_text\b[^"]*"[^>]*>(.*?)</div>', re.S)
_TG_TIME = re.compile(r'<time[^>]*datetime="([^"]+)"')


def parse_telegram(page: str, known: frozenset[str]) -> list[dict]:
    """A public channel's web preview (``t.me/s/<channel>``): each message's text, time and link. No login."""
    rows = []
    marks = list(_TG_POST.finditer(page))
    for i, mark in enumerate(marks):
        chunk = page[mark.end(): marks[i + 1].start() if i + 1 < len(marks) else len(page)]
        text, when = _TG_TEXT.search(chunk), _TG_TIME.search(chunk)
        if not text or not when:
            continue
        try:
            at = datetime.fromisoformat(when.group(1)).timestamp()
        except ValueError:
            continue
        channel, number = mark.group(1), mark.group(2)
        row = _row("telegram", f"{channel}/{number}", at, text.group(1).replace("<br/>", " ").replace("<br>", " "), known,
                   author=channel, url=f"https://t.me/{channel}/{number}")
        if row:
            rows.append(row)
    return rows


def read_telegram(client: httpx.Client, known: frozenset[str]) -> dict:
    rows: list[dict] = []
    failed = 0
    channels = telegram_channels()
    for channel in channels:
        try:
            response = client.get(f"https://t.me/s/{channel}", headers={"User-Agent": UA}, follow_redirects=True)
            response.raise_for_status()
            rows += parse_telegram(response.text, known)
        except httpx.HTTPError as error:
            failed += 1
            log.info("Crowd Telegram %s unavailable (%s)", channel, type(error).__name__)
    if channels and failed == len(channels):
        raise httpx.HTTPError("every channel failed")
    return {"rows": sorted(rows, key=lambda r: -r["at"])[:PER_SOURCE]}


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def parse_stocktwits(body: dict, known: frozenset[str]) -> list[dict]:
    rows = []
    for m in body.get("messages") or []:
        if not isinstance(m, dict):
            continue
        try:
            at = datetime.fromisoformat(str(m.get("created_at")).replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        user = _dict(m.get("user"))
        name = str(user.get("username") or "") or None
        mid = str(m.get("id") or "")
        if not mid:
            continue
        mood = _dict(_dict(m.get("entities")).get("sentiment")).get("basic")
        tagged = m.get("symbols") if isinstance(m.get("symbols"), list) else []
        symbols = [str(s.get("symbol") or "").upper() for s in tagged if isinstance(s, dict)]
        url = f"https://stocktwits.com/{name}/message/{mid}" if name else None
        likes = _dict(m.get("likes")).get("total")
        row = _row("stocktwits", mid, at, m.get("body"), known, author=name, url=url,
                   mood=mood if mood in ("Bullish", "Bearish") else None, symbols=symbols,
                   score=likes if isinstance(likes, int) else None)
        if row:
            rows.append(row)
    return rows


def read_stocktwits(client: httpx.Client, mine: list[str], known: frozenset[str]) -> dict:
    rows = parse_stocktwits(_get(client, f"{STOCKTWITS}/trending.json"), known)
    for symbol in mine[:MAX_SYMBOL_STREAMS]:
        try:
            rows += parse_stocktwits(_get(client, f"{STOCKTWITS}/symbol/{symbol}.json"), known)
        except Exception as error:  # noqa: BLE001 - one symbol failing leaves the rest
            log.info("Crowd StockTwits %s unavailable (%s)", symbol, type(error).__name__)
    unique: dict[str, dict] = {}
    for row in rows:
        unique.setdefault(row["id"], row)  # the trending copy first; a symbol stream's copy can lack the tag
    return {"rows": sorted(unique.values(), key=lambda r: -r["at"])[:PER_SOURCE * 2]}


def read_biz(client: httpx.Client, known: frozenset[str]) -> dict:
    catalog = client.get(f"{BIZ}/catalog.json", headers={"User-Agent": UA}, follow_redirects=True)
    catalog.raise_for_status()
    best = None
    for page in catalog.json() or []:
        for t in (page.get("threads") or []) if isinstance(page, dict) else []:
            if not isinstance(t, dict):
                continue
            sub = str(t.get("sub") or "").lower()
            if "/smg/" in sub and (best is None or (t.get("last_modified") or 0) > (best.get("last_modified") or 0)):
                best = t
    if best is None:
        return {"rows": [], "thread": None}
    no = best.get("no")
    thread = client.get(f"{BIZ}/thread/{no}.json", headers={"User-Agent": UA}, follow_redirects=True)
    thread.raise_for_status()
    rows = []
    for p in (thread.json().get("posts") or [])[1:]:  # the opening post is the thread's link list, not a reaction
        if not isinstance(p, dict) or not isinstance(p.get("time"), (int, float)):
            continue
        row = _row("biz", str(p.get("no")), p["time"], p.get("com"), known,
                   url=f"https://boards.4chan.org/biz/thread/{no}#p{p.get('no')}")
        if row and len(row["text"]) >= 8:
            rows.append(row)
    return {"rows": sorted(rows, key=lambda r: -r["at"])[:PER_SOURCE], "thread": {"id": str(no), "title": "/smg/"}}


# --------------------------------------------------------------------------- the pass

def due(now: float, root=None) -> bool:
    local = datetime.fromtimestamp(now, ET).time()
    if not READ_FROM <= local < READ_UNTIL:
        return False
    state = chatter.load(STATE, root)
    return now - (state.get("tried_at") or 0) >= PASS_SECONDS


def read(client: httpx.Client, mine: set[str], held: set[str], known: frozenset[str], now: float, root=None) -> dict:
    """One pass over each source; a source that fails keeps its last rows and its error type."""
    state = chatter.load(STATE, root)
    out = {"tried_at": now, "sources": dict(state.get("sources") or {})}
    order = sorted(mine, key=lambda s: (s not in held, s))
    for name in sources():
        prior = out["sources"].get(name) or {}
        last = max(prior.get("ok_at") or 0, prior.get("error_at") or 0)
        if now - last < EVERY.get(name, PASS_SECONDS) - 5:
            continue  # this source is read less often
        try:
            if name == "stocktwits":
                got = read_stocktwits(client, order, known)
            elif name == "biz":
                got = read_biz(client, known)
            elif name == "bluesky":
                got = read_bluesky(client, order, known)
            else:
                got = read_telegram(client, known)
            out["sources"][name] = {**got, "ok_at": now, "error": None}
        except Exception as error:  # noqa: BLE001 - one source failing leaves the others
            kind = type(error).__name__
            log.warning("Crowd %s read unavailable (%s)", name, kind)
            out["sources"][name] = {**prior, "error": kind, "error_at": now}
    chatter.save(STATE, out, root)
    return out


def run(engine, now: float, client_factory=None, root=None) -> None:
    """Called from the chatter loop each minute: one pass when due."""
    if not enabled() or not due(now, root):
        return
    from app.engine import macro_news
    found = macro_news.book(engine)
    mine, blocked = found if found is not None else (set(), set())
    held = set()
    if found is not None:
        try:
            from sqlmodel import Session
            from app.engine import desk_feed
            with Session(engine) as db:
                held = set(desk_feed._book(db)["held"])
        except Exception:  # noqa: BLE001 - order by name only
            held = set()
    known = chatter._known(engine)
    factory = client_factory or (lambda: httpx.Client(timeout=chatter.TIMEOUT, follow_redirects=True))
    with factory() as client:
        read(client, mine - blocked, held, known, now, root)


# --------------------------------------------------------------------------- the Feed's view

def view(mine: set[str], blocked: set[str], now: float, root=None) -> dict:
    """What Market › Crowd shows: each source's state (``on``, ``stale``, ``unavailable``) and
    the rows (Feed items marked ``chatter``) newest first, with ``source`` the outlet name, ``symbols`` the known tickers
    named, ``mood`` StockTwits' own tag and ``mine`` when a row names a symbol he holds or plans. Saved file only."""
    from app.engine.desk_feed import _item, _trim
    if not enabled():
        return off("not set up")
    state = chatter.load(STATE, root)
    names = "|".join(re.escape(s) for s in sorted(blocked))
    # $nvda in any case; a bare name only in capitals ("ON" the ticker, not "on")
    named = re.compile(rf"(?i:\$(?:{names}))\b|\b(?:{names})\b") if blocked else None
    states, items = {}, []
    for name in sources():
        got = (state.get("sources") or {}).get(name) or {}
        ok_at = got.get("ok_at") or 0
        if (got.get("error_at") or 0) > ok_at:
            states[NAMES[name]] = "unavailable"
        elif not ok_at:
            states[NAMES[name]] = "on"
        else:
            states[NAMES[name]] = "stale" if now - ok_at >= STALE_SECONDS else "on"
        for row in got.get("rows") or []:
            if (row["at"] < now - KEEP_SECONDS or set(row["symbols"]) & blocked or set(row.get("tags") or ()) & blocked
                    or (named and named.search(row["text"]))):
                continue
            symbol = next((s for s in row["symbols"] if s in mine), None) or (row["symbols"][0] if row["symbols"] else None)
            detail = " · ".join(p for p in (row.get("mood"), f"@{row['author']}" if row.get("author") else None) if p)
            items.append(_item(NAMES[name], row["id"], row["at"], _trim(row["text"], MAX_TEXT), symbol=symbol,
                               detail=detail or None, href=None, publisher=NAMES[name], url=row.get("url"), plan=None,
                               upcoming=False, chatter=True, crowd=name, mood=row.get("mood"),
                               symbols=row["symbols"], mine=bool(set(row["symbols"]) & mine)))
    seen, unique = set(), []
    for item in sorted(items, key=lambda i: -i["at"]):
        if item["id"] not in seen:
            seen.add(item["id"])
            unique.append(item)
    return {"state": "on", "sources": states, "items": unique[:MAX_FEED]}


def off(reason: str = "unavailable") -> dict:
    return {"state": reason if enabled() else "not set up", "sources": {}, "items": []}
