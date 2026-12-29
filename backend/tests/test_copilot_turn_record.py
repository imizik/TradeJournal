"""One ``copilot_turn`` row per model turn, with what it was for and how it went (docs/copilot-lab.md § What every turn
records), and the saved conversation linking itself to its turns. Offline: the scripted model and a stubbed client."""
import asyncio
import json
import time
import uuid
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, delete, select

from app.ai import copilot, copilot_spend
from app.ai.copilot_fixture import FixtureEvidence
from app.database import engine
from app.main import app
from app.models import CopilotInvestigation, CopilotTurn
from tests.test_copilot import NOW, _cfg, _frames


@pytest.fixture(autouse=True)
def clean():
    with Session(engine) as db:
        db.exec(delete(CopilotTurn))
        db.exec(delete(CopilotInvestigation))
        db.commit()
    yield


def _rows() -> list[CopilotTurn]:
    with Session(engine) as db:
        return db.exec(select(CopilotTurn).order_by(CopilotTurn.started_at)).all()


def _rows_once_written(count: int, timeout: float = 5.0) -> list[CopilotTurn]:
    """A turn served by the live app writes its row on the default executor after the stream ends; wait for it."""
    deadline = time.monotonic() + timeout
    while len(rows := _rows()) < count and time.monotonic() < deadline:
        time.sleep(0.02)
    return rows


def _collect(gen):
    async def go():
        return [e async for e in gen]
    return asyncio.run(go())


def test_a_desk_turn_writes_one_row_with_its_kind_tools_and_timings_and_the_done_event_names_it():
    turn = copilot_spend.recorded_turn([{"role": "user", "content": "Is NBIS lagging its group?"}], "NBIS", _cfg(), copilot.FakeAdapter(0),
                                       FixtureEvidence(), NOW, kind=None, source="desk")
    events = _collect(turn)
    done = next(e for e in events if e["type"] == "done")
    [row] = _rows()
    assert str(row.id) == done["turn_id"] and row.kind == "ask" and row.source == "desk" and row.symbol == "NBIS"
    names = json.loads(row.tool_names)
    assert names and "owner_context" not in names and "get_group_comparison" in names
    assert row.first_text_ms is not None and row.max_silence_ms is not None and row.cache_creation_input_tokens == 0
    assert row.effort == "medium" and row.evidence == "fixture" and row.error is None and row.billing == "none"
    timings = json.loads(row.timings)
    assert timings["owner_context"]["name"] == "owner_context" and set(timings["owner_context"]) == set(copilot_spend.CALL_KEYS) - {"symbol", "results"}
    assert [c["name"] for c in timings["tools"]] == names and all(c["ms"] is not None for c in timings["tools"])
    assert len(timings["rounds"]) == row.rounds and "tools_ms" in timings["rounds"][0] and "tools_ms" not in timings["rounds"][-1]
    assert timings["prefetch"] == []


def test_timings_keep_the_split_bounded_and_none_when_nothing_ran():
    assert copilot_spend.timings_json({"backend": "fake", "usage": {}}) is None
    metrics = {"tool_calls": [{"name": "owner_context", "status": "ok", "ms": 900, "queue_ms": 1, "feed_wait_ms": 0, "feed_ms": 0},
                              {"name": "web_search", "status": "ok", "ms": None, "query": "nbis news"},
                              *({"name": "get_quotes", "status": "ok", "ms": 40, "queue_ms": 0, "feed_wait_ms": 300, "feed_ms": 30,
                                 "extra": "x"} for _ in range(60))],
               "rounds_ms": [{"model_ms": 2500, "tools_ms": 700}, {"model_ms": 6000}], "prefetch": ["get_quotes"]}
    out = json.loads(copilot_spend.timings_json(metrics))
    assert out["owner_context"] == {"name": "owner_context", "status": "ok", "ms": 900, "queue_ms": 1, "feed_wait_ms": 0, "feed_ms": 0}
    assert out["tools"][0] == {"name": "web_search", "status": "ok"}  # no query text, no null time
    assert len(out["tools"]) == copilot_spend.MAX_TOOL_NAMES and "extra" not in out["tools"][1]
    assert out["rounds"] == metrics["rounds_ms"] and out["prefetch"] == ["get_quotes"]



