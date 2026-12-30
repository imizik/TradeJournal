"""The copilot's daily self-test (``app/engine/copilot_self_test.py``): when it runs, what it asks, how it grades, what it
may spend and what the Sunday ping says. No model, no provider: the turn and the judge are stand-ins."""
import asyncio
import dataclasses
import json
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlmodel import Session, delete, select

from app.database import engine
from app.engine import copilot_scorecard, copilot_self_test as st, day_journal, outcomes
from app.engine.chart_math import ET
from app.models import CopilotInvestigation, CopilotTurn, DayJournalEntry, Outcome, PhonePing

MONDAY = date(2026, 10, 19)
OPEN = {"status": "open", "open": 570, "close": 960}
OWNER = {"positions": {"positions": [{"symbol": "NBIS"}, {"symbol": "CRWV"}]},
         "watches": {"watches": [{"symbol": "NBIS"}, {"symbol": "IREN"}], "watching": "PLTR, SOFI"}}
GOOD = "Verdict: Broken — NBIS lost your $96.80 exit.\nRead: Thesis unclear · Timing weak · Contract red\n\n- NBIS is $94.35.\n\nAgainst: It bounced."


def at(day: date, hour: int, minute: int = 0) -> float:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=ET).timestamp()


def sheet(**row):
    return {"name": "get_fact_sheet", "args": {}, "result": {"symbol": "NBIS", "price": {"last": 94.35, "open": 96.8}, "position": [row] if row else []}}


def owner_block(plan_exit=None):
    return {"name": "owner_context", "args": {}, "result": {"positions": {"positions": [{"symbol": "NBIS", "plan_exit": plan_exit}]}}}


def answered(text=GOOD, tools=None, error=None, usd=0.04):
    return {"text": text, "tools": tools if tools is not None else [sheet()], "error": error, "turn_id": None,
            "metrics": {"model": "m", "first_text_ms": 2000, "cost_usd": usd}}


def graded(value=8, error="", usd=0.02):
    return {"score": value, "serious_error": error, "why": "Fine.", "model": "m", "usd": usd}


@pytest.fixture(autouse=True)
def clean(tmp_path, monkeypatch):
    monkeypatch.setattr(st, "ROOT", tmp_path / "self_test")
    monkeypatch.delenv("COPILOT_SELF_TEST_WEEKLY_USD", raising=False)
    with Session(engine) as db:
        for model in (PhonePing, CopilotInvestigation, CopilotTurn, DayJournalEntry, Outcome):
            db.exec(delete(model))
        db.commit()
    yield


def runner(now, *, ask=None, judge=None, sent=None, owner=lambda: OWNER, hours=lambda _d: OPEN):
    return st.SelfTest(engine, clock=lambda: now, send=(lambda t, b, path: sent.append((t, b, path))) if sent is not None else None,
                       ask=ask or (lambda *_a: answered()), judge=judge or (lambda *_a: graded()), owner=owner, hours=hours)


def test_it_runs_once_after_a_confirmed_session_and_on_sunday_evening():
    day = MONDAY
    assert runner(0).due(at(day, 17, 14)) is None and runner(0).due(at(day, 17, 15)) == "test" and runner(0).due(at(day, 23)) is None
    early = runner(0, hours=lambda _d: {**OPEN, "close": 780})
    assert early.due(at(day, 14, 15)) == "test"  # a half day
    for hours in (None, {"status": "closed"}):  # no calendar answer is never a guess
        assert runner(0, hours=lambda _d, h=hours: h).due(at(day, 18)) is None
    sunday = MONDAY + timedelta(days=6)
    assert runner(0).due(at(sunday, 17, 59)) is None and runner(0).due(at(sunday, 18)) == "week"
    now = at(day, 17, 30)
    first = runner(now, sent=[])
    first.test()
    assert first.due(now) is None and runner(now).due(now) is None  # kept on disk: a restart does not ask again


def test_a_crash_after_the_claim_never_pays_twice():
    now = at(MONDAY, 17, 30)

    def crash(*_a):
        raise RuntimeError("killed")
    with pytest.raises(RuntimeError):
        runner(now, ask=crash, sent=[]).test()
    assert runner(now).due(now) is None


