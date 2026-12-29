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
from tests.test_copilot_answer_continuity import exchange, report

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


def _run(reader, history, key, symbol, adapter, *, text=ASK, **kwargs):
    async def collect():
        return [e async for e in copilot.run_turn([*history, {"role": "user", "content": text}], symbol, _cfg(),
                                                  adapter, reader, datetime.now(UTC), investigation_id=key, **kwargs)]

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


@pytest.mark.parametrize("status", ["unavailable", "partial", "stale", None, "ok"])
def test_previous_receipt_is_not_a_fresh_read(status):
    saved = _thread()
    refs = saved["evidence"]
    refs[0].update(state=status)
    saved = inv.update(saved["id"], inv.InvestigationFields(title="Read check", symbol="XREV",
                       transcript=saved["transcript"], evidence=refs), saved["revision"])
    answer, _, _ = exchange("XREV", ASK, "The count still holds.", thread=saved["id"],
                             history=saved["transcript"], calls=[("get_investigation_changes",
                                                                 {"investigation_id": saved["id"]})])
    assert "current report" in answer and ("prior sources" in answer) == (status != "ok")


def test_generic_revisit_retrieves_old_relevant_correction_among_newer_distractions():
    symbol = "X" + uuid.uuid4().hex[:7].upper()
    original = "K-21 received 17 devices."
    correction = "Corrected K-21 received 14 devices."
    report(symbol, original, title="K-21 register", days=8)
    report(symbol, correction, title="K-21 correction", days=7)
    for i in range(4):
        report(symbol, "Unrelated lot B-45. OTHER_CANARY", title="What changed since last time?", days=i + 1)
    saved = inv.create(inv.InvestigationFields(title="Receipts", symbol=symbol,
        transcript=[{"role": "user", "content": "How many K-21 devices?"},
                    {"role": "assistant", "content": original}],
        evidence=[{"message": 1, "tool": "get_saved_research", "kind": "saved", "state": "ok"}]))
    answer, inputs, _ = exchange(symbol, ASK, "I need to check the issuer.", thread=saved["id"],
        history=saved["transcript"], calls=[("get_investigation_changes", {"investigation_id": saved["id"]}),
                                           ("get_saved_research", {"symbol": symbol})])
    assert correction in inputs[-1] and "OTHER_CANARY" not in inputs[-1]
    assert "prior sources" not in answer.lower()


def test_an_edited_revisit_cannot_skip_saved_exchange_validation():
    saved = _thread()
    history = saved["transcript"]
    history[-1]["content"] = "Edited outside the active conversation."
    reader = Reader()
    text = _run(reader, history, saved["id"], "XREV", object(),
                text="What changed since we last looked, especially corrections?", revisit=True)
    assert reader.reads == [] and "Which saved" in text


@pytest.mark.parametrize("correction", [
    "The signed amendment replaces the K-21 count with 92 devices.",
    "The lab corrected K-21 to 92 devices.",
])
def test_model_cannot_make_an_omitted_correction_disappear(correction):
    symbol = "X" + uuid.uuid4().hex[:7].upper()
    original = "K-21 received 96 devices."
    past = report(symbol, original, title="K-21 register")
    report(symbol, correction, title="K-21 revision")
    saved = inv.create(inv.InvestigationFields(title="Question", symbol=symbol,
        transcript=[{"role": "user", "content": "What happened to K-21?"},
                    {"role": "assistant", "content": original}],
        evidence=[{"message": 1, "tool": "get_saved_research", "kind": "saved", "state": "ok"}]))
    for header in ("", f"SOURCE {past} | SUPPORT | {original}\n"):
        answer, _, _ = exchange(symbol, ASK, header + "Holds. The count is 96.", thread=saved["id"],
            history=saved["transcript"], calls=[("get_investigation_changes", {"investigation_id": saved["id"]}),
                                               ("get_saved_research", {"symbol": symbol})])
        assert answer.startswith("Holds.") and "omitted" in answer
        assert correction in answer and "Reported in" not in answer


def test_context_only_citation_does_not_negate_the_deciding_passage():
    symbol = "X" + uuid.uuid4().hex[:7].upper()
    register = "K-21 received 96 devices."
    sent = "K-21 dispatched 98 devices."
    first = report(symbol, register)
    second = report(symbol, sent)
    answer, _, _ = exchange(symbol, "How many for K-21?",
        f"SOURCE {first} | SUPPORT | {register}\nSOURCE {second} | GAP | {sent}\n96 received. 98 is the dispatch count.",
        calls=[("get_saved_research", {"symbol": symbol})])
    assert register in answer and sent in answer
    assert "These passages are insufficient support." not in answer
    assert "context only" in answer.lower() and "Interpretation unverified" in answer


def test_second_revisit_uses_the_verified_passage_after_the_question_becomes_generic():
    symbol = "X" + uuid.uuid4().hex[:7].upper()
    original = "K-21 received 96 devices."
    key = report(symbol, original, slug="B-45", title="K-21 signed register", days=8)
    for i in range(4):
        report(symbol, "Other lot B-45. DISTRACTION", title="What changed since the last check?", days=i + 1)
    saved = inv.create(inv.InvestigationFields(title="First visit", symbol=symbol,
        transcript=[{"role": "user", "content": "How many K-21 devices were received?"},
                    {"role": "assistant", "content": "The signed register will settle it."}],
        evidence=[{"message": 1, "tool": "get_saved_research", "kind": "saved", "state": "ok"}]))
    calls = [("get_investigation_changes", {"investigation_id": saved["id"]}),
             ("get_saved_research", {"symbol": symbol})]
    answer, inputs, events = exchange(symbol, ASK, f"SOURCE {key} | SUPPORT | {original}\n96 received. Exclude B-45.",
                                    thread=saved["id"], history=saved["transcript"], calls=calls)
    assert original in inputs[-1] and "DISTRACTION" not in inputs[-1]
    updated = inv.update(saved["id"], inv.InvestigationFields(title="First visit", symbol=symbol,
        transcript=[*saved["transcript"], {"role": "user", "content": ASK},
                    {"role": "assistant", "content": answer,
                     "metrics": {"turn_id": events[-1]["turn_id"], "tools": ["get_saved_research"]}}],
        evidence=[*saved["evidence"], {"message": 3, "tool": "get_saved_research", "kind": "saved", "state": "ok"}]),
        saved["revision"])
    assert updated["transcript"][-1]["claims"][0]["record_id"] == key
    correction = "Lab corrected the K-21 total to 92 devices."
    newer = report(symbol, correction, title="Updated lab register", days=7)
    for header in ("", f"SOURCE {newer} | SUPPORT | Unfaithful paraphrase\n"):
        reply, seen, _ = exchange(symbol, ASK, header + "Holds. The count remains 96.",
                                  thread=saved["id"], history=updated["transcript"], calls=calls)
        assert "DISTRACTION" not in seen[-1] and original in seen[-1] and correction in seen[-1]
        assert "Possible correction" in reply and "current report for that comparison" not in reply
        if header:
            assert "Unmatched citation" in reply and correction not in reply and "Unfaithful paraphrase" not in reply
        else:
            assert correction in reply
