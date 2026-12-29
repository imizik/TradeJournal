"""The answer scorecard (``app/engine/copilot_scorecard.py``, ``GET /copilot/answer-scorecard``): counts from seeded turns and
saved conversations, the window, the New York day, and the route's gates. Offline."""
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, delete

from app.database import engine
from app.engine import copilot_scorecard
from app.main import app
from app.models import CopilotInvestigation, CopilotTurn
from tests.test_browser_access import boundary, signin  # noqa: F401  (the shared access fixture)
from tests import test_manual_fills_backup

migrated_scratch_engine = test_manual_fills_backup.migrated_scratch_engine

NOW = datetime(2026, 10, 30, 20, 0)  # 16:00 New York, Friday, naive UTC like the rows


@pytest.fixture(autouse=True)
def clean():
    with Session(engine) as db:
        db.exec(delete(CopilotTurn))
        db.exec(delete(CopilotInvestigation))
        db.commit()
    yield


def turn(db, *, kind="ask", source="desk", cost=0.02, first=4000, total=6000, error=None, started=None, backend="anthropic",
         tools=("get_group_comparison",), billing="api", model="claude-opus-5-5", cache_read=0, inputs=1000) -> uuid.UUID:
    row = CopilotTurn(backend=backend, billing=billing, model=model, kind=kind, source=source, cost_usd=cost, first_text_ms=first,
                      total_ms=total, max_silence_ms=first, error=error, started_at=started or NOW - timedelta(hours=2),
                      tool_names=json.dumps(list(tools)), input_tokens=inputs, cache_read_input_tokens=cache_read, rounds=2)
    db.add(row)
    db.commit()
    return row.id


def conversation(db, title, messages, *, created=None, updated=None, source="copilot", symbol="NBIS") -> str:
    row = CopilotInvestigation(title=title, symbol=symbol, source=source, status="open", transcript_json=json.dumps(messages),
                               evidence_json="[]", created_at=created or NOW - timedelta(hours=3), updated_at=updated or NOW - timedelta(hours=1))
    db.add(row)
    db.commit()
    return str(row.id)


def answer(text, turn_id=None, rating=None, **metrics):
    out = {"role": "assistant", "content": text}
    if turn_id or metrics:
        out["metrics"] = {**({"turn_id": str(turn_id)} if turn_id else {}), **metrics}
    if rating:
        out["rating"] = rating
    return out


def test_counts_ratings_pushback_follow_ups_latency_and_cost_from_turns_and_saved_answers():
    with Session(engine) as db:
        t1, t2, t3 = turn(db, cost=0.02), turn(db, cost=0.03, first=5000), turn(db, kind="plan", source="charts", cost=0.05, tools=("get_chart_context", "get_quotes", "propose_plan"))
        t4 = turn(db, kind="prep", source="prep", cost=0.01, tools=())
        turn(db, error="stopped", cost=0.004, first=None, total=900)
        turn(db, error="daily_budget", cost=0.0, first=None, total=0, backend="anthropic")
        turn(db, backend="fake", billing="none", cost=0.0)  # a fake turn never counts
        turn(db, started=NOW - timedelta(days=9), cost=9.0)  # outside the window
        rated = conversation(db, "NBIS vs the group", [
            {"role": "user", "content": "Is NBIS lagging?"}, answer("Verdict: Wait — Not yet.", t1, "helped"),
            {"role": "user", "content": 'Push back on "Not yet.": CRWV is up 3%'}, answer("Verdict: Wait — Still.", t2, "didnt"),
            {"role": "user", "content": "ok thanks"}])
        conversation(db, "NBIS plan", [{"role": "user", "content": "Plan a trade: NBIS calls"}, answer("Verdict: Draft — Card below.", t3, "helped")])
        conversation(db, "Morning brief 2026-10-30", [{"role": "user", "content": "Morning brief"}, answer("Verdict: Focus — Expiries.", t4)])
        # An older answer with no turn id but inside the window counts under its title's kind; one outside does not.
        conversation(db, "Week review · Oct 20", [{"role": "user", "content": "Review my week"}, answer("Verdict: Pattern — W.", None, "helped", model="claude-sonnet-5-5")])
        conversation(db, "Old", [{"role": "user", "content": "q"}, answer("a", None, "helped")], created=NOW - timedelta(days=20), updated=NOW - timedelta(hours=1))
        conversation(db, "Radar: CRWV", [{"role": "user", "content": "job"}, answer("x", None, "helped")], source="research_job")
        card = copilot_scorecard.answer_scorecard(db, NOW, 7)
    assert card["state"] == "ok" and card["window"]["days"] == 7
    assert card["turns"]["total"] == 6 and card["turns"]["by_kind"] == {"ask": 4, "plan": 1, "prep": 1}
    a = card["answers"]
    assert (a["total"], a["rated"], a["helped"], a["didnt"]) == (5, 4, 3, 1) and a["helped_rate"] == 0.75
    assert a["pushback"] == 1 and a["follow_ups"] == 2 and a["failed"] == 0
    assert card["by_kind"]["ask"]["answers"] == 2 and card["by_kind"]["ask"]["helped_rate"] is None  # under 3 rated: null, not a number
    assert card["by_kind"]["plan"]["cost_usd"] == 0.05 and card["by_kind"]["week_review"]["answers"] == 1 and card["by_kind"]["prep"]["rated"] == 0
    assert card["by_source"]["charts"]["answers"] == 1 and card["by_model"]["claude-sonnet-5-5"]["answers"] == 1
    assert card["by_tools"]["2-3"]["answers"] == 1 and card["by_tools"]["none"]["answers"] == 2  # prep had none; the week review carried no tools
    assert card["top_tool_mixes"][0]["tools"] in ("get_group_comparison", "none")
    assert card["latency"]["ask"]["first_text_ms"] == {"p50": 4000, "p90": 5000} and card["latency"]["ask"]["turns"] == 2
    assert card["failed"] == {"daily_budget": 1, "stopped": 1}
    assert card["cost"]["total_usd"] == 0.114 and card["cost"]["top_threads"][0]["investigation_id"] == rated and card["cost"]["top_threads"][0]["usd"] == 0.05
    assert sum(d["usd"] for d in card["spend_by_day"]) == pytest.approx(0.114) and all(d["billing"] in ("api", "none") for d in card["spend_by_day"])