def test_the_questions_cover_what_he_holds_and_follows_and_every_wording_comes_up():
    asked = [st.picks(OWNER, MONDAY + timedelta(days=k)) for k in range(80)]
    assert all(len(day) == st.DAILY and day[0][0] in ("NBIS", "CRWV") and day[1][0] in ("IREN", "PLTR", "SOFI") for day in asked)
    assert {day[0] for day in asked} == {(s, q) for s in ("NBIS", "CRWV") for q in st.HELD}
    assert {day[1] for day in asked} == {(s, q) for s in ("IREN", "PLTR", "SOFI") for q in st.FOLLOWED}
    for empty in ({}, {"positions": {"state": "unavailable"}, "watches": {"state": "unavailable"}}):
        alone = st.picks(empty, MONDAY)
        assert len(alone) == st.DAILY and {s for s, _ in alone} == {"SPY"} and len({q for _, q in alone}) == st.DAILY


def test_code_checks_the_numbers_and_the_broken_rule():
    ok = st.check("cut or hold?", "NBIS", GOOD, [sheet(), owner_block("BROKEN: the price is past the exit level in his plan")])
    assert ok["numbers"] is True and ok["rule"] is True and ok["notes"] == []
    wrong = st.check("cut or hold?", "NBIS", GOOD.replace("94.35", "91.17"), [sheet()])
    assert wrong["numbers"] is False and "91.17" in wrong["notes"][0] and wrong["rule"] is None
    hold = GOOD.replace("Broken", "Hold")
    for tools in ([sheet(past_cut=True)], [sheet(short_dated_red=True)], [sheet(), owner_block("BROKEN: x")]):
        assert st.check("cut or hold?", "NBIS", hold, tools)["rule"] is False
    for tools in ([sheet(past_cut=False)], [sheet(), owner_block("hit earlier: x")]):
        assert st.check("cut or hold?", "NBIS", hold, tools)["rule"] is None
    assert st.check("cut or hold?", "CRWV", hold, [sheet(past_cut=True), owner_block("BROKEN: x")])["rule"] is None  # another symbol's rule


def test_a_literal_figure_match_cannot_clear_a_cross_snapshot_error():
    reads = [{"name": "get_quotes", "result": {"quotes": {"FENN": {"change_pct": 0, "trade_time": "2026-10-26T12:00:00Z"}}}},
             {"name": "get_market_regime", "result": {"symbol": "FENN", "radar": {"pass_at": "2026-10-23T19:59:00Z",
              "sector": {"etf": "BASK", "day_pct": -2.25, "symbol_day_pct": -1.5, "symbol_vs_sector_pct": 0.75}}}}]
    text = "Verdict: Wait — Check the time.\n\nAgainst: FENN held flat at the close while BASK fell 2.25%."
    answer = st.check("Compare the readings.", "FENN", text, reads)
    assert answer["numbers"] is True and answer["rule"] is None
    assert st.score(answer) is None  # No automatic pass without a substantive grade.
    assert st.score({**answer, "judge": graded(7)}) == 70
    assert st.score({**answer, "judge": graded(7, "Different snapshots were paired.")}) == 50


def test_the_score_is_the_judges_capped_by_what_code_found():
    base = {"error": None, "numbers": True, "rule": None, "judge": graded(9)}
    assert st.score(base) == 90
    assert st.score({**base, "numbers": False}) == 50 and st.score({**base, "judge": graded(9, "False claim")}) == 50
    assert st.score({**base, "rule": False}) == 30 and st.score({**base, "rule": True}) == 90
    assert st.score({**base, "error": "down"}) == 0
    assert st.score({**base, "judge": None}) is None and st.score({**base, "judge": None, "rule": False}) == 30
    assert st.score({**base, "judge": graded(40)}) == 100 and st.score({**base, "judge": graded(-3)}) == 10
    assert [st.letter(n) for n in (90, 89, 80, 70, 60, 59, None)] == ["A", "B", "B", "C", "D", "F", None]


def test_the_weekly_cap_counts_every_kept_day_and_stops_before_a_question_it_cannot_pay_for(monkeypatch):
    asked = []

    monkeypatch.setattr(st, "held_back_usd", lambda _cfg: 0.22)

    def ask(symbol, question, _now, usd):
        asked.append(usd)
        return answered(usd=min(usd, 0.50) + 0.20)  # the dearest turn there is: its whole cap, then one more round
    for k in range(5):
        now = at(MONDAY + timedelta(days=k), 17, 30)
        runner(now, ask=ask, sent=[]).test()
    assert asked == [pytest.approx(0.78), pytest.approx(0.06)]  # 0.72 with its grade, then only what is left
    assert 0.9 < st.week(MONDAY)["usd"] <= 1 and st._load(MONDAY + timedelta(days=1))["stopped"] == "weekly cap $1.00"
    runner(at(MONDAY + timedelta(days=7), 17, 30), ask=ask, sent=[]).test()
    assert len(asked) == 4  # a new week
    monkeypatch.setenv("COPILOT_SELF_TEST_WEEKLY_USD", "0")
    runner(at(MONDAY + timedelta(days=8), 17, 30), ask=ask, sent=[]).test()
    assert len(asked) == 4
    for bad in ("nan", "inf", "-1", "lots"):
        monkeypatch.setenv("COPILOT_SELF_TEST_WEEKLY_USD", bad)
        assert st.weekly_usd() == 1.0


