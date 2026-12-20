"""Selected-provider contract. Simulated transport and fixture evidence only."""
import asyncio
import json
import subprocess
from datetime import datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from app.ai import api_runner, copilot, copilot_spend, openai_api, providers, research_job, shadow_turn
from app.ai.copilot_fixture import FixtureEvidence
from app.engine import practice_agent
from app.main import app
from scripts import leak_replay, strategy_factory
from tests.test_leak_replay import _moments
from tests.test_research_job import ARTICLE, _assessment

NOW = datetime(2026, 10, 23, 11, 12)
SCHEMA = {"type": "object", "properties": {"result": {"enum": ["yes", "no"]}}, "required": ["result"]}


def text(value):
    return {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": value}]}


def call(name, args, cid="call1"):
    return {"type": "function_call", "call_id": cid, "name": name, "arguments": json.dumps(args)}


def result(*items, status="completed", model=providers.SOL):
    return {"status": status, "model": model, "output": list(items),
            "usage": {"input_tokens": 1000, "input_tokens_details": {"cached_tokens": 300, "cache_write_tokens": 100},
                      "output_tokens": 100}}


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("COPILOT_ENABLED", "true")
    monkeypatch.setenv("COPILOT_BACKEND", "anthropic")  # existing live install
    monkeypatch.setenv("ANTHROPIC_API_KEY", "claude-test-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "openai-test-secret")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://proxy.invalid")
    monkeypatch.setattr(copilot_spend, "monthly_status", lambda: (False, 0., 10.))


def test_switch_is_owner_wide_and_fails_closed_after_key_loss(keys, monkeypatch):
    with TestClient(app) as client:
        settings = client.get("/copilot/provider")
        assert settings.json() == {"provider": "openai", "configured": {"openai": True, "anthropic": True}}
        assert "secret" not in settings.text
        cfg = copilot.settings()
        assert cfg.backend == "openai" and cfg.model == providers.SOL and cfg.backends == ("openai", "anthropic")
        assert cfg.models == (providers.SOL, providers.LUNA)
        assert client.post("/copilot/chat", json={"messages": [{"role": "user", "content": "x"}],
                                                  "model": "claude-sonnet-5-5"}).status_code == 422
        assert client.put("/copilot/provider", json={"provider": "anthropic"}).status_code == 200
        assert copilot.settings().backend == "anthropic"
        assert providers.PREFERENCE.read_text().strip() == "anthropic"
        assert client.put("/copilot/provider", json={"provider": "bad"}).status_code == 422
        assert client.put("/copilot/provider", json={"provider": "openai", "key": "x"}).status_code == 422
        monkeypatch.delenv("ANTHROPIC_API_KEY")
        assert not api_runner.configured()
        with pytest.raises(api_runner.ApiUnavailable, match="ANTHROPIC_API_KEY"):
            api_runner.ask("s", "q", SCHEMA)
        assert client.put("/copilot/provider", json={"provider": "anthropic"}).status_code == 409
        assert client.put("/copilot/provider", json={"provider": "openai"}).status_code == 200
        monkeypatch.setenv("COPILOT_BACKEND", "fake")
        assert copilot.settings().backend == "fake" and api_runner.configured()
        monkeypatch.setenv("COPILOT_ENABLED", "false")
        assert client.get("/copilot/provider").json()["provider"] == "openai"
        assert not client.get("/copilot/status").json()["enabled"]


def test_structured_asks_price_cache_pin_key_and_route_small_jobs(keys, monkeypatch):
    sent = []
    def send(self, request, **kw):
        assert str(request.url) == openai_api.URL and request.headers["authorization"] == "Bearer openai-test-secret"
        body = json.loads(request.content)
        sent.append(body)
        return httpx.Response(200, json=result(text('{"result":"yes"}'), model=body["model"]))
    monkeypatch.setattr(httpx.Client, "send", send)
    rows = []
    monkeypatch.setattr(copilot_spend, "record", lambda metrics, **kwargs: rows.append((metrics, kwargs)))
    out = api_runner.ask("system", "question", SCHEMA)
    assert out.data == {"result": "yes"} and out.author == "gpt-6.2-sol through the OpenAI API"
    assert out.input_tokens == 1000 and out.usd == .00248
    assert sent[0]["store"] is False and sent[0]["text"]["format"]["strict"]
    assert sent[0]["text"]["format"]["schema"]["properties"]["result"]["type"] == "string"
    assert api_runner.ask("s", "m", SCHEMA, model="claude-haiku-5-5").model == providers.LUNA
    strategy_factory.claude_proposer("system", "weekly brief")
    assert rows[-1][1]["source"] == "strategy_factory" and sent[-1]["max_output_tokens"] == 64000
    assert sent[-1]["reasoning"] == {"effort": "high"}
    assert all(row["backend"] == "api_background" and row["cost_usd"] > 0 for row, _ in rows)


def test_monthly_and_daily_caps_cover_openai(keys, monkeypatch):
    monkeypatch.setattr(copilot_spend, "spent_today", lambda: 100.)
    monkeypatch.setattr(copilot_spend, "record_refused", lambda **kw: None)
    with TestClient(app) as client:
        assert client.post("/copilot/chat", json={"messages": [{"role": "user", "content": "x"}]}).status_code == 429
    monkeypatch.setattr(copilot_spend, "monthly_status", lambda: (True, 10., 10.))
    with pytest.raises(api_runner.ApiUnavailable, match="budget"):
        api_runner.ask("s", "q", SCHEMA)
    assert asyncio.run(shadow_turn.decide({}, {}, NOW))["error"]["code"] == "monthly_budget"
    assert copilot_spend.BILLING["openai"] == "api"


@pytest.mark.parametrize("response", [httpx.Response(401, text="secret"), httpx.Response(307, headers={"Location": "https://proxy.invalid"}),
                                      httpx.Response(200, json=result(text("{}"), status="incomplete")),
                                      httpx.Response(200, json=result({"type": "message", "content": [{"type": "refusal"}]}))])
def test_no_cross_provider_retry_or_body_disclosure(keys, monkeypatch, response):
    monkeypatch.setattr(httpx.Client, "send", lambda *a, **kw: response)
    with pytest.raises(api_runner.ApiCallFailed) as exc:
        api_runner.ask("s", "q", SCHEMA)
    assert "secret" not in str(exc.value)


def transport(monkeypatch, *answers):
    sent = []
    async def send(self, request, **kw):
        assert str(request.url) == openai_api.URL and request.headers["authorization"] == "Bearer openai-test-secret"
        body = json.loads(request.content)
        sent.append(body)
        response = answers[len(sent) - 1]
        if body.get("stream"):
            events = [{"type": "response.output_text.delta", "delta": p["text"]} for i in response["output"]
                      if i["type"] == "message" for p in i["content"]]
            events.append({"type": "response.completed", "response": response})
            return httpx.Response(200, text="".join(f"data: {json.dumps(e)}\n\n" for e in events))
        return httpx.Response(200, json=response)
    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    return sent


def test_bad_streamed_tool_arguments_still_charge_the_completed_round(keys, monkeypatch):
    sent = transport(monkeypatch, result(call("get_quotes", {"symbols": ["NBIS"]}), call("get_quotes", [], "call2")))
    async def run():
        cfg = copilot.settings()
        adapter = copilot.adapter_for(cfg)
        try:
            return [e async for e in copilot.run_turn([{"role": "user", "content": "question"}], None, cfg, adapter,
                                                       FixtureEvidence(), NOW)]
        finally:
            await adapter.aclose()
    events = asyncio.run(run())
    assert len(sent) == 1 and not any(e.get("name") == "get_quotes" for e in events)
    assert events[-2]["code"] == "model_output"
    assert events[-1]["metrics"]["cost_usd"] == .00248
    assert events[-1]["metrics"]["rounds"] == 1


def test_stream_keeps_screenshots_tool_results_and_private_reasoning_separate(keys, monkeypatch):
    reasoning = {"type": "reasoning", "encrypted_content": "sealed", "summary": []}
    sent = transport(monkeypatch, result(reasoning, call("get_quotes", {"symbols": ["NBIS"]})), result(text("answer")))
    image = {"type": "image", "source": {"media_type": "image/jpeg", "data": "abcd"}}
    async def run():
        cfg = copilot.settings()
        adapter = copilot.adapter_for(cfg)
        try:
            return [e async for e in copilot.run_turn([{"role": "user", "content": "question"}], None, cfg, adapter,
                                                       FixtureEvidence(), NOW, images=[image], web=True)]
        finally:
            await adapter.aclose()
    events = asyncio.run(run())
    assert "sealed" not in json.dumps(events) and "abcd" not in json.dumps(events)
    assert any(e["type"] == "text" and e["delta"] == "answer" for e in events)
    assert sent[0]["input"][0]["content"][0]["image_url"].endswith("abcd")
    assert all(t["name"] != "web_search" for t in sent[0]["tools"])
    assert reasoning in sent[1]["input"]
    assert any(i.get("type") == "function_call_output" and i["call_id"] == "call1" for i in sent[1]["input"])
    assert events[-1]["metrics"]["cost_usd"] == .00496 and events[-1]["metrics"]["backend"] == "openai"


def web():
    return {"type": "web_search_call", "status": "completed", "id": "ws1",
            "action": {"type": "search", "queries": ["q"], "sources": [{"type": "url", "url": ARTICLE}]}}


def test_desk_search_is_query_only_and_billed_with_links(keys, monkeypatch):
    class Live(FixtureEvidence):
        label = "live"
    sent = transport(monkeypatch, result(call("web_search", {"query": "q"})), result(web(), text("news"), model=providers.LUNA),
                     result(text("answer")))
    async def run():
        cfg = copilot.settings()
        adapter = copilot.adapter_for(cfg)
        try:
            return [e async for e in copilot.run_turn([{"role": "user", "content": "private"}], None, cfg, adapter, Live(), NOW, web=True)]
        finally:
            await adapter.aclose()
    events = asyncio.run(run())
    assert sent[1]["input"] == "q" and sent[1]["max_tool_calls"] == 1 and sent[1]["reasoning"]["effort"] == "none"
    assert all(t["type"] == "function" for t in sent[0]["tools"])
    assert sent[1]["tools"][0]["filters"]["blocked_domains"] == list(copilot.WEB_BLOCKED_DOMAINS)
    assert any(e.get("links", [{}])[0].get("url") == ARTICLE for e in events)
    assert .01496 < events[-1]["metrics"]["cost_usd"] < .016


def test_research_has_verified_sources_and_shadow_has_no_web(keys, monkeypatch):
    sent = transport(monkeypatch, result(web(), call("get_group_comparison", {"symbol": "NBIS"})),
                     result(call("submit_answer", _assessment())), result(call("submit_answer", {"decision": "skip", "reason": "x", "plan": None})))
    job = research_job.run("Why?", ["NBIS"], FixtureEvidence(), now=NOW, save=False)
    assert job["status"] == "ok" and job["checks"]["unseen_citations"] == []
    assert job["metrics"]["cost_usd"] == .01496 and job["web"]["searches"] == 1
    assert sent[0]["max_tool_calls"] == 8 and sent[1]["max_tool_calls"] == 7
    assert "get_paper_book" not in [t.get("name") for t in sent[0]["tools"]]
    out = asyncio.run(shadow_turn.decide({"symbols": ["NBIS"]}, {}, NOW, evidence=FixtureEvidence()))
    assert out["answer"]["decision"] == "skip" and out["model"] == providers.SOL
    assert all(t["type"] == "function" for t in sent[2]["tools"])


def test_practice_child_gets_only_selected_key(keys, monkeypatch):
    def run(command, **kwargs):
        env = kwargs["env"]
        assert env["OPENAI_API_KEY"] == "openai-test-secret"
        assert not {"ANTHROPIC_API_KEY", "DATABASE_URL", "OPENAI_BASE_URL"} & env.keys()
        return subprocess.CompletedProcess(command, 0, stdout="{}")
    monkeypatch.setattr(subprocess, "run", run)
    assert practice_agent.invoke({}, {"provider": "openai", "timeout_seconds": 2}) == {}


def test_openai_batch_upload_collect_and_billing(keys, tmp_path):
    def handle(request):
        if request.url.path == "/v1/files":
            assert b"/v1/responses" in request.content and b"gpt-6.2-sol" in request.content
            return httpx.Response(200, json={"id": "file-a"})
        if request.url.path == "/v1/batches":
            return httpx.Response(200, json={"id": "batch_1"})
        if request.url.path == "/v1/batches/batch_1":
            return httpx.Response(200, json={"status": "completed", "output_file_id": "file-b"})
        assert request.url.path == "/v1/files/file-b/content"
        return httpx.Response(200, json={"custom_id": "m0", "response": {"status_code": 200, "body": result(text('{"call":"cut"}'))}})
    with httpx.Client(base_url="https://api.openai.com", transport=httpx.MockTransport(handle)) as client:
        manifest = leak_replay.submit(client, _moments(1), 20, out_dir=tmp_path, provider="openai")
        assert manifest["provider"] == "openai"
        report = leak_replay.collect(client, "batch_1", out_dir=tmp_path)
        assert report["unanswered"] == 0 and report["cost_usd"] == .00124
