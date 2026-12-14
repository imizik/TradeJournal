"""Crowd tape (docs/copilot-lab.md § Crowd tape): StockTwits, /biz/ /smg/, Bluesky and Telegram channel previews for the
desk Feed's Market › Crowd pick. Invented posts only; no source is ever called: HTTP goes through ``httpx.MockTransport``."""

from datetime import UTC, date, datetime

import httpx
import pytest
from sqlmodel import Session

from app.engine import chatter, crowd
from app.models import DayJournalEntry
from tests.test_browser_access import boundary, signin  # noqa: F401  (the shared access fixture)
from tests.test_copilot_desk import desk  # noqa: F401  (the desk app over the shared fixtures)
from tests.test_copilot_desk_feed import read, reads  # noqa: F401  (feed fixtures)
from tests.test_copilot_plans import T0, engine, quotes  # noqa: F401  (fixtures)
from tests.test_today import buy, clock, marks  # noqa: F401  (fixtures)

NOW = datetime(2026, 12, 8, 15, 0, tzinfo=UTC).timestamp()  # 10:00 New York, a Tuesday
KNOWN = frozenset({"NVDA", "SPY", "NBIS", "ON", "MU"})


@pytest.fixture
def flags(monkeypatch, tmp_path):
    for name in ("CHATTER_WSB_SOURCE", "CHATTER_NYT_ENABLED", "MACRO_NEWS_ENABLED", "CROWD_TAPE_ENABLED",
                 "CROWD_SOURCES", "CROWD_TELEGRAM_CHANNELS", "TJ_DOT_TRIAL_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CROWD_BLUESKY_ACCOUNTS", "")  # no curated accounts unless a test names some
    monkeypatch.setattr(chatter, "ROOT", tmp_path)

    def on(sources: str | None = None):
        monkeypatch.setenv("CROWD_TAPE_ENABLED", "true")
        if sources is not None:
            monkeypatch.setenv("CROWD_SOURCES", sources)
    return on