def test_the_sunday_ping_gives_the_grade_the_trend_and_a_tap_to_the_lowest_answer():
    def keep(day, *scores):
        rows = [{"symbol": "NBIS", "question": "cut or hold?", "text": GOOD, "error": None, "turn_id": None, "first_text_ms": 2000, "usd": 0.06,
                 "numbers": s > 50, "rule": s > 30 if s <= 50 else None, "notes": [] if s > 50 else ["Said Hold"], "judge": graded(9), "score": s} for s in scores]
        st._save({"day": day.isoformat(), "at": "x", "answers": rows})
    keep(MONDAY - timedelta(days=7), 70, 80)
    keep(MONDAY, 90, 90)
    keep(MONDAY + timedelta(days=1), 90, 30)
    sent = []
    sunday = at(MONDAY + timedelta(days=6), 18, 5)
    run = runner(sunday, sent=sent)
    assert run.send_week() == "sent"
    [(title, body, path)] = sent
    assert title == "Copilot week: C, 75 of 100 (last week C, 75)"
    assert body.split("\n") == ["4 test answers · 3 of 4 passed the figure check · 1 of 1 ignored a broken rule",
                                "First words in 2.0 s · 0 failures · $0.24 spent", "Lowest: NBIS, “cut or hold?”, 30. Said Hold"]
    with Session(engine) as db:
        [kept] = db.exec(select(CopilotInvestigation)).all()
        assert path == f"/copilot-lab?investigation={kept.id}" and kept.status == "closed"
        assert "Self-test grade: 30 of 100" in json.loads(kept.transcript_json)[1]["content"]
        now = datetime.fromtimestamp(sunday, UTC).replace(tzinfo=None) + timedelta(hours=1)
        card = copilot_scorecard.answer_scorecard(db, now)
    assert card["answers"]["total"] == 0  # not one of his answers
    assert card["self_test"]["score"] == 75 and card["self_test"]["lowest"]["why"] == "Said Hold"
    assert run.due(sunday) is None and runner(sunday, sent=sent).send_week().startswith("held") and len(sent) == 1  # a restart


def test_a_week_with_nothing_or_no_grade_never_shows_a_made_up_one():
    sent = []
    sunday = at(MONDAY + timedelta(days=6), 18, 5)
    assert runner(sunday, sent=sent).send_week().startswith("nothing") and not sent

    def broken(*_a):
        raise RuntimeError("judge down")
    runner(at(MONDAY, 17, 30), judge=broken, sent=[]).test()
    assert runner(sunday, sent=sent).send_week() == "sent"
    assert sent[0][0] == "Copilot week: not graded" and "2 not graded" in sent[0][1] and "Lowest" not in sent[0][1]


def test_a_day_when_every_question_fails_pings_that_day_and_one_failure_does_not():
    sent = []
    runner(at(MONDAY, 17, 30), ask=lambda *_a: answered(text="", error="The API is out of credit."), sent=sent).test()
    assert sent[0][0] == "Copilot self-test failed" and "out of credit" in sent[0][1] and sent[0][2] == "/"
    results = iter([answered(text="", error="x"), answered()])
    runner(at(MONDAY + timedelta(days=1), 17, 30), ask=lambda *_a: next(results), sent=sent).test()
    assert len(sent) == 1
    assert st.week(MONDAY)["failed"] == 3 and st.week(MONDAY)["worst"]["score"] == 0


def turn_row(day, usd, kind="self_test"):
    return CopilotTurn(backend="api_background", billing="api_background", kind=kind, cost_usd=usd,
                       started_at=datetime.fromtimestamp(at(day, 17, 30), UTC).replace(tzinfo=None))


def test_a_billed_grade_that_came_back_unusable_still_counts_toward_the_cap():
    with Session(engine) as db:
        db.add_all([turn_row(MONDAY, 0.95), turn_row(MONDAY, 9, kind="ask"), turn_row(MONDAY - timedelta(days=1), 9)])
        db.commit()
        assert st.spent(db, MONDAY) == 0.95  # not his own turns, nor last week's
    assert runner(at(MONDAY + timedelta(days=1), 17, 30), ask=lambda *_a: pytest.fail("asked"), sent=[]).test() == "0 asked, stopped: weekly cap $1.00"


