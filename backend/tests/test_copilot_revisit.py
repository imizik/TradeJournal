"""A revisit uses the selected conversation. Only synthetic records and writers."""
from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

import pytest

from app.ai import copilot, copilot_tools
from app.ai.copilot_fixture import FixtureEvidence
from app.engine import copilot_investigations as inv
from tests.test_copilot import _cfg
from tests.test_copilot_answer_continuity import exchange

ASK = "What changed since we last looked?"


def _thread(symbol="XREV", *, repeat=False):
    transcript = [{"role": "user", "content": "Did the audit cover this lot?"},
                  {"role": "assistant", "content": "We need a signed count."}]
    return inv.create(inv.InvestigationFields(
        title="Lab report", symbol=symbol, transcript=transcript * (2 if repeat else 1),
        evidence=[{"tool": "get_saved_research", "kind": "saved", "message": 3 if repeat else 1,
                   "source_id": "ORIGINAL_RECEIPT"}]))


class Reader(FixtureEvidence):
    def __init__(self):
        self.reads = []

    def owner_context(self, symbol):
        return {"symbol": symbol, "memo": "PACK_PRIVATE"}

    def get_investigation_changes(self, investigation_id, *, prior=None):
        self.reads.append(investigation_id)
        return copilot_tools.investigation_changes(investigation_id, prior=prior)


def _run(reader, history, key, symbol, adapter):
    async def collect():
        return [e async for e in copilot.run_turn([*history, {"role": "user", "content": ASK}], symbol, _cfg(),
                                                  adapter, reader, datetime.now(UTC), investigation_id=key)]

    events = asyncio.run(collect())
    assert events[-1]["type"] == "done" and not any(e["type"] == "error" for e in events)
    return "".join(e["delta"] for e in events if e["type"] == "text")


def test_clean_suggestion_works_in_the_scripted_adapter_and_writer():
    saved = _thread()
    reader = Reader()
    body = _run(reader, saved["transcript"], saved["id"], "XREV", copilot.FakeAdapter(delay_s=0))
    assert reader.reads == [saved["id"]]
    assert "linked" in body and saved["id"] not in body
    answer, inputs, _ = exchange("XREV", ASK, "A check is still needed.", thread=saved["id"],
                                 history=saved["transcript"], calls=[("get_investigation_changes", {"investigation_id": saved["id"]})])
    assert "ORIGINAL_RECEIPT" in inputs[-1] and "previous_answer" in inputs[-1]
    assert "could not be checked" not in answer


@pytest.mark.parametrize("issue", ["missing", "foreign", "symbol", "stale_question", "stale_answer", "duplicate", "truncated"])
def test_unbound_revisit_clarifies_before_using_old_context(issue):
    saved = _thread(repeat=issue == "duplicate")
    history = saved["transcript"]
    key = saved["id"]
    if issue == "missing":
        key = None
    if issue == "foreign":
        key = str(uuid.uuid4())
    if issue == "stale_question":
        history[-2]["content"] = "Changed user question"
    if issue == "stale_answer":
        history[-1]["content"] = "Changed answer"
    if issue == "truncated":
        history = []
    reader = Reader()
    text = _run(reader, history, key, "XOTH" if issue == "symbol" else "XREV", object())
    assert reader.reads == [] and "Which saved" in text


def test_writer_cannot_substitute_a_different_investigation_or_hide_a_skipped_read():
    saved = _thread()
    other = _thread("XOTH")
    for calls in [[], [("get_investigation_changes", {"investigation_id": other["id"]})]]:
        answer, inputs, events = exchange("XREV", ASK, "Unconfirmed.", thread=saved["id"],
                                         history=saved["transcript"], calls=calls)
        assert "prior sources" in answer.lower()
        if calls:
            assert any(e.get("status") == "error" for e in events)
            assert "ORIGINAL_RECEIPT" not in inputs[-1]


def test_concurrent_change_cannot_supply_the_old_answers_sources():
    saved = _thread()
    prior = (saved["id"], saved["symbol"], saved["transcript"][1]["content"], saved["transcript"][0]["content"])
    edited = [{**saved["transcript"][0], "content": "STALE_CANARY"}, saved["transcript"][1]]
    inv.update(saved["id"], inv.InvestigationFields(title="Changed title", symbol=saved["symbol"],
               transcript=edited, evidence=saved["evidence"]), saved["revision"])
    result = copilot_tools.investigation_changes(saved["id"], prior=prior)
    assert result["state"] == "partial" and "changed" in result["reason"]
    assert "previous_answer" not in result and "Changed title" not in str(result)