def _timed(db, kind, owner_ms, rounds, tools, **kw) -> uuid.UUID:
    row_id = turn(db, kind=kind, **kw)
    row = db.get(CopilotTurn, row_id)
    row.timings = json.dumps({"owner_context": {"name": "owner_context", "status": "ok", "ms": owner_ms}, "rounds": rounds,
                              "tools": tools, "prefetch": []})
    db.add(row)
    db.commit()
    return row_id


def test_timings_split_the_wait_by_kind_and_by_tool():
    quote = {"name": "get_quotes", "status": "ok", "ms": 300, "queue_ms": 0, "feed_wait_ms": 200, "feed_ms": 90}
    chart = {"name": "get_chart_context", "status": "ok", "ms": 2400, "queue_ms": 5, "feed_wait_ms": 0, "feed_ms": 1800}
    with Session(engine) as db:
        _timed(db, "ask", 1200, [{"model_ms": 3000, "tools_ms": 2400}, {"model_ms": 7000}], [quote, chart])
        _timed(db, "ask", 800, [{"model_ms": 5000}], [])  # answered without tools
        _timed(db, "plan", 1500, [{"model_ms": 2000, "tools_ms": 400}, {"model_ms": 2500, "tools_ms": 900}, {"model_ms": 6000}],
               [quote, {**quote, "status": "error", "ms": 10000}])
        _timed(db, "ask", 9999, [{"model_ms": 9999}], [chart], error="timeout")  # a failed turn is left out
        turn(db)  # an older row without timings is left out too
        db.add(CopilotTurn(backend="anthropic", billing="api", kind="ask", started_at=NOW - timedelta(hours=1), timings="not json"))
        db.commit()
        card = copilot_scorecard.answer_scorecard(db, NOW, 7)
    t = card["timings"]
    assert t["turns"] == 3 and set(t["by_kind"]) == {"ask", "plan"}
    ask = t["by_kind"]["ask"]
    assert ask["turns"] == 2 and ask["owner_context_ms"] == {"p50": 800, "p90": 1200}
    assert ask["tool_round_model_ms"] == {"p50": 3000, "p90": 3000} and ask["tool_round_tools_ms"] == {"p50": 2400, "p90": 2400}
    assert ask["answer_round_model_ms"] == {"p50": 5000, "p90": 7000}
    assert t["by_kind"]["plan"]["tool_round_tools_ms"] == {"p50": 400, "p90": 900}
    q = t["by_tool"]["get_quotes"]
    assert (q["calls"], q["errors"], q["ms"]["p90"], q["feed_wait_ms_p50"], q["feed_ms_p50"]) == (3, 1, 10000, 200, 90)
    assert t["by_tool"]["get_chart_context"]["calls"] == 1  # the failed turn's call is not counted