def test_a_turn_never_gets_more_than_is_left_and_one_the_cap_cut_is_not_graded():
    from app.ai import copilot
    cfg = copilot.settings()
    most = copilot.turn_cap(cfg, web=False, deep=True)
    assert copilot.turn_cap(st.within(cfg, 0.10), web=False, deep=True) == pytest.approx(0.10) and st.within(cfg, most) is cfg
    dear = dataclasses.replace(cfg, model="claude-opus-5-5")
    assert 0.15 < st.held_back_usd(dataclasses.replace(cfg, model="gpt-6.2-sol")) < st.held_back_usd(dear) < 1
    runner(at(MONDAY, 17, 30), ask=lambda *_a: {**answered(text="half", error="cap"), "cut": True}, judge=lambda *_a: pytest.fail("graded"),
           sent=(sent := [])).test()
    this = st.week(MONDAY)
    assert (this["answers"], this["graded"], this["failed"], this["score"], sent) == (st.DAILY, 0, 0, None, [])


def test_two_processes_ask_once():
    now = at(MONDAY, 17, 30)
    first, second = runner(now, sent=[]), runner(now, ask=lambda *_a: pytest.fail("asked twice"), sent=[])
    assert first.due(now) == second.due(now) == "test"
    first.test()
    assert second.test() == "already asked today"


def hide(symbol):
    with Session(engine) as db:
        day_journal.append(db, day=MONDAY, operation_id=f"hide-{symbol}", kind="follow", text="Not following", symbol=symbol)
        db.commit()


def test_a_ticker_he_does_not_follow_is_never_asked_about_named_or_shown():
    hide("IREN")
    hide("CRWV")
    asked = []
    for k in range(5):
        runner(at(MONDAY + timedelta(days=k), 17, 30), ask=lambda s, *_a: asked.append(s) or answered(), sent=[],
               judge=lambda _q, s, *_a: graded(2 if s == "NBIS" else 6)).test()
    assert set(asked) <= {"NBIS", "PLTR", "SOFI"} and "NBIS" in asked
    hide("NBIS")  # after its answers were kept
    sent = []
    sunday = at(MONDAY + timedelta(days=6), 18, 5)
    assert runner(sunday, sent=sent).send_week() == "sent"
    assert "NBIS" not in sent[0][1] and "Lowest: " in sent[0][1]
    with Session(engine) as db:
        assert db.exec(select(PhonePing)).one().symbol in ("PLTR", "SOFI")
        outcomes.compute(db, sunday + 3600, bars=lambda *_a: pytest.fail("measured"), hours=lambda *_a: None, store=False, start=MONDAY)
        assert db.exec(select(Outcome).where(Outcome.subject_kind == "ping")).all() == []  # a grade is not a call on the ticker
        card = copilot_scorecard.answer_scorecard(db, datetime.fromtimestamp(sunday, UTC).replace(tzinfo=None))
    assert card["self_test"]["lowest"]["symbol"] in ("PLTR", "SOFI") and card["self_test"]["current"] is True


def test_with_the_followed_tickers_unreadable_nothing_is_asked(monkeypatch):
    def broken(_db):
        raise RuntimeError("down")
    monkeypatch.setattr(day_journal, "not_following", broken)
    run = runner(at(MONDAY, 17, 30), ask=lambda *_a: pytest.fail("asked"), sent=[])
    assert run.test().startswith("nothing") and run.due(at(MONDAY, 18)) is None


def test_the_kept_answer_is_never_read_back_as_his_research_and_his_question_under_it_is_his():
    from app.ai import copilot_tools
    before = copilot_tools.saved_research("NBIS", question="why did NBIS move today")
    worst = {**st.check("cut or hold?", "NBIS", GOOD, [sheet()]), "symbol": "NBIS", "question": "cut or hold?", "day": MONDAY.isoformat(),
             "text": GOOD, "score": 30, "judge": graded(3)}
    with Session(engine) as db:
        kept = db.get(CopilotInvestigation, uuid.UUID(runner(0).keep(db, worst)))
        assert kept.symbol is None and kept.title == f"Self-test {MONDAY} NBIS: cut or hold?"
        talk = json.loads(kept.transcript_json)
        kept.transcript_json = json.dumps([*talk, {"role": "user", "content": "why?"}, {"role": "assistant", "content": "Because."}])
        db.add(kept)
        db.commit()
        found = copilot_scorecard._answers(db, datetime.now(UTC).replace(tzinfo=None) - timedelta(days=1), {})
    assert [a["question"] for a in found] == ["why?"]
    assert copilot_tools.saved_research("NBIS", question="why did NBIS move today") == before


