"""Thesis watch (docs/copilot-lab.md § Thesis watch): watched set, schedule, each trigger, dedupe, caps, the reassess
hand-off and the prepared deep link. Seeded journal, stubbed news, quotes, bars and earnings; nothing leaves the test."""
from datetime import UTC, date, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.engine import copilot_investigations as inv
from app.engine import jo_briefing, notification_policy, research_queue, thesis_watch
from app.engine.chart_math import ET
from app.engine.thesis_watch import ThesisWatch
from app.models import Account, Fill, PhonePing, ResearchJob, ThesisWatchTrigger
from app.routers.fills import _rebuild_trades

ROTH, WEBULL = UUID(int=1), UUID(int=2)
WED = date(2026, 10, 21)
n = iter(range(100, 10_000))


def at(hhmm: str, day: date = WED) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=ET)


class Clock:
    def __init__(self, now: datetime):
        self.now = now

    def __call__(self) -> float:
        return self.now.timestamp()


class Calendar:
    def hours(self, day):
        if day.weekday() >= 5 or day == date(2026, 10, 22):  # a Thursday holiday, for the trading-day count
            return {"status": "closed"}
        return {"status": "open", "open": 570, "close": 960}


class Readers:
    """Stubbed providers; each call is counted so the caps on provider reads can be checked."""

    def __init__(self):
        self.articles, self.quotes, self.bars, self.earnings = [], {}, {}, {}
        self.calls = {"news": [], "quotes": [], "earnings": []}
        self.fail = set()

    def news(self, symbols, start, end):
        self.calls["news"].append((list(symbols), start, end))
        if "news" in self.fail:
            raise RuntimeError("alpaca down")
        return list(self.articles)

    def quote(self, symbols):
        self.calls["quotes"].append(list(symbols))
        if "quotes" in self.fail:
            raise RuntimeError("tradier down")
        return {s: self.quotes[s] for s in symbols if s in self.quotes}

    def bar(self, symbol, day):
        return self.bars.get((symbol, day))

    def earning(self, symbols, today):
        self.calls["earnings"].append(list(symbols))
        return {s: self.earnings.get(s) for s in symbols}


class Phone:
    def __init__(self):
        self.sent = []
        self.fail = False

    def __call__(self, title, message, *, path="", direct_click=False, **kwargs):
        if self.fail:
            raise RuntimeError("ntfy refused")
        self.sent.append({"title": title, "message": message, "path": path, "direct_click": direct_click})
        return f"msg-{len(self.sent)}"


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for name in ("THESIS_WATCH_ENABLED", "THESIS_PINGS", "THESIS_WATCH_MOVE_PCT", "THESIS_WATCH_DAILY_CAP", "RESEARCH_QUEUE_ENABLED",
                 "ALERT_POLICY_ENABLED", "PING_DAILY_CAP", "PING_QUIET_MINUTES", "PING_PREOPEN_ALLOWANCE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example/trade-journal")
    # Thesis watch's own caps are under test here; the policy's thesis-watch budget is tested in test_notification_policy.
    monkeypatch.setenv("PING_BUDGET_THESIS_WATCH", "20")


@pytest.fixture
def engine():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Account(id=ROTH, name="Roth", type="roth_ira", last4="8267", broker="robinhood"))
        db.add(Account(id=WEBULL, name="Webull", type="individual", last4="4242", broker="webull"))
        db.commit()
    yield engine
    engine.dispose()


@pytest.fixture
def world(engine):
    readers, phone, clock = Readers(), Phone(), Clock(at("10:00"))
    watch = ThesisWatch(engine, Calendar(), clock=clock, news=readers.news, quotes=readers.quote, bars=readers.bar,
                        earnings=readers.earning, publish=phone)
    return watch, readers, phone, clock


def hold(engine, symbol, account=ROTH):
    k = next(n)
    with Session(engine) as db:
        db.add(Fill(id=UUID(int=k), account_id=account, ticker=symbol, instrument_type="stock", side="buy", contracts=10,
                    price=120, executed_at=datetime(2026, 10, 20, 10, 5), raw_email_id=f"gmail:{k}"))
        db.commit()
        _rebuild_trades(db, "test")
        db.commit()


def investigate(engine, symbol, as_of=None, status="open"):
    evidence = [{"tool": "get_quotes", "as_of": as_of, "kind": "fetched"}] if as_of else []
    with Session(engine) as db:
        return inv.create(inv.InvestigationFields(title=f"{symbol} thesis", symbol=symbol, status=status, evidence=evidence),
                          session=db)["id"]


def thesis(engine, symbol, text="A two-year infrastructure thesis.", **tripwires):
    with Session(engine) as db:
        receipt = jo_briefing.save_memory(db, jo_briefing.MemorySave(
            operation_id=f"op-{symbol}-{next(n)}", kind="thesis", symbol=symbol, original_text=text,
            source="owner_statement", status="active", owner_confirmed=True, **tripwires))
        return receipt["memory_id"]


def article(symbol, headline, url, when, source="Benzinga"):
    return {"id": url, "headline": headline, "summary": "", "symbols": [symbol], "source": source,
            "created_at": when.astimezone(UTC).isoformat().replace("+00:00", "Z"), "url": url}


def triggers(engine):
    with Session(engine) as db:
        return db.exec(select(ThesisWatchTrigger).order_by(ThesisWatchTrigger.fired_at)).all()


def link(path):
    parts = urlsplit(path)
    return parts.path, {k: v[0] for k, v in parse_qs(parts.query).items()}


# --------------------------------------------------------------------------- off by default, watched set