def test_a_late_evening_turn_lands_on_its_new_york_day_and_the_window_moves():
    with Session(engine) as db:
        turn(db, started=datetime(2026, 10, 30, 3, 30), cost=0.01)  # 23:30 New York on Oct 29
        card = copilot_scorecard.answer_scorecard(db, NOW, 7)
        assert [d["day"] for d in card["spend_by_day"]] == ["2026-10-29"]
        assert copilot_scorecard.answer_scorecard(db, NOW + timedelta(days=8), 7)["turns"]["total"] == 0


def test_a_failing_part_is_marked_unavailable_and_the_rest_stands(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no")
    monkeypatch.setattr(copilot_scorecard, "_answers", boom)
    with Session(engine) as db:
        turn(db)
        card = copilot_scorecard.answer_scorecard(db, NOW, 7)
    assert card["answers"] == {"state": "unavailable"} and card["turns"]["total"] == 1 and card["failed"] == {}


def test_the_route_is_owner_only_gated_and_bounded(boundary):  # noqa: F811
    boundary.patch.delenv("COPILOT_ENABLED", raising=False)
    assert boundary.owner.get("/copilot/answer-scorecard").status_code == 503
    boundary.patch.setenv("COPILOT_ENABLED", "true")
    assert boundary.owner.get("/copilot/answer-scorecard?days=7").status_code == 200
    assert boundary.owner.get("/copilot/answer-scorecard?days=0").status_code == 422
    assert boundary.owner.get("/copilot/answer-scorecard?days=91").status_code == 422
    assert signin(boundary).status_code == 200
    assert boundary.public.get("/copilot/answer-scorecard").status_code == 403


def test_the_route_reads_real_rows(monkeypatch):
    monkeypatch.setenv("COPILOT_ENABLED", "true")
    recent = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=1)  # the route reads the real clock
    with Session(engine) as db:
        t = turn(db, started=recent)
        conversation(db, "T", [{"role": "user", "content": "q"}, answer("Verdict: Hold — H.", t, "helped")], created=recent, updated=recent)
    with TestClient(app) as client:
        body = client.get("/copilot/answer-scorecard?days=30").json()
    assert body["answers"]["helped"] == 1 and body["turns"]["total"] == 1 and body["window"]["days"] == 30
    assert "Verdict" not in json.dumps(body) and "since" in body["window"] and "until" in body["window"]  # counts only, no answer text


def test_deep_reads_are_set_against_the_trades_that_followed(migrated_scratch_engine):
    from decimal import Decimal
    from app.models import Account, Trade
    mine, dormant = uuid.uuid4(), uuid.uuid4()

    def read(symbol, started, sheet, status="ok", **over):
        """A turn in ``symbol``'s conversation whose fact-sheet call read ``sheet``."""
        calls = [{"name": "get_fact_sheet", "status": status, "ms": 900, "symbol": sheet}, {"name": "web_search", "status": "ok"}]
        return CopilotTurn(backend="anthropic", billing="api", kind="ask", source="desk", symbol=symbol, started_at=started,
                           tool_names=json.dumps(["get_fact_sheet", "web_search"]), timings=json.dumps({"tools": calls}), **over)

    def trade(account, ticker, opened, pnl=None):
        return Trade(account_id=account, ticker=ticker, instrument_type="option", contracts=Decimal(1), option_type="call",
                     avg_entry_premium=Decimal(100), total_premium_paid=Decimal(100), opened_at=opened,
                     realized_pnl=None if pnl is None else Decimal(pnl), status="open" if pnl is None else "closed",
                     closed_at=None if pnl is None else opened + timedelta(minutes=30))
    two_pm = datetime(2026, 10, 30, 14, 0)  # New York wall time; the read below is 18:00 UTC
    # The comparison includes every active account. A worker's shared database
    # can contain unrelated trades within this same week.
    with Session(migrated_scratch_engine) as db:
        db.add(Account(id=mine, name="Robinhood 1111", type="individual", last4="1111", broker=None))
        db.add(Account(id=dormant, name="Webull", type="individual", last4="2222", broker="webull"))
        db.add_all([read("NBIS", NOW - timedelta(hours=2), "NBIS"),
                    read("NBIS", NOW - timedelta(hours=3), "AMD"),  # "Deep read AMD" in the NBIS conversation reads AMD
                    read(None, NOW - timedelta(hours=1), "TSLA", status="error"),  # a fact sheet that failed is no read
                    read("NBIS", NOW - timedelta(hours=1), "NBIS", error="stopped"),  # nor is a failed turn's
                    read("TSLA", NOW - timedelta(hours=1), "TSLA", evidence="fixture"),  # nor a simulated one
                    trade(mine, "NBIS", two_pm + timedelta(minutes=20), 120.0),  # follows the NBIS read
                    trade(mine, "NBIS", two_pm + timedelta(minutes=45)),  # follows it, still open
                    trade(mine, "NBIS", two_pm + timedelta(minutes=70), -50.0),  # over the hour: another trade
                    trade(mine, "AMD", two_pm - timedelta(minutes=70), -30.0),  # before its read: another trade
                    trade(mine, "TSLA", two_pm + timedelta(minutes=65), 40.0),
                    trade(dormant, "NBIS", two_pm + timedelta(minutes=10), 900.0)])  # Webull is left out
        db.commit()
        card = copilot_scorecard.answer_scorecard(db, NOW, 7)
    assert card["deep_reads"] == {
        "follow_minutes": 60, "reads": 2, "symbols": 2, "followed": 1,
        "after_read": {"trades": 2, "closed": 1, "open": 1, "wins": 1, "total_pnl": 120.0, "win_rate": None},
        "other": {"trades": 3, "closed": 3, "open": 0, "wins": 1, "total_pnl": -40.0, "win_rate": 0.333}}
    older = CopilotTurn(backend="anthropic", billing="api", symbol="crwv",
                        timings=json.dumps({"tools": [{"name": "get_fact_sheet", "status": "ok"}]}))
    assert copilot_scorecard._sheets_read(older) == ["CRWV"]  # recorded before calls kept their symbol: the turn's own
    assert copilot_scorecard._sheets_read(CopilotTurn(backend="anthropic", billing="api", symbol="NBIS")) == []  # no calls kept