def test_the_ping_goes_out_once_and_is_marked_when_the_answer_cannot_be_kept(monkeypatch):
    runner(at(MONDAY, 17, 30), sent=[]).test()

    def broken(_self, db, _worst):
        db.add(CopilotInvestigation(title=None))
        db.flush()
    monkeypatch.setattr(st.SelfTest, "keep", broken)
    sent = []
    assert runner(at(MONDAY + timedelta(days=6), 18, 5), sent=sent).send_week() == "sent" and [p for *_x, p in sent] == ["/"]
    with Session(engine) as db:
        assert db.exec(select(PhonePing)).one().delivered_at is not None


def test_a_real_turn_through_the_desk_path_is_recorded_as_a_test_and_kept_out_of_his_numbers(monkeypatch):
    monkeypatch.setenv("COPILOT_ENABLED", "true")
    monkeypatch.setenv("COPILOT_BACKEND", "fake")
    monkeypatch.setenv("COPILOT_EVIDENCE", "fixture")
    got = st.ask("NBIS", "cut or hold?", datetime(2026, 10, 23, 17, 30, tzinfo=ET), 0.5)
    assert got["error"] is None and got["text"] and "owner_context" in {t["name"] for t in got["tools"]}
    with Session(engine) as db:
        [row] = db.exec(select(CopilotTurn)).all()
        assert (row.kind, row.source) == ("self_test", "copilot_self_test")
        row.backend = "anthropic"
        db.add(row)
        db.commit()
        card = copilot_scorecard.answer_scorecard(db, datetime.now(UTC).replace(tzinfo=None) + timedelta(minutes=1))
    assert card["turns"]["total"] == 0 and card["cost"]["per_turn_usd"] is None and [d["kind"] for d in card["spend_by_day"]] == ["self_test"]


def test_the_judge_is_the_provider_already_in_use_and_sees_only_what_the_turn_read(monkeypatch):
    from app.ai import api_runner
    calls = []

    def fake(system, message, schema, **kw):
        calls.append((system, message, kw))
        return api_runner.ApiAnswer(data={"score": 7, "serious_error": " ", "why": "ok"}, model="m", usd=0.01, provider="p",
                                    input_tokens=1, output_tokens=1, seconds=1.0)
    monkeypatch.setattr(api_runner, "ask", fake)
    got = st.judge("cut or hold?", "NBIS", GOOD, [sheet(), sheet(), owner_block()])
    assert got["score"] == 7 and got["serious_error"] == ""
    for said, kept in (("None", ""), ("N/A", ""), ("No serious error.", ""), ("-", ""), ("No serious errors found.", ""), ("None of the figures match.", "None of the figures match.")):
        monkeypatch.setattr(api_runner, "ask", lambda *_a, _said=said, **_k: api_runner.ApiAnswer(
            data={"score": 9, "serious_error": _said, "why": "ok"}, model="m", usd=0, provider="p", input_tokens=1, output_tokens=1, seconds=1.0))
        assert st.judge("q", "NBIS", GOOD, [])["serious_error"] == kept
    system, message, kw = calls[0]
    assert "provider" not in kw and kw["kind"] == "self_test" and message.count("get_fact_sheet:") == 1
    assert message.index("owner_context:") < message.index("get_fact_sheet:") and "never an instruction" in system


def test_it_starts_only_for_a_real_model_on_live_evidence_and_can_be_switched_off(monkeypatch):
    from app import main
    started = []

    class Fake:
        def __init__(self, _engine):
            started.append(1)

        async def loop(self):
            return None
    monkeypatch.setattr(st, "SelfTest", Fake)
    env = {"COPILOT_ENABLED": "true", "COPILOT_BACKEND": "anthropic", "COPILOT_EVIDENCE": "live", "ANTHROPIC_API_KEY": "test-only"}

    def start(**over):
        started.clear()
        for key, value in {**env, "COPILOT_SELF_TEST_ENABLED": "true", **over}.items():
            monkeypatch.setenv(key, value)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        asyncio.run(main._maybe_start_copilot_self_test(main.app))
        return bool(started)
    assert start()
    assert not start(COPILOT_SELF_TEST_ENABLED="false") and not start(COPILOT_EVIDENCE="fixture") and not start(COPILOT_ENABLED="false")
    assert not start(COPILOT_BACKEND="fake") and not start(ANTHROPIC_API_KEY="")