def test_a_fact_sheet_call_keeps_the_symbol_it_read():
    from app.ai import copilot
    event = {"name": "get_fact_sheet", "status": "ok", "ms": 900, "input": {"symbol": "amd"}, "timing": {"queue_ms": 0}}
    assert copilot.call_metrics(event) == {"name": "get_fact_sheet", "status": "ok", "ms": 900, "queue_ms": 0, "symbol": "AMD"}
    assert "symbol" not in copilot.call_metrics({**event, "name": "get_quotes"})  # other reads keep no input
    out = json.loads(copilot_spend.timings_json({"tool_calls": [copilot.call_metrics(event)]}))
    assert out["tools"] == [{"name": "get_fact_sheet", "status": "ok", "ms": 900, "queue_ms": 0, "symbol": "AMD"}]


@pytest.mark.parametrize("question,expected", [
    ("Review my week", "week_review"),
    ("Review this position: 00000000-0000-4000-8000-0000000000a1", "review"),
    ("Explain this candle: NBIS 5m at 10:40 ET", "moment"),
    ("Plan a trade: NBIS calls into the close", "plan"),
    ('Push back on "the group is confirming": CRWV is doing all of it', "pushback"),
    ("Which is better, the 10/30 calls or the 11/6 calls?", "compare"),
    ("What matters right now across my open positions, armed watches and open investigations? Say so.", "briefing"),
])
def test_the_kind_follows_the_question_the_tools_and_the_cards(question, expected):
    _collect(copilot_spend.recorded_turn([{"role": "user", "content": question}], "NBIS", _cfg(), copilot.FakeAdapter(0),
                                         FixtureEvidence(), NOW, kind=None, source="desk"))
    assert [r.kind for r in _rows()] == [expected]


def test_kind_of_is_a_fixed_order():
    assert copilot_spend.kind_of("Push back on x", ["get_week_review"], [], "") == "pushback"
    assert copilot_spend.kind_of("x", ["get_trade_review", "get_moment"], ["trade_plan"], "") == "review"
    assert copilot_spend.kind_of("x", ["get_investigation_changes"], [], "") == "changes"
    assert copilot_spend.kind_of("x", [], ["trade_plan"], "Compare: a | b") == "plan"
    assert copilot_spend.kind_of("x", [], ["watch"], "Verdict: Unclear — H.\n\nCompare: a | b\nNeeds: x | y") == "compare"
    assert copilot_spend.kind_of("anything else", ["get_quotes"], [], "") == "ask"


@pytest.mark.parametrize("with_saved", [False, True])
@pytest.mark.parametrize("stop_after", ["draft", "text"])
def test_a_stopped_turn_is_recorded_with_its_cost_so_far(with_saved, stop_after):
    class Context(FixtureEvidence):
        def owner_context(self, symbol=None, bounded=True):
            data = super().owner_context(symbol, bounded)
            if not with_saved:
                data["investigations"]["investigations"] = []
            return data

    cfg = _cfg(backend="anthropic", key_configured=True)

    class Priced:
        model = "claude-sonnet-5-5"

        async def stream_round(self, system, messages, tools, allow_tools=True):
            yield "text", "Verdict: Hold — "
            yield "final", copilot.Round([{"type": "text", "text": "Verdict: Hold — H."}], "end_turn",
                                         {"input_tokens": 10_000, "output_tokens": 500, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}, self.model)

    async def stop_early():
        turn = copilot_spend.recorded_turn([{"role": "user", "content": "x"}], "NBIS", cfg, Priced(), Context(), NOW, kind=None, source="charts")
        async for event in turn:
            if event["type"] == stop_after:
                assert event["delta"].startswith("Verdict: Hold")
                break
        else:
            pytest.fail(f"Missing {stop_after} stream event")
        await turn.aclose()
        await asyncio.sleep(0.05)  # the row goes to the default executor

    asyncio.run(stop_early())
    [row] = _rows()
    assert row.error == "stopped" and row.source == "charts" and row.billing == "api"
    if stop_after == "text":
        # Only the committed answer arrives after this round's usage, whether the archive is empty or full.
        assert row.rounds == 1 and row.input_tokens == 10_000 and row.cost_usd > 0
    else:
        assert row.rounds == 0 and row.cost_usd == 0  # stopped before the first round's usage landed


def test_a_turn_that_ends_in_an_error_records_its_code():
    class Failing:
        model = "claude-sonnet-5-5"

        async def stream_round(self, system, messages, tools, allow_tools=True):
            raise copilot.CopilotError("api_rate_limit", "slow")
            yield  # pragma: no cover

    events = _collect(copilot_spend.recorded_turn([{"role": "user", "content": "x"}], None, _cfg(backend="anthropic", key_configured=True),
                                                  Failing(), FixtureEvidence(), NOW, kind=None, source="telegram"))
    assert [e["type"] for e in events][-2:] == ["error", "done"]
    [row] = _rows()
    assert row.error == "api_rate_limit" and row.source == "telegram" and row.symbol is None