def test_live_speed_counts_only_confirmed_session_questions_and_reports_missing_times(monkeypatch):
    from app.engine.chart_calendar import chart_calendar

    # The last five complete sessions are Oct 23, 26, 27, 29, 30. One closure and an early close.
    def calendar(day):
        if day.weekday() >= 5 or day.day == 28:
            return {"status": "closed"}
        return {"status": "open", "open": 570, "close": 780 if day.day == 29 else 960}

    monkeypatch.setattr(chart_calendar, "stored", calendar)
    monkeypatch.setattr(chart_calendar, "hours", lambda *_: pytest.fail("a scorecard never fetches a calendar"))
    with Session(engine) as db:
        def sample(day, ms, *, hour=15, evidence="live", cached=False, legacy=False, **kw):
            row = db.get(CopilotTurn, turn(db, first=ms, started=datetime(2026, 10, day, hour), **kw))
            row.evidence = evidence
            row.timings = json.dumps({"desk_quote": cached} if legacy else
                                     {"desk_quote": cached, "asked_at": row.started_at.isoformat() + "Z"})
            db.add(row)
            db.commit()
        sample(22, 15)
        sample(23, 4700)
        sample(24, 10)
        sample(26, 4500, cached=True)
        sample(26, 5100)
        sample(27, 100, evidence="replay")
        sample(27, 200, evidence="fixture")
        sample(27, 300, source="eval")
        sample(27, 400, source="api_runner")
        sample(27, 450, legacy=True)  # only the completion time is known
        sample(27, 500, kind="prep")
        sample(27, 600, error="timeout")
        sample(27, None)
        sample(28, 10)
        sample(29, 5700, source="panel")
        sample(29, 2, source="telegram")  # this client buffers until the whole reply is saved
        sample(29, 5, hour=17)  # exactly the early close
        sample(30, 5200, backend="openai")
        sample(30, 1, hour=13)  # pre-market
        sample(31, 1)  # future
        speed = copilot_scorecard.answer_scorecard(db, NOW, 14)["live_wait"]
        assert speed == {"state": "ok", "sessions": 5, "timed_sessions": 4, "questions": 7, "failed": 1, "timed": 5,
                         "desk_quotes": 1, "first_text_ms": {"median": 5100, "p90": None,
                                                            "desk_quote_median": 4500, "other_median": 5150}}
        sample(27, 4000, source="charts")
        full = copilot_scorecard.answer_scorecard(db, NOW, 14)["live_wait"]
        assert full["timed_sessions"] == 5 and full["timed"] == 6
        assert full["first_text_ms"]["median"] == 4900  # mean of 4700 and 5100
        week = copilot_scorecard.answer_scorecard(db, NOW, 7)["live_wait"]
        assert week["sessions"] == 4 and week["timed_sessions"] == 4
        # The session currently in progress is not complete.
        earlier = copilot_scorecard.answer_scorecard(db, NOW - timedelta(hours=1), 14)["live_wait"]
        assert earlier["first_text_ms"]["median"] == 4600
        monkeypatch.setattr(chart_calendar, "stored", lambda day: None)
        missing = copilot_scorecard.answer_scorecard(db, NOW, 14)
        assert missing["live_wait"] == {"state": "unavailable"} and missing["latency"]["ask"]["turns"] > 0