def test_off_by_default_and_the_runner_is_not_built(engine, monkeypatch):
    assert thesis_watch.enabled() is False and thesis_watch.watch_from_env(engine) is None
    assert thesis_watch.move_pct() == 4.0 and thesis_watch.daily_cap() == 4
    monkeypatch.setenv("THESIS_WATCH_MOVE_PCT", "nope")
    monkeypatch.setenv("THESIS_WATCH_DAILY_CAP", "0")
    assert thesis_watch.move_pct() == 4.0 and thesis_watch.daily_cap() == 4  # malformed falls back
    monkeypatch.setenv("THESIS_WATCH_MOVE_PCT", "2.5")
    monkeypatch.setenv("THESIS_WATCH_DAILY_CAP", "2")
    assert thesis_watch.move_pct() == 2.5 and thesis_watch.daily_cap() == 2


def test_the_watched_set_is_held_first_then_investigations_then_theses_capped_at_25(engine):
    hold(engine, "ZZZ")
    hold(engine, "WBL", account=WEBULL)  # dormant by the owner's choice: never watched
    hold(engine, "NBIS")
    investigate(engine, "NBIS", as_of="2026-10-19T15:00:00Z")  # an older open investigation: the latest updated one is used
    first = investigate(engine, "NBIS", as_of="2026-10-20T15:00:00Z")
    investigate(engine, "CRWV")
    investigate(engine, "OLD", status="closed")  # closed: not watched
    thesis(engine, "NBIS")
    for i in range(30):
        thesis(engine, "T" + chr(65 + i // 26) + chr(65 + i % 26))
    memory = thesis(engine, "APLD")  # the newest thesis: theses are watched newest first, so the cap drops old ones
    with Session(engine) as db:
        rows = thesis_watch.watched_set(db)
    assert len(rows) == 25
    assert [r.symbol for r in rows[:5]] == ["NBIS", "ZZZ", "CRWV", "APLD", "TBD"]
    nbis = rows[0]
    assert nbis.held and nbis.investigation["id"] == first and nbis.memory_id and nbis.reasons == ["held", "investigation", "thesis"]
    assert nbis.investigation["as_of"] == datetime(2026, 10, 20, 15, 0, tzinfo=UTC)
    assert rows[3].memory_id == memory and rows[3].investigation is None and not rows[3].held
    assert "WBL" not in {r.symbol for r in rows} and "OLD" not in {r.symbol for r in rows}


def test_an_investigation_untouched_for_two_weeks_drops_out_and_a_held_symbol_reads_from_the_close(engine):
    hold(engine, "SPY")
    old = investigate(engine, "SPY", as_of="2026-11-11T23:54:00Z")
    investigate(engine, "DRAM")
    now = datetime.now(UTC)
    with Session(engine) as db:
        assert {r.symbol for r in thesis_watch.watched_set(db, now=now)} == {"SPY", "DRAM"}
        later = now + timedelta(days=thesis_watch.STALE_DAYS + 1)
        rows = {r.symbol: r for r in thesis_watch.watched_set(db, now=later)}
    assert set(rows) == {"SPY"} and rows["SPY"].held and rows["SPY"].investigation is None
    assert old  # the record itself is untouched: only the watch stops measuring from its evidence


# --------------------------------------------------------------------------- schedule

def test_passes_every_15_minutes_in_regular_hours_and_once_in_the_morning(engine, world):
    watch, readers, phone, clock = world
    thesis(engine, "NBIS")
    clock.now = at("07:59")
    assert watch.run_once() is None  # before the morning pass
    clock.now = at("08:00")
    assert watch.run_once() is not None and watch.run_once() is None  # once in the morning
    assert readers.calls["news"][0][1] == at("08:00") - thesis_watch.NEWS_LOOKBACK_MORNING  # overnight lookback
    clock.now = at("09:29")
    assert watch.run_once() is None  # the morning pass is done; the session has not opened
    clock.now = at("09:30")
    assert watch.run_once() is not None  # first regular pass
    assert readers.calls["news"][-1][1] == at("08:00")  # since the last pass, not a fixed lookback
    clock.now = at("09:44")
    assert watch.run_once() is None
    clock.now = at("09:45")
    assert watch.run_once() is not None
    clock.now = at("16:00")
    assert watch.run_once() is None  # closed
    clock.now = at("10:00", date(2026, 10, 24))  # Saturday
    assert watch.run_once() is None
    clock.now = at("10:00", date(2026, 10, 22))  # holiday on the stub calendar
    assert watch.run_once() is None
    assert len(readers.calls["quotes"]) == 3  # one batched quote read per pass, none outside


def test_a_pass_with_nothing_watched_reads_nothing(world):
    watch, readers, phone, clock = world
    result = watch.run_once()
    assert result == {"day": "2026-10-21", "watched": [], "fired": [], "skipped": [], "issues": []}
    assert readers.calls == {"news": [], "quotes": [], "earnings": []}


# --------------------------------------------------------------------------- news

def test_a_new_headline_pings_once_with_the_what_changed_link_and_dedupes_by_url(engine, world):
    watch, readers, phone, clock = world
    saved = investigate(engine, "NBIS")
    readers.articles = [article("NBIS", "Nebius‮ wins $3B deal\x07 with Meta", "https://benzinga.com/a/1", at("09:52"))]
    result = watch.run_once()
    assert [f["kind"] for f in result["fired"]] == ["news"] and result["skipped"] == []
    assert phone.sent == [{"title": "New on NBIS since your thesis", "message": "Nebius wins $3B deal with Meta (Benzinga, 09:52)",
                           "path": phone.sent[0]["path"], "direct_click": True}]
    path, query = link(phone.sent[0]["path"])
    assert path == "/copilot-lab" and query["investigation"] == saved
    assert query["context"].startswith('New since my thesis: "Nebius wins $3B deal with Meta (Benzinga, 09:52)". What changed? Use get_investigation_changes for investigation ')
    assert query["context"].endswith(f"{saved} and say whether it still holds.") and len(query["context"]) <= 300
    [row] = triggers(engine)
    assert row.delivery == "sent" and row.message_id == "msg-1" and str(row.investigation_id) == saved and row.memory_id is None
    assert row.dedupe_key == "news:NBIS:https://benzinga.com/a/1" and row.reassess_job_id is None  # the queue is off
    assert query["origin"] == f"thesis_watch:{row.id}"  # a plan made from the ping records its trigger
    # The same headline again (a restart's lookback) is written nowhere and sent nowhere.
    clock.now = at("10:15")
    readers.articles.append(article("NBIS", "Nebius wins $3B deal with Meta", "https://benzinga.com/a/1", at("09:52")))
    assert watch.run_once()["fired"] == [] and len(triggers(engine)) == 1 and len(phone.sent) == 1


def test_a_thesis_with_no_investigation_links_the_symbol_with_the_question_prepared(engine, world):
    watch, readers, phone, clock = world
    memory = thesis(engine, "APLD")
    readers.articles = [article("APLD", "Applied Digital " + "x" * 400, "https://benzinga.com/a/2", at("09:58"), source=None)]
    watch.run_once()
    path, query = link(phone.sent[0]["path"])
    assert path == "/copilot-lab" and query["symbol"] == "APLD" and "investigation" not in query
    assert query["context"].startswith('New since my thesis: "Applied Digital xxx') and query["context"].endswith('…". Does it still hold?')
    assert len(query["context"]) <= 300
    [row] = triggers(engine)
    assert row.memory_id == UUID(memory) and row.investigation_id is None and not row.held


def test_one_ping_per_symbol_per_day_and_old_or_ineligible_headlines_do_not_count(engine, world):
    watch, readers, phone, clock = world
    investigate(engine, "NBIS")
    readers.articles = [
        article("NBIS", "Second headline", "https://benzinga.com/a/3", at("09:55")),
        article("NBIS", "First headline", "https://benzinga.com/a/4", at("09:50")),
        article("NBIS", "Before the lookback", "https://benzinga.com/a/5", at("09:00")),
        article("NBIS", "Not https", "http://benzinga.com/a/6", at("09:56")),
        {"id": 7, "headline": "Malformed", "symbols": "NBIS", "created_at": "x", "url": "https://benzinga.com/a/7"},
        article("OTHER", "Not watched", "https://benzinga.com/a/8", at("09:57")),
    ]
    result = watch.run_once()
    assert [f["text"] for f in result["fired"]] == ["Second headline (Benzinga, 09:55)"] and len(phone.sent) == 1
    clock.now = at("10:15")
    readers.articles = [article("NBIS", "Third headline", "https://benzinga.com/a/9", at("10:05"))]
    result = watch.run_once()
    assert result["fired"] == [] and [s["reason"] for s in result["skipped"]] == ["already told today"]
    assert [(t.text, t.delivery) for t in triggers(engine)] == [("Second headline (Benzinga, 09:55)", "sent"), ("Third headline (Benzinga, 10:05)", "skipped")]
    assert len(phone.sent) == 1


def test_a_catalyst_headline_wins_the_symbol_s_one_ping_and_a_news_outage_is_an_issue(engine, world):
    watch, readers, phone, clock = world
    investigate(engine, "NBIS")
    readers.articles = [article("NBIS", "Shares tick up", "https://benzinga.com/a/10", at("09:59")),
                        article("NBIS", "Nebius reports earnings beat", "https://benzinga.com/a/11", at("09:50"))]
    assert [f["text"] for f in watch.run_once()["fired"]] == ["Nebius reports earnings beat (Benzinga, 09:50)"]
    clock.now = at("10:15")
    readers.fail.add("news")
    result = watch.run_once()
    assert result["issues"] == ["news unavailable: RuntimeError"] and result["fired"] == [] and len(triggers(engine)) == 1


# --------------------------------------------------------------------------- moves

def test_a_move_since_the_investigation_s_evidence_uses_that_day_s_cached_bars(engine, world):
    watch, readers, phone, clock = world
    saved = investigate(engine, "NBIS", as_of=at("14:30", date(2026, 10, 20)).isoformat())
    readers.bars[("NBIS", date(2026, 10, 20))] = [
        {"time": int(at("14:29", date(2026, 10, 20)).timestamp()), "close": 100.0},
        {"time": int(at("14:30", date(2026, 10, 20)).timestamp()), "close": 101.0},
        {"time": int(at("15:59", date(2026, 10, 20)).timestamp()), "close": 110.0},  # after the as-of: not the reference
    ]
    readers.quotes["NBIS"] = {"last": 104.9, "previous_close": 110.0}
    assert watch.run_once()["fired"] == []  # +3.9% since the evidence (not -4.6% since the prior close)
    clock.now = at("10:15")
    readers.quotes["NBIS"] = {"last": 105.1, "previous_close": 110.0}
    [fired] = watch.run_once()["fired"]
    assert fired["kind"] == "move" and fired["text"] == "NBIS +4.1% since your investigation's evidence (Oct 20 14:30 NY): 101 → 105.1"
    assert phone.sent[-1]["message"] == fired["text"] and link(phone.sent[-1]["path"])[1]["investigation"] == saved
    [row] = triggers(engine)
    assert row.dedupe_key == f"move:NBIS:evidence:{saved}:2026-10-20T18:30:00+00:00"
    clock.now = at("10:30")
    readers.quotes["NBIS"] = {"last": 120.0, "previous_close": 110.0}
    assert watch.run_once()["fired"] == [] and len(triggers(engine)) == 1  # told once for this evidence


def test_a_thesis_or_an_uncached_evidence_day_moves_against_the_prior_close(engine, world, monkeypatch):
    watch, readers, phone, clock = world
    thesis(engine, "APLD")
    investigate(engine, "NBIS", as_of=at("14:30", date(2026, 10, 20)).isoformat())  # no bars cached for that day
    hold(engine, "ZZZ")  # held with neither: the prior close too
    readers.quotes = {"APLD": {"last": 95.9, "previous_close": 100.0}, "NBIS": {"last": 104.0, "previous_close": 100.0},
                      "ZZZ": {"last": 50.0, "previous_close": 52.0}}
    result = watch.run_once()
    assert sorted(f["text"] for f in result["fired"]) == ["APLD -4.1% since the prior close: 100 → 95.9",
                                                          "NBIS +4.0% since the prior close: 100 → 104"]
    assert {t.dedupe_key for t in triggers(engine)} == {"move:APLD:close:2026-10-21", "move:NBIS:close:2026-10-21"}
    clock.now = at("10:15")
    monkeypatch.setenv("THESIS_WATCH_MOVE_PCT", "3")
    result = watch.run_once()
    assert [f["text"] for f in result["fired"]] == ["ZZZ -3.8% since the prior close: 52 → 50"]
    readers.fail.add("quotes")
    clock.now = at("10:30")
    assert watch.run_once()["issues"] == ["quotes unavailable: RuntimeError"]


# --------------------------------------------------------------------------- earnings

def test_earnings_inside_two_trading_days_fires_once(engine, world):
    watch, readers, phone, clock = world
    investigate(engine, "NBIS")
    thesis(engine, "APLD")
    thesis(engine, "CRWV")
    thesis(engine, "ZZZ")
    # Wed 21: Thu 22 is a stub holiday, so Mon 26 is two trading days out (Fri 23, Mon 26); Tue 27 is three.
    readers.earnings = {"NBIS": "2026-10-26", "APLD": "2026-10-27", "CRWV": "2026-10-21", "ZZZ": "not a date"}
    result = watch.run_once()
    assert sorted(f["text"] for f in result["fired"]) == ["Earnings Mon Oct 26, in 2 trading days", "Earnings Wed Oct 21, today"]
    assert readers.calls["earnings"] == [["NBIS", "ZZZ", "CRWV", "APLD"]]  # one batched read: investigations, then theses newest first
    clock.now = at("10:15")
    assert watch.run_once()["fired"] == [] and len(triggers(engine)) == 2
    assert {t.dedupe_key for t in triggers(engine)} == {"earnings:NBIS:2026-10-26", "earnings:CRWV:2026-10-21"}


# --------------------------------------------------------------------------- caps, outbox, hand-off

def test_the_daily_cap_records_the_rest_as_skipped_and_a_refused_push_is_failed_not_retried(engine, world, monkeypatch):
    watch, readers, phone, clock = world
    for symbol in ("A", "B", "C", "D", "E", "F"):
        thesis(engine, symbol)
    readers.articles = [article(s, f"{s} news", f"https://benzinga.com/{s}", at("09:50")) for s in "ABCDEF"]
    result = watch.run_once()
    assert len(result["fired"]) == 4 and [s["reason"] for s in result["skipped"]] == ["daily cap reached"] * 2
    assert len(phone.sent) == 4
    clock.now = at("10:00", date(2026, 10, 23))  # a new day: the cap resets; the same URLs stay deduped
    watch._last_pass = None
    readers.articles = [article("E", "E news again", "https://benzinga.com/E2", at("09:50", date(2026, 10, 23)))]
    phone.fail = True
    [failed] = watch.run_once()["fired"]
    assert failed["delivery"] == "failed" and failed["reason"].startswith("RuntimeError") and len(phone.sent) == 4
    clock.now = at("10:15", date(2026, 10, 23))
    phone.fail = False
    readers.articles = [article("E", "E news thrice", "https://benzinga.com/E3", at("10:05", date(2026, 10, 23)))]
    assert [s["reason"] for s in watch.run_once()["skipped"]] == ["already told today"]  # a failed push may have landed
    monkeypatch.delenv("NTFY_URL")
    clock.now = at("10:30", date(2026, 10, 23))
    readers.articles = [article("A", "A news again", "https://benzinga.com/A2", at("10:20", date(2026, 10, 23)))]
    assert [s["reason"] for s in watch.run_once()["skipped"]] == ["ntfy not configured"]


def test_with_the_research_queue_on_a_fired_trigger_queues_one_reassess_job_a_day(engine, world, monkeypatch):
    watch, readers, phone, clock = world
    saved = investigate(engine, "NBIS")
    thesis(engine, "APLD")
    monkeypatch.setenv("RESEARCH_QUEUE_ENABLED", "true")
    readers.articles = [article("NBIS", "Nebius news", "https://benzinga.com/n1", at("09:50")),
                        article("APLD", "Applied news", "https://benzinga.com/a1", at("09:50"))]
    result = watch.run_once()
    assert len(result["fired"]) == 2 and len(phone.sent) == 2  # the ping still goes; the queue's result ping is its own
    with Session(engine) as db:
        jobs = db.exec(select(ResearchJob)).all()
        assert len(jobs) == 1 and jobs[0].kind == "reassess" and jobs[0].dedupe_key == f"reassess:{saved}:2026-10-21"
        assert research_queue.view(jobs[0])["input"] == {"investigation_id": saved, "from_investigation": saved,
                                                         "requested_by": "thesis_watch", "trigger": "news"}
        nbis = db.exec(select(ThesisWatchTrigger).where(ThesisWatchTrigger.symbol == "NBIS")).one()
        apld = db.exec(select(ThesisWatchTrigger).where(ThesisWatchTrigger.symbol == "APLD")).one()
        assert nbis.reassess_job_id == jobs[0].id and apld.reassess_job_id is None  # no investigation, nothing to reassess
    clock.now = at("10:00", date(2026, 10, 23))
    watch._last_pass = None
    readers.quotes["NBIS"] = {"last": 110.0, "previous_close": 100.0}
    readers.articles = []
    with Session(engine) as db:  # the queue's own stale trigger already queued today's job: the key is shared
        research_queue.enqueue("reassess", {"investigation_id": saved}, f"reassess:{saved}:2026-10-23", db)
    [fired] = watch.run_once()["fired"]
    assert fired["kind"] == "move"
    with Session(engine) as db:
        assert len(db.exec(select(ResearchJob)).all()) == 2
        assert str(db.exec(select(ThesisWatchTrigger).where(ThesisWatchTrigger.kind == "move")).one().reassess_job_id) == \
            str(db.exec(select(ResearchJob).where(ResearchJob.dedupe_key == f"reassess:{saved}:2026-10-23")).one().id)


def test_a_skipped_move_or_earnings_comes_back_another_day_but_a_told_one_does_not(engine, world):
    watch, readers, phone, clock = world
    saved = investigate(engine, "NBIS", as_of=at("14:30", date(2026, 10, 19)).isoformat())
    readers.bars[("NBIS", date(2026, 10, 19))] = [{"time": int(at("14:30", date(2026, 10, 19)).timestamp()), "close": 100.0}]
    readers.quotes["NBIS"] = {"last": 105.0, "previous_close": 104.0}
    readers.earnings = {"NBIS": "2026-10-23"}
    readers.articles = [article("NBIS", "News first", "https://benzinga.com/f", at("09:50"))]
    result = watch.run_once()  # the news ping takes the day; the move and the earnings are skipped
    assert [f["kind"] for f in result["fired"]] == ["news"] and sorted(s["kind"] for s in result["skipped"]) == ["earnings", "move"]
    assert {t.dedupe_key for t in triggers(engine) if t.delivery == "skipped"} == {
        f"move:NBIS:evidence:{saved}:2026-10-19T18:30:00+00:00#skipped:2026-10-21", "earnings:NBIS:2026-10-23#skipped:2026-10-21"}
    clock.now = at("10:15")
    assert watch.run_once()["skipped"] == []  # the same day: written once
    clock.now = at("10:00", date(2026, 10, 23))
    watch._last_pass, readers.articles = None, []
    result = watch.run_once()  # still +5% since that evidence: told now; earnings today takes the next day's one ping
    assert [f["text"] for f in result["fired"]] == ["NBIS +5.0% since your investigation's evidence (Oct 19 14:30 NY): 100 → 105"]
    assert [(s["kind"], s["reason"]) for s in result["skipped"]] == [("earnings", "already told today")]
    clock.now = at("10:00", date(2026, 10, 26))
    watch._last_pass = None
    assert watch.run_once()["fired"] == [] and watch.run_once() is None  # told once for this evidence; nothing new


def test_an_investigation_saved_today_has_no_move_reference_yet(engine, world):
    watch, readers, phone, clock = world
    investigate(engine, "NBIS", as_of=at("09:45").isoformat())  # the owner just read the price: no "since the prior close"
    readers.quotes["NBIS"] = {"last": 106.0, "previous_close": 100.0}
    assert watch.run_once()["fired"] == [] and triggers(engine) == []


def test_the_owner_s_own_investigation_is_preferred_and_a_research_output_is_never_reassessed(engine, world, monkeypatch):
    watch, readers, phone, clock = world
    monkeypatch.setenv("RESEARCH_QUEUE_ENABLED", "true")
    with Session(engine) as db:
        own = inv.create(inv.InvestigationFields(title="NBIS thesis", symbol="NBIS"), session=db)["id"]
        inv.save_research_result(title="Reassess: NBIS thesis", symbol="NBIS", findings={"summary": "holds"}, session=db)  # newer, but an output
        only_output = inv.save_research_result(title="CRWV deal", symbol="CRWV", findings={"summary": "terms"}, session=db)["id"]
        inv.save_research_result(title="Reassess: MU", symbol="MU", findings={"summary": "x"}, session=db)
    hold(engine, "CRWV")  # a research output stands in on a held name; alone it never adds a symbol (MU)
    with Session(engine) as db:
        rows = {r.symbol: r for r in thesis_watch.watched_set(db)}
    assert rows["NBIS"].investigation["id"] == own and rows["CRWV"].investigation["id"] == only_output
    assert "MU" not in rows
    readers.articles = [article("NBIS", "Nebius news", "https://benzinga.com/n", at("09:50")), article("CRWV", "CoreWeave news", "https://benzinga.com/c", at("09:50"))]
    watch.run_once()
    with Session(engine) as db:
        jobs = db.exec(select(ResearchJob)).all()
    assert [j.dedupe_key for j in jobs] == [f"reassess:{own}:2026-10-21"]  # the research output is re-checked by tap only
    assert link(phone.sent[1]["path"])[1]["investigation"] == only_output


def test_one_trigger_s_failure_does_not_lose_the_others(engine, world, monkeypatch):
    watch, readers, phone, clock = world
    thesis(engine, "APLD")
    thesis(engine, "NBIS")
    readers.articles = [article("NBIS", "Nebius news", "https://benzinga.com/n", at("09:50")), article("APLD", "Applied news", "https://benzinga.com/a", at("09:50"))]
    real = watch._queue_reassess
    monkeypatch.setattr(thesis_watch, "deep_link", lambda row, text, *_: (_ for _ in ()).throw(RuntimeError("boom")) if row.symbol == "NBIS" else f"/copilot-lab?symbol={row.symbol}")
    result = watch.run_once()
    assert result["issues"] == ["news NBIS not recorded: RuntimeError"] and [f["symbol"] for f in result["fired"]] == ["APLD"]
    assert [t.symbol for t in triggers(engine)] == ["APLD"] and real is watch._queue_reassess


# --------------------------------------------------------------------------- the lab's Open threads row

def test_recent_triggers_per_investigation_newest_first_and_at_most_three(engine, world):
    watch, readers, phone, clock = world
    saved = investigate(engine, "NBIS")
    other = investigate(engine, "CRWV")
    readers.articles = [article("NBIS", "One", "https://benzinga.com/1", at("09:50"))]
    watch.run_once()
    clock.now, readers.articles = at("10:15"), []
    readers.quotes["NBIS"] = {"last": 110.0, "previous_close": 100.0}
    watch.run_once()
    clock.now, readers.quotes = at("10:30"), {}
    readers.earnings = {"NBIS": "2026-10-23"}
    watch.run_once()
    clock.now, readers.earnings = at("10:45"), {}
    readers.articles = [article("NBIS", "Two", "https://benzinga.com/2", at("10:35"))]
    watch.run_once()
    assert len(triggers(engine)) == 4
    with Session(engine) as db:
        recent = thesis_watch.recent_for(db, [saved, other, "not-a-uuid"])
    assert set(recent) == {saved}
    assert [(r["kind"], r["text"], r["delivery"]) for r in recent[saved]] == [
        ("news", "Two (Benzinga, 10:35)", "skipped"), ("earnings", "Earnings Fri Oct 23, next trading day", "skipped"),
        ("move", "NBIS +10.0% since the prior close: 100 → 110", "skipped")]  # the oldest, the sent one, is past the three
    assert recent[saved][0]["reason"] == "already told today" and recent[saved][0]["path"].startswith("/copilot-lab?investigation=")
    assert set(recent[saved][0]) == {"kind", "text", "fired_at", "delivery", "reason", "path"}


def test_the_threads_route_carries_each_open_investigation_s_triggers(monkeypatch):
    from fastapi.testclient import TestClient
    from sqlmodel import delete
    from app.ai import copilot_context
    from app.database import engine as app_engine
    from app.main import app
    with Session(app_engine) as db:
        db.exec(delete(ThesisWatchTrigger))
        db.commit()
        saved = inv.create(inv.InvestigationFields(title="NBIS thesis", symbol="NBIS"), session=db)["id"]
        db.add(ThesisWatchTrigger(symbol="NBIS", kind="news", dedupe_key=f"news:NBIS:https://benzinga.com/t/{saved}",
                                  investigation_id=UUID(saved), day="2026-10-21", text="Nebius news (Benzinga, 09:50)",
                                  path=f"/copilot-lab?investigation={saved}", delivery="sent", message_id="m"))
        db.commit()
    pack = {"as_of": "2026-10-21T14:00:00Z", "positions": {"state": "ok", "count": 0, "positions": []},
            "investigations": {"state": "ok", "investigations": [{"id": saved, "source": "copilot", "title": "NBIS thesis", "status": "open", "updated_at": "x"}]},
            "watches": {"state": "unavailable"}}
    monkeypatch.setattr(copilot_context, "owner_context", lambda symbol, session=None, now=None, bounded=True: pack)
    monkeypatch.setenv("COPILOT_ENABLED", "true")
    monkeypatch.setenv("COPILOT_EVIDENCE", "live")
    with TestClient(app) as client:
        body = client.get("/copilot/threads").json()
    [row] = body["investigations"]["investigations"]
    assert [(w["kind"], w["text"], w["delivery"]) for w in row["watch"]] == [("news", "Nebius news (Benzinga, 09:50)", "sent")]
    assert set(body) == {"positions", "investigations", "watches", "as_of"}


# --------------------------------------------------------------------------- the notification policy

def pings(engine):
    with Session(engine) as db:
        return db.exec(select(PhonePing).order_by(PhonePing.decided_at)).all()


def test_a_sent_trigger_is_recorded_on_the_notification_policy(engine, world):
    watch, readers, phone, clock = world
    investigate(engine, "NBIS")
    readers.articles = [article("NBIS", "Nebius news", "https://benzinga.com/n1", at("09:55"))]
    watch.run_once()
    [row] = triggers(engine)
    [ping] = pings(engine)
    assert len(phone.sent) == 1 and row.delivery == "sent"
    assert (ping.sender, ping.source_id, ping.kind, ping.decision) == ("thesis_watch", str(row.id), "thesis_watch", "sent")
    assert (ping.anchor, ping.symbol, ping.title) == ("symbol:NBIS", "NBIS", "New on NBIS since your thesis") and ping.delivered_at is not None


def test_over_its_category_budget_a_trigger_is_held_keyed_to_its_day_and_does_not_use_up_the_symbol_s_day(engine, world, monkeypatch):
    watch, readers, phone, clock = world
    investigate(engine, "NBIS")
    monkeypatch.setenv("PING_BUDGET_THESIS_WATCH", "0")
    readers.articles = [article("NBIS", "Nebius news", "https://benzinga.com/n1", at("09:55"))]
    result = watch.run_once()
    [row] = triggers(engine)
    assert phone.sent == [] and result["fired"] == [] and [s["delivery"] for s in result["skipped"]] == ["held"]
    assert row.delivery == "held" and row.reason == notification_policy.budget_reason("thesis_watch", 0)
    assert row.dedupe_key == "news:NBIS:https://benzinga.com/n1#skipped:2026-10-21"
    assert [p.decision for p in pings(engine)] == ["over_cap"]
    # Not told, so the symbol's one ping a day is still there for the next headline once the budget allows it.
    monkeypatch.delenv("PING_BUDGET_THESIS_WATCH")
    clock.now = at("10:15")
    readers.articles = [article("NBIS", "Nebius more news", "https://benzinga.com/n2", at("10:10"))]
    assert [f["delivery"] for f in watch.run_once()["fired"]] == ["sent"] and len(phone.sent) == 1


def test_inside_the_quiet_window_after_a_position_ping_the_trigger_is_held(engine, world):
    watch, readers, phone, clock = world
    hold(engine, "NBIS")
    investigate(engine, "NBIS")
    with Session(engine) as db:
        anchor, trade_id = notification_policy.symbol_anchor(db, "NBIS")
        db.add(PhonePing(sender="position_alerts", source_id="giveback-1", kind="giveback", rank=2, symbol="NBIS", anchor=anchor,
                         trade_id=trade_id, title="t", body="b", decided_at=datetime(2026, 10, 21, 13, 57),
                         delivered_at=datetime(2026, 10, 21, 13, 57), decision="sent"))
        db.commit()
    assert not anchor.startswith("symbol:")  # anchored to the open position, as the position's own pings are
    readers.articles = [article("NBIS", "Nebius news", "https://benzinga.com/n1", at("09:55"))]
    watch.run_once()
    [row] = triggers(engine)
    assert phone.sent == [] and row.delivery == "held" and "give-back ping went out 3 min earlier" in row.reason
    assert [p.decision for p in pings(engine) if p.sender == "thesis_watch"] == ["suppressed"]


def test_the_watch_s_own_caps_still_hold_before_the_gate(engine, world, monkeypatch):
    watch, readers, phone, clock = world
    monkeypatch.setenv("THESIS_WATCH_DAILY_CAP", "1")
    for symbol in ("A", "B"):
        thesis(engine, symbol)
    readers.articles = [article(s, f"{s} news", f"https://benzinga.com/{s}", at("09:50")) for s in "AB"]
    result = watch.run_once()
    assert len(phone.sent) == 1 and [s["reason"] for s in result["skipped"]] == ["daily cap reached"]
    assert [p.decision for p in pings(engine)] == ["sent"]  # the capped one never reached the gate


# --------------------------------------------------------------------------- the thesis's own tripwires (THESIS_PINGS)

def test_break_level_and_review_date_are_off_unless_thesis_pings_is_on(engine, world, monkeypatch):
    watch, readers, phone, clock = world
    assert thesis_watch.thesis_pings() is False
    thesis(engine, "NBIS", break_below=80, review_on=date(2026, 10, 20))
    readers.quotes = {"NBIS": {"last": 78.5, "previous_close": 79}}
    assert watch.run_once()["fired"] == [] and phone.sent == []
    with Session(engine) as db:
        [row] = thesis_watch.watched_set(db)
    assert [(level, review) for _, level, review in row.tripwires] == [(80, date(2026, 10, 20))]


def test_an_older_thesis_s_tripwire_still_counts_when_a_newer_one_on_the_ticker_has_none(engine, world, monkeypatch):
    watch, readers, phone, clock = world
    monkeypatch.setenv("THESIS_PINGS", "true")
    older = thesis(engine, "NBIS", break_below=80)
    thesis(engine, "NBIS", text="A newer note with no tripwire.")
    readers.quotes = {"NBIS": {"last": 79, "previous_close": 81}}
    result = watch.run_once()
    assert [f["kind"] for f in result["fired"]] == ["break"]
    assert triggers(engine)[0].dedupe_key == f"break:{older}:80"


def test_a_break_under_the_thesis_level_pings_once_ahead_of_news_and_never_again_for_that_level(engine, world, monkeypatch):
    watch, readers, phone, clock = world
    monkeypatch.setenv("THESIS_PINGS", "true")
    memory = thesis(engine, "NBIS", break_below=80)
    readers.quotes = {"NBIS": {"last": 79.25, "previous_close": 80.1}}
    readers.articles = [article("NBIS", "Nebius signs a deal", "https://benzinga.com/b/1", at("09:58"))]
    result = watch.run_once()
    assert [(f["kind"], f["text"]) for f in result["fired"]] == [("break", "NBIS 79.25 is at or under your thesis break level 80")]
    assert phone.sent[0]["title"] == "NBIS hit your thesis break level"
    assert [s["kind"] for s in result["skipped"]] == ["news"]  # the tripwire won the symbol's one ping today
    [told, _] = triggers(engine)
    assert told.dedupe_key == f"break:{memory}:80" and told.memory_id == UUID(memory)
    clock.now = at("10:00", date(2026, 10, 23))  # another day, still under: told once per level
    readers.articles = []
    assert watch.run_once()["fired"] == [] and len(phone.sent) == 1


def test_above_the_break_level_or_with_no_quote_there_is_no_break(engine, world, monkeypatch):
    watch, readers, phone, clock = world
    monkeypatch.setenv("THESIS_PINGS", "true")
    thesis(engine, "NBIS", break_below=80)
    thesis(engine, "CRWV", break_below=50)
    readers.quotes = {"NBIS": {"last": 80.01, "previous_close": 80.5}}  # above; CRWV has no quote
    result = watch.run_once()
    assert result["fired"] == [] and result["skipped"] == []
    readers.fail.add("quotes")
    clock.now = at("10:15")
    result = watch.run_once()
    assert result["fired"] == [] and result["issues"] == ["quotes unavailable: RuntimeError"]
    readers.fail.clear()
    readers.quotes = {"NBIS": {"last": 79, "previous_close": 80.5, "stale": True}}  # the feed's cached fallback
    clock.now = at("10:30")
    assert watch.run_once()["fired"] == [] and triggers(engine) == []  # no break, and its key is not used up


def test_read_quotes_marks_the_feed_s_stale_fallback(monkeypatch):
    from app.engine import chart_feed
    rows = [{"symbol": "NBIS", "last": 79.0, "previous_close": 80.0}]
    monkeypatch.setattr(chart_feed.chart_feed, "quote_rows", lambda symbols: (rows, 1.0, "provider timed out; cached"))
    assert thesis_watch.read_quotes(["NBIS"])["NBIS"]["stale"] is True
    monkeypatch.setattr(chart_feed.chart_feed, "quote_rows", lambda symbols: (rows, 1.0, None))
    assert thesis_watch.read_quotes(["NBIS"])["NBIS"]["stale"] is False


def test_the_review_date_pings_once_when_it_comes_with_the_question_prepared(engine, world, monkeypatch):
    watch, readers, phone, clock = world
    monkeypatch.setenv("THESIS_PINGS", "true")
    thesis(engine, "NBIS", review_on=date(2026, 10, 23))
    assert watch.run_once()["fired"] == []  # not yet
    clock.now = at("08:00", date(2026, 10, 23))
    result = watch.run_once()
    assert [(f["kind"], f["text"]) for f in result["fired"]] == [("review", "Review date Fri Oct 23 for your NBIS thesis")]
    assert phone.sent[0]["title"] == "Time to review your NBIS thesis"
    path, query = link(phone.sent[0]["path"])
    assert query["symbol"] == "NBIS" and query["context"].endswith("Does it still hold?")
    clock.now = at("08:00", date(2026, 10, 26))
    assert watch.run_once()["fired"] == [] and len(phone.sent) == 1


# --------------------------------------------------------------------------- the thesis page

def test_the_board_shows_each_thesis_with_price_vs_break_earnings_review_and_recent_pings(engine, world):
    _, readers, _, _ = world
    nbis = thesis(engine, "NBIS", "AI capex keeps compounding.", break_below=72, review_on=date(2027, 2, 15))
    thesis(engine, "CRWV")
    with Session(engine) as db:
        jo_briefing.save_memory(db, jo_briefing.MemorySave(operation_id="op-pref", kind="preference", symbol="NBIS",
                                original_text="Not a thesis.", source="owner_statement", status="active", owner_confirmed=True))
        for i in range(7):
            db.add(ThesisWatchTrigger(symbol="NBIS", kind="news", dedupe_key=f"news:NBIS:{i}", day="2026-10-21",
                                      fired_at=datetime(2026, 10, 21, 14, i), text=f"headline {i}", path="/x", delivery="sent"))
        db.commit()
    readers.quotes = {"NBIS": {"last": 80.0, "previous_close": 79.0}}
    readers.earnings = {"NBIS": "2026-11-12"}
    with Session(engine) as db:
        out = thesis_watch.board(db, quotes=readers.quote, earnings=readers.earning, today=WED)
    assert readers.calls["quotes"] == [["CRWV", "NBIS"]]
    rows = {r["symbol"]: r for r in out["items"]}
    assert set(rows) == {"NBIS", "CRWV"}
    nb = rows["NBIS"]
    assert (nb["memory_id"], nb["last"], nb["break_below"], nb["break_distance_pct"]) == (nbis, 80.0, 72.0, 10.0)
    assert (nb["earnings_on"], nb["review_on"], nb["body"]["original_text"]) == ("2026-11-12", "2027-02-15", "AI capex keeps compounding.")
    assert [p["text"] for p in nb["pings"]] == [f"headline {i}" for i in (6, 5, 4, 3, 2)]
    assert (rows["CRWV"]["last"], rows["CRWV"]["break_distance_pct"], rows["CRWV"]["pings"]) == (None, None, [])
    assert out["issues"] == []


def test_a_busy_ticker_never_crowds_out_a_quiet_one_s_pings(engine, world):
    _, readers, _, _ = world
    thesis(engine, "NBIS")
    thesis(engine, "CRWV")
    with Session(engine) as db:
        db.add(ThesisWatchTrigger(symbol="CRWV", kind="news", dedupe_key="news:CRWV:old", day="2026-10-20",
                                  fired_at=datetime(2026, 10, 20, 14, 0), text="older CRWV", path="/x", delivery="sent"))
        for i in range(50):
            db.add(ThesisWatchTrigger(symbol="NBIS", kind="news", dedupe_key=f"news:NBIS:{i}", day="2026-10-21",
                                      fired_at=datetime(2026, 10, 21, 14, i), text=f"headline {i}", path="/x", delivery="sent"))
        db.commit()
    with Session(engine) as db:
        rows = {r["symbol"]: r for r in thesis_watch.board(db, quotes=readers.quote, earnings=readers.earning, today=WED)["items"]}
    assert [p["text"] for p in rows["CRWV"]["pings"]] == ["older CRWV"]
    assert len(rows["NBIS"]["pings"]) == 5


def test_the_board_says_a_quote_outage_instead_of_guessing(engine, world):
    _, readers, _, _ = world
    thesis(engine, "NBIS", break_below=72)
    readers.fail.add("quotes")
    with Session(engine) as db:
        out = thesis_watch.board(db, quotes=readers.quote, earnings=readers.earning, today=WED)
    assert out["issues"] == ["quotes unavailable: RuntimeError"]
    assert (out["items"][0]["last"], out["items"][0]["break_distance_pct"]) == (None, None)
