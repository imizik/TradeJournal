"""Macro news (docs/copilot-lab.md § Macro news): the curated market and macro wire for the desk Feed's Market › Macro
pick and its optional twice-a-day digest. Invented headlines only; no feed, the NYT, Anthropic or the phone is ever
called: HTTP goes through ``httpx.MockTransport`` and the digest's model and send are stand-ins."""

from datetime import UTC, date, datetime
from email.utils import formatdate

import httpx
import pytest
from sqlmodel import Session, select

from app.engine import chatter, macro_news
from app.engine.chart_math import ET
from app.models import DayJournalEntry, PhonePing
from tests.test_browser_access import boundary, signin  # noqa: F401  (the shared access fixture)
from tests.test_chatter import Calendar, boom
from tests.test_copilot_desk import desk  # noqa: F401  (the desk app over the shared fixtures)
from tests.test_copilot_desk_feed import read, reads  # noqa: F401  (feed fixtures)
from tests.test_copilot_plans import T0, engine, quotes  # noqa: F401  (fixtures)
from tests.test_today import buy, clock, marks  # noqa: F401  (fixtures)

NOW = datetime(2026, 11, 11, 13, 20, tzinfo=UTC).timestamp()  # 08:20 New York, a Wednesday: the morning slot is open


@pytest.fixture
def flags(monkeypatch, tmp_path):
    for name in ("CHATTER_WSB_SOURCE", "CHATTER_NYT_ENABLED", "NYT_API_KEY", "TJ_DOT_TRIAL_ENABLED",
                 "MACRO_NEWS_ENABLED", "MACRO_DIGEST_PINGS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(chatter, "ROOT", tmp_path)

    def on(news=True, pings=False):
        if news:
            monkeypatch.setenv("MACRO_NEWS_ENABLED", "true")
        if pings:
            monkeypatch.setenv("MACRO_DIGEST_PINGS", "true")
    return on


def rss(*items: tuple[str, str, float, str | None]) -> str:
    """An RSS document; each item (headline, link, epoch, Google News source or None)."""
    body = "".join(
        f"<item><title>{t}</title><link>{u}</link><pubDate>{formatdate(at, usegmt=True)}</pubDate>"
        + (f'<source url="https://example.com">{s}</source>' if s else "")
        + "<description>&lt;p&gt;Summary of the story.&lt;/p&gt;</description></item>"
        for t, u, at, s in items)
    return f'<?xml version="1.0"?><rss version="2.0"><channel>{body}</channel></rss>'


def story(n: int, title: str, *, at: float = NOW - 3600, symbols=(), score: float = 5.0) -> dict:
    return {"id": f"s{n}", "title": title, "summary": "", "url": f"https://news.example/{n}", "outlet": "WSJ",
            "outlets": ["WSJ", "CNBC", "FT"], "urls": [f"https://news.example/{n}"], "at": at, "terms": [],
            "symbols": list(symbols), "score": score}


# --------------------------------------------------------------------------- reading, dedupe and score

def test_parse_keeps_https_items_takes_google_news_outlets_and_refuses_a_dtd():
    body = rss(("Fed holds rates steady - Reuters", "https://news.google.com/a", NOW, "Reuters"),
               ("No link", "http://insecure.example/b", NOW, "AP News"))
    rows = macro_news.parse(body, "Google News")
    assert [(r["title"], r["outlet"], r["weight"], r["summary"]) for r in rows] == [
        ("Fed holds rates steady", "Reuters", 1.3, "")]
    plain = macro_news.parse(rss(("Stocks slip", "https://cnbc.example/1", NOW, None)), "CNBC")
    assert plain[0]["summary"] == "Summary of the story." and plain[0]["outlet"] == "CNBC" and plain[0]["weight"] is None
    with pytest.raises(ValueError):
        macro_news.parse('<!DOCTYPE x [<!ENTITY a "b">]><rss/>', "CNBC")


def test_one_story_per_event_scored_by_coverage_macro_words_his_symbols_and_freshness():
    rows = [
        {"title": "Fed holds rates steady as inflation cools", "summary": "", "at": NOW - 1800, "url": "https://a/1",
         "outlet": "Reuters", "weight": 1.3},
        {"title": "Fed holds interest rates steady, signals cuts as inflation cools", "summary": "", "at": NOW - 900,
         "url": "https://a/2", "outlet": "WSJ", "weight": 1.2},
        {"title": "Fed holds rates steady as inflation cools", "summary": "", "at": NOW - 600, "url": "https://a/1",
         "outlet": "Reuters", "weight": 1.3},  # the same link twice is one item
        {"title": "NBIS jumps on a new cloud contract", "summary": "", "at": NOW - 600, "url": "https://a/3",
         "outlet": "Blog", "weight": 0.5},
        {"title": "Celebrity chef opens a restaurant", "summary": "", "at": NOW - 600, "url": "https://a/4",
         "outlet": "NYT", "weight": 1.2},
        {"title": "Old news about stocks", "summary": "", "at": NOW - 40 * 3600, "url": "https://a/5",
         "outlet": "CNBC", "weight": 1.0},  # past MAX_AGE_H: not read
    ]
    stories = macro_news.curate(rows, {"NBIS"}, NOW)
    assert [s["title"] for s in stories] == ["Fed holds rates steady as inflation cools",
                                             "NBIS jumps on a new cloud contract", "Celebrity chef opens a restaurant"]
    fed = stories[0]
    assert fed["outlets"] == ["Reuters", "WSJ"] and fed["urls"] == ["https://a/1", "https://a/2"]
    assert fed["terms"] == ["fed", "inflation"] and fed["at"] == NOW - 1800
    assert stories[1]["symbols"] == ["NBIS"]


def test_read_names_each_feed_that_failed_and_raises_only_when_all_did(flags):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.cnbc.com" and "100003114" in request.url.path:
            return httpx.Response(200, text=rss(("Stocks rally as yields fall", "https://cnbc.example/1", NOW - 600, None)))
        return httpx.Response(503)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        state = macro_news.read(client, set(), NOW)
    assert [s["title"] for s in state["stories"]] == ["Stocks rally as yields fall"]
    assert "cnbc-top" not in state["down"] and "nyt" in state["down"] and len(state["down"]) == len(macro_news.FEEDS)
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503))) as client, pytest.raises(ConnectionError):
        macro_news.read(client, set(), NOW)