def test_more_simple_lookups_can_move_the_median_without_any_faster_research(monkeypatch):
    from app.engine.chart_calendar import chart_calendar

    monkeypatch.setattr(chart_calendar, "stored", lambda day: {"status": "open", "open": 570, "close": 960})

    def sample(is_quote):
        return CopilotTurn(backend="anthropic", billing="api", kind="ask", source="desk", evidence="live",
                           timings=json.dumps({"asked_at": "2026-10-30T14:30:00+00:00", "desk_quote": is_quote}),
                           first_text_ms=2000 if is_quote else 20000)

    def times(quotes, other):
        rows = [sample(True) for _ in range(quotes)] + [sample(False) for _ in range(other)]
        return copilot_scorecard._live_wait(rows, NOW - timedelta(days=7), NOW)["first_text_ms"]

    even, skewed = times(5, 5), times(6, 4)
    assert even["median"] == 11000 and skewed["median"] == 2000
    assert even["other_median"] == skewed["other_median"] == even["p90"] == 20000
    assert even["desk_quote_median"] == skewed["desk_quote_median"] == 2000
    assert times(0, 2)["desk_quote_median"] is None and times(1, 0)["other_median"] is None


def test_stream_question_is_counted_at_submission_even_if_it_finishes_after_close(monkeypatch):
    from fastapi import FastAPI

    from app.ai import copilot, copilot_spend
    from app.engine.chart_calendar import chart_calendar
    from app.routers import copilot as routes
    from tests.test_copilot import _cfg
    from tests.test_copilot_turn_record import _rows_once_written

    class Clock:
        at = NOW - timedelta(seconds=5)

        @classmethod
        def now(cls, tz):
            return cls.at.replace(tzinfo=UTC).astimezone(tz)

        @classmethod
        def utcnow(cls):
            return cls.at

    async def slow(*args, live, **kwargs):
        Clock.at = NOW + timedelta(seconds=2)
        live.update(backend="anthropic", rounds=1, first_text_ms=6100, total_ms=7000, rounds_ms=[{"model_ms": 7000}])
        yield {"type": "text", "delta": "A late answer."}
        yield {"type": "done", "metrics": live}

    monkeypatch.setattr(routes, "datetime", Clock)
    monkeypatch.setattr(chart_calendar, "stored", lambda day: {"status": "open", "open": 570, "close": 960})
    cfg = _cfg(backend="anthropic", evidence="live")
    monkeypatch.setattr(copilot, "settings", lambda: cfg)
    monkeypatch.setattr(copilot, "adapter_for", lambda _: object())
    monkeypatch.setattr(copilot, "evidence_for", lambda _: object())
    monkeypatch.setattr(copilot, "run_turn", slow)
    monkeypatch.setattr(copilot_spend, "monthly_status", lambda: (False, 0, 10))
    monkeypatch.setattr(copilot_spend, "spent_today", lambda: 0)
    stub = FastAPI()
    stub.include_router(routes.router, prefix="/copilot")
    body = {"messages": [{"role": "user", "content": "What changed?"}], "source": "desk"}
    with TestClient(stub) as client:
        assert client.post("/copilot/chat", json=body).status_code == 200
        Clock.at = NOW - timedelta(seconds=2)
        monkeypatch.setattr(copilot_spend, "spent_today", lambda: 99)
        assert client.post("/copilot/chat", json=body).status_code == 429
        monkeypatch.setattr(copilot_spend, "monthly_status", lambda: (True, 11, 10))
        assert client.post("/copilot/chat", json=body).status_code == 429
        rows = _rows_once_written(3)
        assert len(rows) == 3
        with Session(engine) as db:
            for row in rows:
                row.started_at = NOW + timedelta(seconds=2)  # the existing spend row reflects its write time
                db.add(row)
            db.commit()
        Clock.at = NOW + timedelta(minutes=1)
        speed = client.get("/copilot/answer-scorecard?days=7").json()["live_wait"]
    assert speed["timed_sessions"] == 1 and speed["timed"] == 1
    assert speed["first_text_ms"]["median"] == 6100
    assert speed["questions"] == 3 and speed["failed"] == 2