def test_the_chat_route_records_source_and_investigation_and_refuses_past_the_cap_with_a_row(monkeypatch):
    monkeypatch.setenv("COPILOT_ENABLED", "true")
    monkeypatch.delenv("COPILOT_BACKEND", raising=False)
    monkeypatch.setattr(copilot, "adapter_for", lambda cfg: copilot.FakeAdapter(0))
    investigation = str(uuid.uuid4())
    with TestClient(app) as client:
        body = {"messages": [{"role": "user", "content": "Is NBIS lagging?"}], "symbol": "NBIS", "source": "radar", "investigation_id": investigation}
        frames = _frames(client.post("/copilot/chat", json=body).text)
        done = next(f for f in frames if f["type"] == "done")
        [row] = _rows_once_written(1)
        assert str(row.id) == done["turn_id"] and row.source == "radar" and str(row.investigation_id) == investigation
        assert client.post("/copilot/chat", json={**body, "source": "phone"}).status_code == 422
        assert client.post("/copilot/chat", json={**body, "investigation_id": "not-a-uuid"}).status_code == 422
        # Past the daily API budget: refused, and the refusal is a zero-cost row that never counts toward the budget.
        monkeypatch.setenv("COPILOT_BACKEND", "anthropic")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
        monkeypatch.setattr(copilot_spend, "spent_today", lambda session=None: 99.0)
        assert client.post("/copilot/chat", json=body).status_code == 429
    refused = _rows()[-1]
    assert refused.error == "daily_budget" and refused.cost_usd == 0 and refused.kind == "ask" and refused.source == "radar" and refused.rounds == 0


def test_saving_a_conversation_links_its_turns_once(monkeypatch):
    monkeypatch.setenv("COPILOT_ENABLED", "true")
    first = copilot_spend.record({"backend": "fake", "usage": {}, "cost_usd": 0, "rounds": 1}, "NBIS", kind="ask", source="desk")
    second = copilot_spend.record({"backend": "fake", "usage": {}, "cost_usd": 0, "rounds": 1}, "NBIS", kind="ask", source="desk")
    transcript = [{"role": "user", "content": "Q"}, {"role": "assistant", "content": "A", "metrics": {"model": "fake", "turn_id": str(first)}},
                  {"role": "user", "content": "Q2"}, {"role": "assistant", "content": "A2", "metrics": {"turn_id": str(second)}}]
    with TestClient(app) as client:
        made = client.post("/copilot/investigations", json={"title": "Linked", "transcript": transcript})
        assert made.status_code == 201 and made.json()["transcript"][1]["metrics"]["turn_id"] == str(first)
        saved = made.json()
        other = client.post("/copilot/investigations", json={"title": "Thief", "transcript": transcript})
        assert other.status_code == 201
        # An unknown turn id is fine (the row may be a stopped turn still being written); a malformed one is refused.
        ok = client.put(f"/copilot/investigations/{saved['id']}", json={"title": "Linked", "revision": 1, "transcript": [
            *transcript, {"role": "user", "content": "Q3"}, {"role": "assistant", "content": "A3", "metrics": {"turn_id": str(uuid.uuid4())}}]})
        assert ok.status_code == 200
        bad = client.post("/copilot/investigations", json={"title": "Bad", "transcript": [{"role": "assistant", "content": "A", "metrics": {"turn_id": "nope"}}]})
        assert bad.status_code == 422
    with Session(engine) as db:
        linked = {str(r.id): str(r.investigation_id) for r in db.exec(select(CopilotTurn)).all()}
    assert linked == {str(first): saved["id"], str(second): saved["id"]}  # the second investigation took nothing over


def test_record_keeps_its_old_shape_and_the_refusal_helper_writes_zero_cost():
    assert copilot_spend.record({"backend": "fake", "usage": {}, "cost_usd": 0.0}, "SPY") is not None
    copilot_spend.record_refused(kind="prep", source="prep", backend="anthropic", code="daily_budget")
    rows = _rows()
    assert [r.kind for r in rows] == [None, "prep"] and rows[1].error == "daily_budget" and rows[1].cost_usd == 0 and rows[1].billing == "api"
    assert copilot_spend.spent_today() == 0