def iso(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


BSKY = {"posts": [
    {"uri": "at://did:plc:x/app.bsky.feed.post/3kaa", "author": {"handle": "macro.bsky.social"}, "likeCount": 4,
     "record": {"text": "$SPY ripping into CPI, ON the moon", "createdAt": iso(NOW - 45)}},
    {"uri": "at://did:plc:y/app.bsky.feed.post/3kbb", "author": {"handle": "bot.bsky.social"},
     "record": {"text": "$SPY $QQQ $NVDA $AAPL $MSFT $TSLA alerts", "createdAt": iso(NOW - 40)}},
]}
TELEGRAM = """<div class="tgme_widget_message_wrap"><div class="tgme_widget_message js-widget_message" data-post="financialjuice/901">
<div class="tgme_widget_message_text js-message_text" dir="auto"><b>US CPI</b> 2.9% vs 3.0% exp<br/>$SPY bid</div>
<a class="tgme_widget_message_date" href="https://t.me/financialjuice/901"><time datetime="2026-12-08T14:59:40+00:00" class="time">14:59</time></a>
</div></div><div class="tgme_widget_message js-widget_message" data-post="financialjuice/902"><div class="tgme_widget_message_photo"></div>
<time datetime="2026-12-08T14:59:50+00:00"></time></div>"""
TRENDING = {"messages": [{"id": 101, "body": "$NVDA breaking out", "created_at": iso(NOW - 120),
                          "user": {"username": "bull1"}, "entities": {"sentiment": {"basic": "Bullish"}},
                          "symbols": [{"symbol": "NVDA"}], "likes": {"total": 3}}]}
NBIS_STREAM = {"messages": [{"id": 202, "body": "dumping this", "created_at": iso(NOW - 60), "user": {"username": "bear1"},
                             "entities": {"sentiment": {"basic": "Bearish"}}, "symbols": [{"symbol": "NBIS"}]},
                            {"id": 101, "body": "$NVDA breaking out", "created_at": iso(NOW - 120),
                             "user": {"username": "bull1"}, "entities": {"sentiment": None}, "symbols": []}]}
CATALOG = [{"page": 1, "threads": [{"no": 1, "sub": "/bant/", "last_modified": NOW},
                                   {"no": 77, "sub": "/smg/ - Stock Market General", "last_modified": NOW - 30}]}]
BIZ_THREAD = {"posts": [{"no": 77, "time": NOW - 9000, "com": "Thread links"},
                        {"no": 78, "time": NOW - 90, "com": "<a href=\"#p77\" class=\"quotelink\">&gt;&gt;77</a><br>MU to 200 tomorrow"},
                        {"no": 79, "time": NOW - 80, "com": "ok"},
                        {"no": 80, "time": NOW - 70, "com": "shut up faggot"}]}


def transport(calls: list[str], fail: set[str] = frozenset()):
    def handle(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        if any(f in url for f in fail):
            return httpx.Response(503)
        if "searchPosts" in url:
            return httpx.Response(200, json=BSKY if "SPY" in url else {"posts": []})
        if "t.me/s/" in url:
            return httpx.Response(200, text=TELEGRAM)
        if "trending.json" in url:
            return httpx.Response(200, json=TRENDING)
        if "symbol/NBIS" in url:
            return httpx.Response(200, json=NBIS_STREAM)
        if "symbol/" in url:
            return httpx.Response(200, json={"messages": []})
        if "catalog.json" in url:
            return httpx.Response(200, json=CATALOG)
        if "thread/77.json" in url:
            return httpx.Response(200, json=BIZ_THREAD)
        return httpx.Response(404)
    return httpx.MockTransport(handle)


def test_telegram_channels_are_checked_names(flags):
    assert crowd.telegram_channels() == ["financialjuice"]


def test_tickers_take_cashtags_and_long_bare_symbols_only():
    assert crowd.tickers("$ON and NVDA, not ON or MU alone", KNOWN) == ["ON", "NVDA"]
    assert crowd.clean("<b>hi</b>&gt;&gt;12 &amp; <br>there") == "hi & there"


def test_one_pass_reads_each_source_and_the_view_merges_them_newest_first(flags, tmp_path):
    flags()
    calls: list[str] = []
    with httpx.Client(transport=transport(calls)) as client:
        crowd.read(client, {"NBIS", "MU"}, {"NBIS"}, KNOWN, NOW, tmp_path)
    # held NBIS's stream before planned MU's; the /smg/ thread, not /bant/; Bluesky per symbol and $SPY
    assert any("thread/77.json" in c for c in calls) and any("t.me/s/financialjuice" in c for c in calls)
    assert [c for c in calls if "symbol/" in c][0].endswith("NBIS.json")
    assert [c.split("q=")[1].split("&")[0] for c in calls if "searchPosts" in c] == ["%24NBIS", "%24MU", "%24SPY"]
    body = crowd.view({"NBIS"}, set(), NOW, tmp_path)
    assert body["sources"] == {"StockTwits": "on", "/biz/": "on", "Bluesky": "on", "Telegram": "on"}
    texts = [(i["source"], i["text"]) for i in body["items"]]
    assert texts == [("Telegram", "US CPI 2.9% vs 3.0% exp $SPY bid"), ("Bluesky", "$SPY ripping into CPI, ON the moon"),
                     ("StockTwits", "dumping this"), ("/biz/", "MU to 200 tomorrow"), ("StockTwits", "$NVDA breaking out")]
    nbis, nvda = body["items"][2], body["items"][4]
    assert nbis["mine"] and nbis["mood"] == "Bearish" and nbis["detail"] == "Bearish · @bear1" and nbis["chatter"]
    assert not nvda["mine"] and nvda["symbols"] == ["NVDA"] and nvda["mood"] == "Bullish"
    sky = body["items"][1]
    assert sky["symbols"] == ["SPY"] and sky["url"] == "https://bsky.app/profile/macro.bsky.social/post/3kaa"  # bare ON is a word
    assert body["items"][0]["url"] == "https://t.me/financialjuice/901"


def test_odd_shapes_are_skipped_never_fail_the_source():
    odd = {"messages": [{"id": 1, "body": "x $NVDA", "created_at": iso(NOW), "entities": {"sentiment": "Bullish"},
                         "symbols": 5, "likes": [], "user": "nobody"}, "junk", {"id": 2, "created_at": "soon"}]}
    rows = crowd.parse_stocktwits(odd, KNOWN)
    assert [(r["text"], r["mood"], r["author"], r["symbols"]) for r in rows] == [("x $NVDA", None, None, ["NVDA"])]
    reply = ('<div data-post="ch/5"><div class="tgme_widget_message_text js-message_reply_text">quoted</div>'
             '<div class="tgme_widget_message_text js-message_text" dir="auto">the reply</div>'
             '<time datetime="2026-12-08T15:00:00+00:00"></time></div>')
    assert [r["text"] for r in crowd.parse_telegram(reply, KNOWN)] == ["the reply"]


def test_stocktwits_is_read_every_other_minute(flags, tmp_path):
    flags("stocktwits")
    calls: list[str] = []
    with httpx.Client(transport=transport(calls)) as client:
        crowd.read(client, set(), set(), KNOWN, NOW, tmp_path)
        crowd.read(client, set(), set(), KNOWN, NOW + 60, tmp_path)
        crowd.read(client, set(), set(), KNOWN, NOW + 120, tmp_path)
    assert len([c for c in calls if "trending" in c]) == 2


def test_a_ticker_not_followed_stays_out_even_unknown_or_lowercase(flags, tmp_path):
    flags()
    rows = [crowd._row("stocktwits", "1", NOW - 60, "moon soon", KNOWN, symbols=["ZZZQ"]),
            crowd._row("bluesky", "2", NOW - 50, "$nvda dumping", KNOWN),
            crowd._row("bluesky", "3", NOW - 40, "turn it on now", KNOWN)]
    chatter.save(crowd.STATE, {"sources": {"stocktwits": {"ok_at": NOW, "rows": rows[:1]},
                                           "bluesky": {"ok_at": NOW, "rows": rows[1:]}}}, tmp_path)
    shown = crowd.view(set(), {"ZZZQ", "NVDA", "ON"}, NOW, tmp_path)["items"]
    assert [i["text"] for i in shown] == ["turn it on now"]


AUTHOR = {"feed": [
    {"post": {"uri": "at://did:plc:s/app.bsky.feed.post/3ms1", "author": {"handle": "michaelsantoli.bsky.social"},
              "record": {"text": "Breadth is narrowing under the index", "createdAt": iso(NOW - 3 * 3600)}}},
    {"post": {"uri": "at://did:plc:o/app.bsky.feed.post/3mo1", "author": {"handle": "someone.else"},
              "record": {"text": "a repost", "createdAt": iso(NOW - 60)}}, "reason": {"$type": "repost"}},
]}


def test_curated_accounts_own_posts_stay_even_when_search_is_busy(flags, monkeypatch, tmp_path):
    flags("bluesky")
    monkeypatch.setenv("CROWD_BLUESKY_ACCOUNTS", "@michaelsantoli.bsky.social, bad handle!")
    assert crowd.bluesky_accounts() == ["michaelsantoli.bsky.social"]
    busy = {"posts": [{"uri": f"at://d/app.bsky.feed.post/{n}", "author": {"handle": "h.bsky.social"},
                       "record": {"text": f"$SPY {n}", "createdAt": iso(NOW - n)}} for n in range(200)]}

    def handle(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "getAuthorFeed" in url:
            assert "actor=michaelsantoli.bsky.social" in url and "posts_no_replies" in url
            return httpx.Response(200, json=AUTHOR)
        return httpx.Response(200, json=busy)
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        crowd.read(client, set(), set(), KNOWN, NOW, tmp_path)
    rows = chatter.load(crowd.STATE, tmp_path)["sources"]["bluesky"]["rows"]
    assert [r["text"] for r in rows if r.get("curated")] == ["Breadth is narrowing under the index"]  # repost left out
    assert len(rows) == crowd.PER_SOURCE + 1


def test_a_failing_source_keeps_its_last_rows_and_is_named(flags, tmp_path):
    flags()
    with httpx.Client(transport=transport([])) as client:
        crowd.read(client, set(), set(), KNOWN, NOW, tmp_path)
    with httpx.Client(transport=transport([], fail={"4cdn"})) as client:
        crowd.read(client, set(), set(), KNOWN, NOW + 300, tmp_path)
    body = crowd.view(set(), set(), NOW + 300, tmp_path)
    assert body["sources"]["/biz/"] == "unavailable" and body["sources"]["StockTwits"] == "on"
    assert any(i["source"] == "/biz/" for i in body["items"])


def test_hidden_symbols_old_rows_and_unchosen_sources_stay_out(flags, tmp_path):
    flags("biz,telegram")
    calls: list[str] = []
    with httpx.Client(transport=transport(calls)) as client:
        crowd.read(client, {"NBIS"}, set(), KNOWN, NOW, tmp_path)
    assert not any("stocktwits" in c for c in calls)
    body = crowd.view(set(), {"NVDA"}, NOW, tmp_path)
    assert all("NVDA" not in i["text"] for i in body["items"]) and set(body["sources"]) == {"/biz/", "Telegram"}
    assert not any("bsky" in c for c in calls)
    assert crowd.view(set(), set(), NOW + 7 * 3600, tmp_path)["items"] == []


def test_due_waits_between_passes_and_sleeps_at_night(flags, tmp_path):
    flags()
    assert crowd.due(NOW, tmp_path)
    chatter.save(crowd.STATE, {"tried_at": NOW}, tmp_path)
    assert not crowd.due(NOW + 30, tmp_path) and crowd.due(NOW + 61, tmp_path)
    night = datetime(2026, 12, 9, 5, 0, tzinfo=UTC).timestamp()  # 00:00 New York
    assert not crowd.due(night, tmp_path)


def test_switch_off_nothing_is_read_and_the_feed_says_not_set_up(desk, reads, flags):  # noqa: F811
    assert not crowd.enabled()
    assert read(desk)["crowd"] == {"state": "not set up", "sources": {}, "items": []}


def test_the_feed_carries_crowd_apart_from_its_items(desk, engine, reads, flags, clock):  # noqa: F811
    flags()
    now = clock["t"]
    rows = [crowd._row("stocktwits", "1", now - 60, "$NBIS ripping", KNOWN, author="a"),
            crowd._row("stocktwits", "2", now - 30, "$NVDA fading", KNOWN, author="b")]
    chatter.save(crowd.STATE, {"tried_at": now, "sources": {"stocktwits": {"ok_at": now, "rows": rows}}})
    with Session(engine) as db:
        db.add(DayJournalEntry(operation_id="f1", day=date(2026, 10, 21), kind="follow", symbol="NBIS", text="Not following",
                               created_at=T0))
        db.commit()
    body = read(desk)
    assert all(i["source"] not in ("StockTwits", "WSB", "/biz/") for i in body["items"])
    assert [i["text"] for i in body["crowd"]["items"]] == ["$NVDA fading"]