def test_switch_off_nothing_is_read_and_the_feed_says_not_set_up(flags, tmp_path):
    assert not macro_news.enabled() and chatter.chatter_from_env(None) is None
    chatter.Chatter(None, Calendar(), clock=lambda: NOW, client_factory=boom).run_once()
    assert list(tmp_path.iterdir()) == []
    assert macro_news.view(set(), set(), NOW) == {"state": "not set up", "down": [], "items": []}


def test_the_reader_reads_the_wire_every_pass_on_the_chatter_loop(flags, monkeypatch):
    flags()
    monkeypatch.setattr(macro_news, "book", lambda _engine: ({"NBIS"}, set()))
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        return httpx.Response(200, text=rss(("NBIS signs a cloud deal", f"https://x.example/{len(calls)}", NOW - 60, None)))
    now = {"t": NOW}
    reader = chatter.Chatter(None, Calendar(), clock=lambda: now["t"],
                             client_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    reader.run_once()
    first = len(calls)
    assert first == len(macro_news.FEEDS) + 2  # every feed, and the NYT's two RSS feeds
    saved = chatter.load("macro")
    assert saved["ok_at"] == NOW and saved["stories"][0]["symbols"] == ["NBIS"]
    now["t"] = NOW + 600
    reader.run_once()  # not due yet
    assert len(calls) == first


# --------------------------------------------------------------------------- the Feed's view

def test_view_shows_fresh_stories_with_outlets_hides_unfollowed_and_marks_stale(flags):
    flags()
    chatter.save("macro", {"ok_at": NOW - 300, "down": ["ft-markets"], "stories": [
        story(1, "Fed holds rates steady"), story(2, "NBIS jumps on a cloud deal", symbols=["NBIS"]),
        story(3, "RKLB launch slips"), story(4, "Yesterday's story", at=NOW - 30 * 3600)]})
    chatter.save("macro_digest", {"slots": {"2026-11-11:am": {"at": NOW, "picks": [
        {"id": "s1", "why": "Rates path for the rest of the year.", "urls": ["https://news.example/1"]}]}}})
    view = macro_news.view({"NBIS"}, {"RKLB"}, NOW)
    assert view["state"] == "on" and view["down"] == ["ft-markets"]
    assert [(i["source"], i["symbol"], i["text"]) for i in view["items"]] == [
        ("Macro", None, "Fed holds rates steady"), ("Macro", "NBIS", "NBIS jumps on a cloud deal")]
    assert view["items"][0]["detail"] == "WSJ, CNBC +1 · Rates path for the rest of the year."
    assert all(i["chatter"] and i["plan"] is None and not i["mine"] and i["publisher"] == "WSJ" for i in view["items"])
    assert macro_news.view(set(), set(), NOW + 3600)["state"] == "stale"


def test_the_feed_carries_macro_apart_from_its_items(desk, engine, reads, flags, clock):  # noqa: F811
    flags()
    now = clock["t"]
    chatter.save("macro", {"ok_at": now, "down": [], "stories": [story(1, "Fed holds rates steady", at=now - 60),
                                                                  story(2, "NBIS jumps", at=now - 60, symbols=["NBIS"])]})
    with Session(engine) as db:
        db.add(DayJournalEntry(operation_id="f1", day=date(2026, 10, 21), kind="follow", symbol="NBIS", text="Not following",
                               created_at=T0))
        db.commit()
    body = read(desk)
    assert all(i["source"] != "Macro" for i in body["items"])
    assert [i["text"] for i in body["macro"]["items"]] == ["Fed holds rates steady"]


def test_flags_off_the_feed_names_macro_not_set_up(desk, reads, flags):  # noqa: F811
    assert read(desk)["macro"] == {"state": "not set up", "down": [], "items": []}


# --------------------------------------------------------------------------- the digest

def test_clean_picks_keeps_valid_numbers_once_and_trims_the_why():
    stories = [story(n, f"Story {n}") for n in range(1, 4)]
    picks = macro_news.clean_picks({"picks": [{"n": 2, "why": "x" * 300}, {"n": 2, "why": "again"}, {"n": 9, "why": "no"},
                                              {"n": "1", "why": " Rates\nmatter "}, {"why": "no number"}]}, stories)
    assert [(p["story"]["id"], len(p["why"])) for p in picks] == [("s2", macro_news.WHY_CHARS), ("s1", 12)]
    assert picks[1]["why"] == "Rates matter"


def digest_setup(flags, stories=None, at=NOW):
    flags(pings=True)
    chatter.save("macro", {"ok_at": at - 120, "down": [], "stories": stories or [
        story(1, "Fed holds rates steady"), story(2, "NBIS jumps", symbols=["NBIS"]), story(3, "RKLB slips", symbols=["RKLB"])]})


def test_digest_sends_the_models_picks_once_per_slot(flags, engine):  # noqa: F811
    digest_setup(flags)
    sent, asked = [], []

    def ask(stories, mine, moment):
        asked.append(([s["id"] for s in stories], mine, moment.strftime("%H:%M")))
        return [{"story": stories[1], "why": "His position."}, {"story": stories[0], "why": "Rates path."}]
    rich = []
    send = lambda title, text, **kw: (sent.append((title, text, kw["kind"], kw["buttons"])), rich.append((kw["rich"], kw["path"])))  # noqa: E731
    state = macro_news.digest(engine, Calendar(), NOW, mine={"NBIS"}, blocked={"RKLB"}, ask=ask, send=send)
    assert state == "sent"
    assert asked == [(["s1", "s2"], {"NBIS"}, "08:20")]  # the unfollowed ticker's story never reaches the model
    assert sent == [("Macro this morning",
                     "1. NBIS jumps (WSJ, CNBC +1)\n  His position.\n2. Fed holds rates steady (WSJ, CNBC +1)\n  Rates path.",
                     "macro_digest", (("1 👍", "mr:20261111a:1:u"), ("1 👎", "mr:20261111a:1:d"),
                                      ("2 👍", "mr:20261111a:2:u"), ("2 👎", "mr:20261111a:2:d")))]
    assert rich[0][1] == "/copilot-lab?feed=macro" and '<a href="https://' in rich[0][0] and ">NBIS jumps</a> (WSJ, CNBC +1)" in rich[0][0]
    with Session(engine) as db:
        row = db.exec(select(PhonePing)).one()
        assert (row.sender, row.source_id, row.decision) == ("macro_digest", "2026-11-11:am", "sent")
    assert macro_news.digest(engine, Calendar(), NOW + 60, ask=boom, send=boom) is None  # once per slot


def test_digest_falls_back_to_the_score_order_and_never_repeats_a_story_that_day(flags, engine):  # noqa: F811
    digest_setup(flags)
    sent = []
    send = lambda title, text, **kw: sent.append(title)  # noqa: E731

    def no_model(*_a):
        raise RuntimeError("no key")
    macro_news.digest(engine, Calendar(), NOW, ask=no_model, send=send)
    slots = chatter.load("macro_digest")["slots"]
    assert slots["2026-11-11:am"]["by"] == "score" and len(slots["2026-11-11:am"]["picks"]) == 3
    evening = datetime(2026, 11, 11, 16, 50, tzinfo=ET).timestamp()
    chatter.save("macro", {**chatter.load("macro"), "ok_at": evening - 60})
    assert macro_news.digest(engine, Calendar(), evening, ask=boom, send=send) == "skipped"  # all sent this morning
    assert chatter.load("macro_digest")["slots"]["2026-11-11:pm"]["error"].startswith("No new story")
    assert sent == ["Macro this morning"]


def test_the_evening_skips_a_morning_story_carried_by_another_outlet_under_new_links(flags, engine):  # noqa: F811
    digest_setup(flags, stories=[story(1, "Fed holds rates steady as inflation cools")])
    macro_news.digest(engine, Calendar(), NOW, ask=lambda s, m, t: [], send=lambda *a, **k: None)
    evening = datetime(2026, 11, 11, 16, 50, tzinfo=ET).timestamp()
    again = dict(story(9, "Fed holds interest rates steady as inflation cools"), urls=["https://other.example/9"])
    chatter.save("macro", {"ok_at": evening - 60, "down": [], "stories": [again, story(10, "Oil slips as OPEC weighs output")]})
    asked = []
    macro_news.digest(engine, Calendar(), evening, ask=lambda s, m, t: asked.extend(x["id"] for x in s) or [],
                      send=lambda *a, **k: None)
    assert asked == ["s10"]


def test_digest_skips_old_headlines_closed_days_and_a_send_that_failed_is_never_resent(flags, engine):  # noqa: F811
    digest_setup(flags, at=NOW - 3600)
    assert macro_news.digest(engine, Calendar(), NOW, ask=boom, send=boom) == "skipped"
    assert macro_news.digest(engine, Calendar(open_days=set()), NOW + 86400, ask=boom, send=boom) is None
    assert macro_news.digest(engine, Calendar(), NOW - 3 * 3600, ask=boom, send=boom) is None  # no slot open

    digest_setup(flags, at=NOW + 86400)

    def broken(*_a, **_k):
        raise ConnectionError("cut off")
    tomorrow = NOW + 86400
    assert macro_news.digest(engine, Calendar(), tomorrow, ask=lambda s, m, t: [], send=broken) == "unknown"
    assert macro_news.digest(engine, Calendar(), tomorrow + 60, ask=boom, send=boom) is None


def test_the_digest_runs_from_the_reader_only_with_its_own_switch(flags, monkeypatch):
    flags()
    monkeypatch.setattr(macro_news, "book", lambda _engine: (set(), set()))
    chatter.save("macro", {"ok_at": NOW - 60, "down": [], "stories": [story(1, "Fed holds")]})
    ran = []
    monkeypatch.setattr(macro_news, "digest", lambda *a, **k: ran.append(1))
    reader = chatter.Chatter(None, Calendar(), clock=lambda: NOW, client_factory=boom)
    reader.run_once()
    assert ran == []
    monkeypatch.setenv("MACRO_DIGEST_PINGS", "true")
    reader.run_once()
    assert ran == [1]
    monkeypatch.setattr(macro_news, "book", lambda _engine: None)
    reader.run_once()  # not knowing what he does not follow: no digest
    assert ran == [1]


# --------------------------------------------------------------------------- the world and his ratings

def test_world_stories_are_offered_to_the_model_even_when_they_score_low(flags, engine):  # noqa: F811
    markets = [story(n, f"Market story number {n} about yields", score=50 - n) for n in range(1, 40)]
    world = dict(story(99, "Earthquake strikes coastal region", score=0.1), world=True)
    digest_setup(flags, stories=markets + [world])
    offered = []
    macro_news.digest(engine, Calendar(), NOW, ask=lambda s, m, t: offered.extend(x["id"] for x in s) or [],
                      send=lambda *a, **k: None)
    assert len(offered) == macro_news.MODEL_STORIES - macro_news.MODEL_WORLD + 1 and offered[-1] == "s99"


def test_a_rating_tap_is_saved_on_the_story_and_moves_the_wire_toward_his_taste(flags, engine):  # noqa: F811
    liked = dict(story(1, "Fed holds rates steady"), terms=["fed"], outlets=["WSJ"])
    disliked = dict(story(2, "Bitcoin jumps again"), terms=["bitcoin"], outlets=["Yahoo Finance"])
    digest_setup(flags, stories=[liked, disliked])
    macro_news.digest(engine, Calendar(), NOW, ask=lambda s, m, t: [{"story": s[0], "why": None}, {"story": s[1], "why": None}],
                      send=lambda *a, **k: None)
    toast, row = macro_news.rate("20261111a:1:u", NOW + 60)
    assert toast.startswith("Saved 👍 on 1") and row == (("✓ 1 👍", "mr:20261111a:1:u"), ("1 👎", "mr:20261111a:1:d"))
    macro_news.rate("20261111a:2:u", NOW + 61)
    macro_news.rate("20261111a:2:d", NOW + 62)  # a second tap replaces the first
    assert macro_news.rate("20261111a:9:u", NOW) == ("That digest is no longer here.", None)
    assert macro_news.rate("bogus:1:u", NOW)[1] is None
    bias = macro_news.learned(NOW + 120)
    assert bias == {"term:fed": 0.25, "term:bitcoin": -0.25}  # words only: an outlet is not blamed for its story
    assert macro_news.learned(NOW + 61 * 86400) == {}  # too old to count
    rows = [{"title": "Fed holds rates", "summary": "", "at": NOW - 60, "url": "https://a/1", "outlet": "WSJ", "weight": 1.0},
            {"title": "Bitcoin rallies hard", "summary": "", "at": NOW - 60, "url": "https://a/2", "outlet": "Yahoo Finance", "weight": 1.0}]
    plain = {s["title"]: s["score"] for s in macro_news.curate(rows, set(), NOW)}
    tuned = {s["title"]: s["score"] for s in macro_news.curate(rows, set(), NOW, bias)}
    assert tuned["Fed holds rates"] > plain["Fed holds rates"] and tuned["Bitcoin rallies hard"] < plain["Bitcoin rallies hard"]
    assert macro_news.recent_ratings() == (["Fed holds rates steady"], ["Bitcoin jumps again"])
    message = macro_news.digest_message([liked], set(), datetime(2026, 11, 11, 16, 50, tzinfo=ET), macro_news.recent_ratings())
    assert "Headlines he liked lately:\n- Fed holds rates steady" in message
    assert "Headlines he did not want lately:\n- Bitcoin jumps again" in message


def test_taste_is_bounded():
    words = ["fed", "cpi", "jobs", "oil"]
    assert macro_news.taste({f"term:{w}": 0.9 for w in words}, words) == macro_news.MAX_LEARNED
    assert macro_news.taste({f"term:{w}": -0.9 for w in words}, words) == -macro_news.MAX_LEARNED
    assert macro_news.taste({"outlet:WSJ": 0.9}, ["fed"]) == 0.0


def test_a_telegram_tap_rates_the_story_and_checks_its_button(flags, engine, monkeypatch):  # noqa: F811
    import asyncio
    from app.engine import telegram, telegram_replies
    from tests.test_telegram import CHAT, TOKEN, Bot, tap
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", CHAT)
    digest_setup(flags)
    macro_news.digest(engine, Calendar(), NOW, ask=lambda s, m, t: [{"story": s[0], "why": None}, {"story": s[1], "why": None}],
                      send=lambda *a, **k: None)
    keyboard = telegram.keyboard(buttons=macro_news.buttons("2026-11-11:am", 2))["inline_keyboard"]
    assert [[b["text"] for b in row] for row in keyboard] == [["1 👍", "1 👎"], ["2 👍", "2 👎"]]
    bot = Bot()
    replies = telegram_replies.Replies(engine, call=bot)
    assert asyncio.run(replies.handle(tap("mr:20261111a:2:d", keyboard=keyboard))) == "mr"
    assert bot.named("answerCallbackQuery")[0]["text"].startswith("Saved 👎 on 2")
    assert bot.named("editMessageReplyMarkup")[0]["reply_markup"]["inline_keyboard"] == [
        keyboard[0], [{"text": "2 👍", "callback_data": "mr:20261111a:2:u"}, {"text": "✓ 2 👎", "callback_data": "mr:20261111a:2:d"}]]
    assert list(chatter.load("macro_ratings")["ratings"]) == ["2026-11-11:am:2"]


def test_a_low_scoring_world_story_survives_curation_and_reaches_the_model(flags, engine):  # noqa: F811
    rows = [{"title": f"Fed official {n} talks rates inflation yields outlook{' x' * n}", "summary": "", "at": NOW - 600,
             "url": f"https://m/{n}", "outlet": f"Outlet{n}", "weight": 1.0, "world": False} for n in range(45)]
    rows = [dict(r, title=f"Fed inflation alpha{n} beta{n} gamma{n} delta{n} epsilon{n}") for n, r in enumerate(rows)]
    rows.append({"title": "Earthquake strikes coastal region", "summary": "", "at": NOW - 600, "url": "https://w/1",
                 "outlet": "BBC", "weight": 1.0, "world": True})
    stories = macro_news.curate(rows, set(), NOW)
    assert len(stories) == macro_news.KEEP + 1 and stories[-1]["world"] and stories[-1]["title"].startswith("Earthquake")
    digest_setup(flags, stories=stories)
    offered = []
    macro_news.digest(engine, Calendar(), NOW, ask=lambda s, m, t: offered.extend(x["title"] for x in s) or [],
                      send=lambda *a, **k: None)
    assert offered[-1] == "Earthquake strikes coastal region"


def test_a_link_a_market_feed_also_carried_stays_a_world_story():
    copy = {"title": "Earthquake strikes coastal region", "summary": "", "at": NOW - 600, "url": "https://w/1",
            "outlet": "WSJ", "weight": 1.0}
    for order in ([dict(copy, world=False), dict(copy, world=True)], [dict(copy, world=True), dict(copy, world=False)]):
        [only] = macro_news.curate(order, set(), NOW)
        assert only["world"] is True


def test_a_company_name_counts_as_his_symbol():
    names = macro_news.company_names({"NBIS", "MU", "AMAT", "COHR", "GOOGL", "ZZZZ"})
    assert names == {"nebius": "NBIS", "micron": "MU", "applied materials": "AMAT", "google": "GOOGL", "alphabet": "GOOGL"}
    assert macro_news._named("Nebius signs a new Microsoft deal", {"NBIS", "MU"}, names) == ["NBIS"]
    assert macro_news._named("Micronesia vote; MU slips", {"NBIS", "MU"}, names) == ["MU"]
    rows = [{"title": "Nebius jumps on cloud deal", "summary": "", "at": NOW - 60, "url": "https://a/1", "outlet": "WSJ", "weight": 1.0}]
    assert macro_news.curate(rows, {"NBIS"}, NOW)[0]["symbols"] == ["NBIS"]
    assert macro_news.curate(rows, set(), NOW)[0]["symbols"] == []


def test_digest_headlines_are_links_on_telegram(monkeypatch):
    from app.engine import telegram
    picks = [{"story": {"title": "AT&T <cuts> jobs", "url": "https://news.example/a?x=1&y=2", "outlets": ["WSJ"], "outlet": "WSJ"},
              "why": "Rates & you."}]
    text = macro_news.rich(picks, "\n+1 more")
    assert text == ('1. <a href="https://news.example/a?x=1&amp;y=2">AT&amp;T &lt;cuts&gt; jobs</a> (WSJ)\n  Rates &amp; you.\n+1 more')
    assert telegram.text_for("Macro", "plain", rich=text) == "<b>Macro</b>\n" + text
    assert telegram.text_for("Macro", "plain", limit=40, rich=text) == "<b>Macro</b>\nplain"  # too long: the plain text


def test_titles_escaped_twice_are_read_plain():
    body = ("<rss><channel><item><title>AT&amp;amp;T beats</title><link>https://x.example/1</link>"
            "<pubDate>Wed, 11 Nov 2026 12:00:00 GMT</pubDate><description>S&amp;amp;P up</description></item></channel></rss>")
    row = macro_news.parse(body, "WSJ")[0]
    assert (row["title"], row["summary"]) == ("AT&T beats", "S&P up")