def test_the_scheduled_senders_name_their_kind(monkeypatch):
    """The morning brief and the week review record ``prep`` and ``week_review``; the brief alone is refused past the cap."""
    from app.engine import premarket_prep
    monkeypatch.setenv("COPILOT_ENABLED", "true")
    monkeypatch.delenv("COPILOT_BACKEND", raising=False)
    monkeypatch.setattr(copilot, "adapter_for", lambda cfg: copilot.FakeAdapter(0))
    now = datetime(2026, 10, 26, 8, 30).timestamp()
    answer, error = premarket_prep._turn("Morning brief for 2026-10-26: NBIS 11/21 100C held.", now)
    assert error is None and answer
    events: list[dict] = []
    premarket_prep._turn("Review my week", now, events, kind="week_review")
    assert next(e for e in events if e["type"] == "done")["turn_id"]
    assert [r.kind for r in _rows()] == ["prep", "week_review"] and [r.source for r in _rows()] == ["prep", "week_review"]
    monkeypatch.setenv("COPILOT_BACKEND", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setattr(copilot_spend, "spent_today", lambda session=None: 99.0)
    answer, error = premarket_prep._turn("Morning brief", now)
    assert answer == "" and "budget" in error and _rows()[-1].error == "daily_budget" and _rows()[-1].kind == "prep"


def test_a_follow_up_on_carried_evidence_runs_and_is_recorded_on_the_follow_up_model(monkeypatch):
    """COPILOT_FOLLOWUP_MODEL: a turn whose carry can still be served and that picked no model runs on it; an explicit
    pick, or a carry that cannot be served, keeps the turn's own model. The row records the model actually used."""
    monkeypatch.setenv("COPILOT_ENABLED", "true")
    monkeypatch.delenv("COPILOT_BACKEND", raising=False)
    monkeypatch.delenv("COPILOT_MODEL", raising=False)
    monkeypatch.delenv("COPILOT_MODELS", raising=False)
    monkeypatch.setenv("COPILOT_FOLLOWUP_MODEL", "claude-haiku-5-5")
    seen: list[str] = []

    def adapter_for(cfg):
        seen.append(cfg.model)
        adapter = copilot.FakeAdapter(0)
        adapter.model = cfg.model  # stands in for the API adapter, whose turns record the configured model
        return adapter

    monkeypatch.setattr(copilot, "adapter_for", adapter_for)
    first = [{"role": "user", "content": "Is the NBIS group confirming?"}]
    with TestClient(app) as client:
        assert client.get("/copilot/status").json()["followup_model"] == "claude-haiku-5-5"
        frames = _frames(client.post("/copilot/chat", json={"messages": first, "symbol": "NBIS"}).text)
        carry_id = next(f for f in frames if f["type"] == "done")["carry_id"]
        assert carry_id and seen == ["claude-sonnet-5-5"]
        _rows_once_written(1)
        follow = {"messages": first + [{"role": "assistant", "content": "It is."}, {"role": "user", "content": "And CRWV?"}],
                  "symbol": "NBIS", "carry_id": carry_id}
        done = next(f for f in _frames(client.post("/copilot/chat", json=follow).text) if f["type"] == "done")
        assert seen[-1] == "claude-haiku-5-5" and done["metrics"]["model"] == "claude-haiku-5-5"
        _rows_once_written(2)
        client.post("/copilot/chat", json={**follow, "model": "claude-sonnet-5-5"})  # the default, picked: still a follow-up
        assert seen[-1] == "claude-haiku-5-5"
        _rows_once_written(3)
        client.post("/copilot/chat", json={**follow, "model": "claude-opus-5-5"})  # the owner's pick wins
        assert seen[-1] == "claude-opus-5-5"
        _rows_once_written(4)
        client.post("/copilot/chat", json={**follow, "carry_id": "0" * 32})  # nothing was kept under that id
        assert seen[-1] == "claude-sonnet-5-5"
        _rows_once_written(5)
        client.post("/copilot/chat", json={"messages": first, "symbol": "NBIS", "carry_id": carry_id})  # a first turn
        assert seen[-1] == "claude-sonnet-5-5"
        _rows_once_written(6)
        monkeypatch.setenv("COPILOT_FOLLOWUP_MODEL", "off")
        client.post("/copilot/chat", json=follow)
        assert seen[-1] == "claude-sonnet-5-5"
    rows = _rows_once_written(7)
    assert [r.model for r in rows] == ["claude-sonnet-5-5", "claude-haiku-5-5", "claude-haiku-5-5", "claude-opus-5-5",
                                       "claude-sonnet-5-5", "claude-sonnet-5-5", "claude-sonnet-5-5"]
