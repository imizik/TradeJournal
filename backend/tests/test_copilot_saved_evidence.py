"""Synthetic saved evidence only. No provider access."""
import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlmodel import Session

from app.ai import copilot, copilot_sources as sources, copilot_tools as tools
from app.ai.copilot_fixture import FixtureEvidence
from app.database import engine
from app.engine import copilot_investigations as inv
from app.models import CopilotInvestigation
from tests.test_copilot import _cfg

QUESTION = "Check our October West depot report. Can we confirm 51?"
FIX = "Amendment X72 replaces F28. Correct final count 43."

def _saved(searches, text, symbol, *, pins=None):
    draft = sources.Answer()
    draft.feed(text, end=True)
    return sources.finish(draft, searches, symbol, pins if pins is not None else [])


def _render(rows, text):
    entries = [{"id": key, "source": "research_job" if row.get("findings") else "copilot", **row}
               for key, row in rows.items()]
    return _saved([{"symbol": "Q", "items": entries, "state": "ok"}], text, "Q")


def _evidence(answer):
    body, sep, note = answer.partition("\n\nEvidence note · ")
    assert sep and body and note and sep not in note
    return note


def _unverified(answer, claim):
    note = _evidence(answer)
    assert answer.startswith(claim) and claim not in note
    assert "unverified" in note.lower() or "No verified passage" in note
    return note


def _report(symbol, points, title="West closeout", **fields):
    return inv.save_research_result(title=title, symbol=symbol, findings={
        "summary": "F28 certified 51.", "counterpoints": points, **fields})


def test_atomic_findings_and_escaped_budget():
    for index in range(12):
        symbol = f"QFIX{index}"
        points = ["routine"] * 11
        points.insert(index, FIX)
        _report(symbol, points)
        out = tools.saved_research(symbol, question=QUESTION)
        assert out["state"] == "ok"
        assert out["items"][0]["findings"]["counterpoints"] == points
    for index, size in enumerate([440, 450, 460, 470, 480, 490, 500]):
        symbol = f"QBND{index}"
        _report(symbol, ["🙂" * size, FIX])
        out = tools.saved_research(symbol, question=QUESTION)
        assert json.loads(tools.bounded(out)) == out
        assert len(tools.bounded(out)) <= tools.MAX_RESULT_CHARS
        if out["state"] == "partial":
            assert out["issue"] == "size"
            assert "certified" not in str(out) and "incomplete_fields" in str(out)
        else:
            assert FIX in str(out)
    with pytest.raises(tools.ToolInputError):
        tools.validate("get_saved_research", {"symbol": "QFIX0", "question": "private"})


def test_relevance_at_scan_boundary_and_other_symbol():
    _report("QOTHER", ["WRONG_SOURCE"])
    _report("QHIST", [FIX])
    for rank in range(2, 52):
        _report("QHIST", [], title="North routine")
        if rank in {5, 6, 7, 50, 51}:
            out = tools.saved_research("QHIST", question=QUESTION)
            assert out["scanned"] == min(rank, 50)
            assert "WRONG_SOURCE" not in str(out)
            assert (FIX in str(out)) == (rank <= 50)
            assert out["more_exist"] == (rank == 51)
            if rank == 51:
                assert out["issue"] == "scan_limit"
            else:
                assert out["coverage"] == "filtered" and out["excluded"] == rank - 1
            assert out["state"] == ("ok" if rank <= 50 else "partial")


def test_reference_citation_request_keeps_scope_without_hiding_other_subjects():
    symbol = "QREFS"
    original = _report(symbol, [], "Kiln Q-82", summary="Q-82 records 48.")
    notice = _report(symbol, [], "Q82 disposition", summary="Q82 is void. Binding total 41.")
    ledger = _report(symbol, [], "East ledger", summary="Both records agree.")
    for n in range(6):
        _report(symbol, [], f"Kiln Q{90+n}", summary="Both records agree. See sources.")

    def search(question):
        return tools.saved_research(symbol, 5, question=question)

    for question in ("Q-82", "What about Q-82? Cite both records.", "Cite the sources for Q82.",
                     "Q-82, please cite both sources.", "Q-82, link both records.", "Q-82, show both records.",
                     "Q-82, include both references.", "Q-82, cite both of the records.", "Q-82, cite the two records.",
                     "Q-82 — cite all sources.", "Q-82 — what do the records say?"):
        result = search(question)
        assert result["state"] == "ok" and result["matched"] == 2
        assert {r["id"] for r in result["items"]} == {original["id"], notice["id"]}
    other = search("Compare Q-82 with East ledger. Cite both records.")
    assert ledger["id"] in {r["id"] for r in other["items"]}
    assert search("Kiln Q-82. Cite both records.")["issue"] == "match_limit"
    _report(symbol, [], "Archive", summary="Amendment voids prior tally.")
    assert search("What about Q-82? Cite both records.")["issue"] == "revision"


def test_reference_in_direct_result_recovers_scoped_neighbor_only():
    symbol = "QLINK"
    # Import order is not precedence. The disposition can arrive before the old certificate.
    notice = _report(symbol, [], "Q83 disposition", summary="W77 voids Q83. Binding total is 41.")
    original = _report(symbol, [], "West kiln certificate Q-83", summary="Q-83 records 48 accepted batches.")
    for code in ("Q38", "AQ83", "Q830", "Q-83B", "Q083", "W77", "Q83 / W77"):
        _report(symbol, [], f"{code} filing", summary=f"{code} unrelated.")
    _report(symbol, [], "Q83 directory", summary="Unrelated directory.")
    _report("QELSE", [], "Q83 disposition", summary="Q83 other collection.")
    inv.create(inv.InvestigationFields(title="Q83 private", symbol=symbol, transcript=[
        {"role": "user", "content": "Q83 private"}]))
    out = tools.saved_research(symbol, question="West kiln accepted batches")
    assert out["state"] == "ok"
    assert [r["id"] for r in out["items"]] == [original["id"], notice["id"]]
    assert "matched_by" not in out["items"][0]
    assert "Shared reference only" in out["items"][1]["matched_by"]
    assert "Q83 private" not in str(out)
    assert out["coverage"] == "filtered"
    # A lone title term is too weak to expand, even if repeated in the summary.
    weak = tools.saved_research(symbol, question="certificate")
    assert [r["id"] for r in weak["items"]] == [original["id"]]


def test_related_report_inclusive_cutoff_and_overflow():
    symbol, question = "QLDATE", "West kiln accepted batches"
    instant = datetime(2026, 10, 27, 8, tzinfo=UTC)
    for title, summary in [("West kiln certificate Q-83", "Q83 records 48 accepted batches."),
                           ("Q83 ledger", "W79 for Q83 reports 41. Neither takes precedence."),
                           ("Lights", "Routine."), ("Staffing", "Routine.")]:
        r = _report(symbol, [], title, summary=summary, citations=[{
            "url": "https://example.org/registry", "published_at": (
                instant if title == "Q83 ledger" else instant - timedelta(hours=1)).isoformat()}])
        with Session(engine) as db:
            row = db.get(CopilotInvestigation, uuid.UUID(r["id"]))
            row.created_at = row.updated_at = instant.replace(tzinfo=None) - timedelta(hours=1)
            db.commit()
    earlier = tools.saved_research(symbol, 2, instant - timedelta(microseconds=1), question=question)
    assert earlier["matched"] == 1 and "ledger" not in str(earlier)
    current = tools.saved_research(symbol, 2, instant, question=question)
    assert current["state"] == "ok"
    assert [r["title"] for r in current["items"]] == ["West kiln certificate Q-83", "Q83 ledger"]
    overflow = tools.saved_research(symbol, 1, instant, question=question)
    assert overflow["state"] == "partial" and overflow["issue"] == "match_limit"
    assert overflow["matched"] == 2 and overflow["more_exist"]


def test_two_conflicting_records_are_both_visible():
    _report("QCONT", ["Signed report 43"])
    _report("QCONT", ["Equal authority report 51"])
    for _ in range(6):
        _report("QCONT", [], title="North log")
    out = tools.saved_research("QCONT", question=QUESTION)
    assert out["matched"] == 2 and out["state"] == "ok"
    assert "Signed report 43" in str(out) and "Equal authority report 51" in str(out)
    limited = tools.saved_research("QCONT", limit=1, question=QUESTION)
    assert limited["state"] == "partial" and limited["issue"] == "match_limit"


def test_replay_hides_backdated_later_edits_and_future_publications():
    cutoff = datetime(2026, 10, 26, 12, tzinfo=UTC)
    for case in ["late", "edit", "publication", "ok"]:
        date = "2026-10-26T08:01:00-04:00" if case == "publication" else "2026-10-26T08:00:00-04:00"
        r = _report("QCUT", [case], title=case, evidence_at="2026-10-25T10:00:00Z",
                    citations=[{"url": "https://example.org/" + case, "published_at": date}])
        with Session(engine) as db:
            row = db.get(CopilotInvestigation, uuid.UUID(r["id"]))
            row.created_at = cutoff.replace(tzinfo=None) - timedelta(hours=1)
            if case == "late":
                row.created_at += timedelta(hours=2)
            row.updated_at = row.created_at + timedelta(hours=2) if case == "edit" else row.created_at
            db.commit()
        if case != "ok":
            assert tools.investigation_changes(r["id"], before=cutoff)["state"] == "unavailable"
    result = tools.saved_research("QCUT", before=cutoff, question=QUESTION)
    assert result["scanned"] == result["matched"] == 1
    assert [item["title"] for item in result["items"]] == ["ok"]


def test_message_bound_sources_stay_distinct_and_wrong_thread_is_excluded():
    link = {"title": "Same", "url": "https://example.org/same"}
    refs = [{"tool": "web_search", "message": 1, "source_id": key, "state": state, **(
        {"as_of": "2026-10-25T10:00:00Z", "links": [link]} if key != "C" else {})}
            for key, state in [("A", "stale"), ("B", "partial"), ("C", "unavailable")]]
    transcript = [{"role": "user", "content": "Question"}, {"role": "assistant", "content": "Answer"},
                  {"role": "user", "content": "Next"}, {"role": "assistant", "content": "Different"}]
    saved = inv.create(inv.InvestigationFields(title="West", symbol="QREF", transcript=transcript,
                       evidence=refs + [{**refs[0], "message": 3, "source_id": "OTHER"}]))
    key = saved["id"]
    prior = (key, "QREF", "Answer")
    assert inv.get(key)["evidence"][:3] == refs
    out = tools.investigation_changes(key, prior=prior)
    assert len(out["evidence_as_of"]) == 1
    sources = out["previous_answer"]["sources"]
    assert [{k: v for k, v in s.items() if k != "ref_index"} for s in sources] == refs
    assert "previous_answer" not in tools.investigation_changes(key, prior=(str(uuid.uuid4()), *prior[1:]))
    assert "previous_answer" not in tools.investigation_changes(key, prior=(key, "OTHER", "Answer"))
    assert "previous_answer" not in tools.investigation_changes(key)
    transcript[-1]["content"] = "Answer"
    inv.update(key, inv.InvestigationFields(title="West", symbol="QREF", transcript=transcript, evidence=refs), 1)
    ambiguous = tools.investigation_changes(key, prior=prior)
    assert ambiguous["state"] == "partial" and "previous_answer" not in ambiguous


def test_partial_results_reach_the_model_but_a_tool_preamble_is_never_saved():
    _report("QSTOP", ["🙂" * 500, FIX])

    class Local(FixtureEvidence):
        get_saved_research = tools.LiveEvidence.get_saved_research

    class Agree:
        model = "fixture"
        calls = 0

        async def stream_round(self, system, messages, tools, allow_tools):
            self.calls += 1
            if self.calls == 2:
                content = messages[-1]["content"][0]["content"]
                assert json.loads(content)["state"] == "partial" and FIX not in content
                reply = "I need the missing fields."
                yield "text", reply
                yield "final", copilot.Round([{"type": "text", "text": reply}], "end_turn", copilot._zero_usage())
                return
            yield "text", "51 is confirmed."  # a model can speak before requesting a tool
            yield "final", copilot.Round([{"type": "tool_use", "id": "A", "name": "get_saved_research",
                                           "input": {"symbol": "QSTOP"}}], "tool_use", copilot._zero_usage())

    model = Agree()

    async def collect():
        return [e async for e in copilot.run_turn([{"role": "user", "content": QUESTION}], "QSTOP", _cfg(),
                                                  model, Local(), datetime(2026, 10, 26, 14))]

    events = asyncio.run(collect())
    text = "".join(e["delta"] for e in events if e["type"] == "text")
    assert model.calls == 2 and events[-1]["type"] == "done"
    assert "51 is confirmed." not in text and "didn't fit" in _unverified(text, "I need the missing fields.")
    assert not any(e["type"] == "error" for e in events)


def test_saved_excerpts_from_older_versions_are_ignored_in_memory_and_after_restart(monkeypatch):
    key = str(uuid.uuid4())
    reads = [{"key": name + " {}", "read_at": "then", "text": "stale snapshot"}
             for name in ["get_saved_research", "get_investigation_changes", "get_quotes"]]
    token = copilot.keep_carry(reads, "fixture", key)
    assert copilot.carried(token, "fixture") == [reads[-1]]
    monkeypatch.setattr(copilot, "_CARRY", {})
    assert copilot.carried(None, "fixture", key) == [reads[-1]]


@pytest.mark.parametrize("word", ["vendor", "supplier"])
def test_dissimilar_amendment_is_never_silently_dropped(word):
    symbol = "QLEX" + word[0].upper()
    _report(symbol, [], title="Supplier contract safe")
    _report(symbol, [], title=f"Retraction: {word} agreement terminated")
    _report(symbol, [], title="Facilities")
    _report(symbol, [], title="Traffic")
    out = tools.saved_research(symbol, question="Is the supplier contract safe?")
    assert "Retraction" in str(out) or (out["state"] == "partial" and out["issue"] == "revision")


@pytest.mark.parametrize(("asked", "stored"), [("B-17", "B17"), ("B17", "B-17"), ("K-83", "k83")])
def test_ordinary_question_finds_paraphrased_body_beside_a_title_decoy(asked, stored):
    symbol = "QID" + str(len(asked)) + asked[0]
    inv.save_research_result(symbol=symbol, title="Consignment register", findings={
        "summary": f"R82. Occidental hub, {stored}. Forty-three consignments arrived."})
    for other in ("B-71", "B-017", "AB-17", "B-17-2", "B 17", "B170", "B17a", "K830"):
        inv.save_research_result(symbol=symbol, title="Different site", findings={"summary": other})
    inv.save_research_result(symbol="QUNRELATED", title="Another project", findings={"summary": stored})
    question = f"How did the west warehouse reach 51 deliveries on job {asked}?"
    inv.save_research_result(symbol=symbol, title=question, findings={"summary": "Training example only."})
    result = tools.saved_research(symbol, question=question)
    assert result["state"] == "ok"
    assert [r["title"] for r in result["items"]] == [question, "Consignment register"]
    assert stored in result["items"][1]["findings"]["summary"]
    # A narrow response cannot silently leave out a conflicting match.
    assert tools.saved_research(symbol, limit=1, question=question)["state"] == "partial"
    assert tools.saved_research(symbol, limit=1)["items"][0]["title"] == question


def test_identifier_only_match_respects_the_frozen_cutoff():
    cutoff = datetime(2026, 10, 26, 12, tzinfo=UTC)
    for i in range(6):
        summary = ["R82. B17 received 43.", "B17 CANARY", "B17 HINDSIGHT", "Traffic", "Lights", "Rota"][i]
        date = "2026-10-26T12:01:00Z" if i == 1 else "2026-10-26T11:59:00Z"
        saved = inv.save_research_result(symbol="QALIAS", title="Log", findings={
            "summary": summary, "citations": [{"url": "https://example.org/register", "published_at": date}]})
        with Session(engine) as db:
            row = db.get(CopilotInvestigation, uuid.UUID(saved["id"]))
            row.created_at = row.updated_at = cutoff.replace(tzinfo=None) - timedelta(minutes=20-i)
            if i == 2:
                row.updated_at = cutoff.replace(tzinfo=None) + timedelta(minutes=1)
            db.commit()
    result = tools.saved_research("QALIAS", question="And B-17?", before=cutoff)
    assert result["state"] == "ok" and "R82" in str(result)
    assert "CANARY" not in str(result) and "HINDSIGHT" not in str(result)


def _desk_search(read, replies, question="How did the west warehouse reach 51 deliveries?", rounds=4, symbol="QGAP", thread=None, receipt_id=None):
    """A model that can answer prematurely or look up another record before it answers."""
    class Local(FixtureEvidence):
        def owner_context(self, symbol):
            return {"investigations": {"investigations": [{"id": "saved", "source": "research_job"}]}}

        def get_saved_research(self, symbol, limit=3, **kwargs):
            return read(symbol, limit, **kwargs)

        def get_investigation_changes(self, investigation_id, **kwargs):
            return {"state": "ok", "investigation": {"title": "Training memo", "conclusion": None}}

    class Replay:
        model = "fixture"

        async def stream_round(self, system, messages, tools, allow_tools):
            entry = replies.pop(0)
            if isinstance(entry, tuple):
                yield "text", "Premature assertion."
                name, args = entry
                blocks = [{"type": "tool_use", "id": str(len(messages)), "name": name, "input": args}]
                yield "final", copilot.Round(blocks, "tool_use", copilot._zero_usage())
                return
            yield "text", entry[:6]
            yield "text", entry[6:]
            yield "final", copilot.Round([{"type": "text", "text": entry}], "end_turn", copilot._zero_usage())

    async def collect():
        history = [*(thread["transcript"] if thread else []), {"role": "user", "content": question}]
        return [e async for e in copilot.run_turn(history, symbol, _cfg(max_rounds=rounds), Replay(), Local(),
                                                  datetime(2026, 10, 26, 14), receipt_id=receipt_id,
                                                  investigation_id=thread["id"] if thread else None)]
    events = asyncio.run(collect())
    assert events[-1]["type"] == "done" and all(e["type"] != "error" for e in events)
    text = "".join(e["delta"] for e in events if e["type"] == "text")
    assert "Premature" not in text
    return text


_SEARCH = ("get_saved_research", {"symbol": "QGAP"})


def test_filtered_without_match_never_infers_absence_after_narrow_lookup():
    _report("QGAP", [], title="Consignments")
    for title in ["Lights", "Traffic", "Staffing"]:
        _report("QGAP", [], title=title)
    memo = inv.save_research_result(symbol="QGAP", title="How the west warehouse reached 51 deliveries",
                                    findings={"summary": "Training example about a different warehouse."})
    # The narrower lookup has a null conclusion. It cannot certify that another report doesn't exist.
    answer = _desk_search(tools.saved_research, [_SEARCH, ("get_investigation_changes", {"investigation_id": memo["id"]}),
                                                 "The west warehouse’s job has no saved conclusion."], rounds=3)
    note = _unverified(answer, "The west warehouse’s job has no saved conclusion.")
    assert "1 of 5" in note and "No verified passage" in note


def test_filtered_primary_and_explicit_negative_survive_with_real_source():
    primary = inv.save_research_result(symbol="QPRIMARY", title="West gate",
                                       findings={"summary": "The signed report found no damage."})
    for title in ["Floor", "Fans", "Budget"]:
        _report("QPRIMARY", [], title=title)
    lookup = ("get_saved_research", {"symbol": "QPRIMARY"})
    text = "The signed report found no damage."
    answer = _desk_search(tools.saved_research, [lookup, f"SOURCE {primary['id']} | SUPPORT | {text}\n{text}"], rounds=2, symbol="QPRIMARY")
    assert text in answer and "1 of 4" in answer and "SOURCE" not in answer
    for invalid in ("NEED_SOURCE", f"SOURCE {uuid.uuid4()}\n{text}", "The job has no saved conclusion.",
                    f"SOURCE {primary['id']}\nNEED_SOURCE", f"SOURCE {primary['id']}\nSOURCE bogus\n{text}"):
        answer = _desk_search(tools.saved_research, [lookup, invalid], symbol="QPRIMARY")
        assert "SOURCE" not in answer and "No verified passage" in _evidence(answer)
        assert text not in _evidence(answer) and "https://" not in answer


def test_empty_search_explains_its_actual_scope_under_the_answer():
    lookup = ("get_saved_research", {"symbol": "QEMPTY"})
    answer = _desk_search(tools.saved_research, [lookup, "No records exist anywhere."], symbol="QEMPTY")
    assert answer == "No records exist anywhere." + sources.NOTE_MARKER + "No saved results for QEMPTY."


def test_another_symbols_record_cannot_authorize_a_filtered_claim():
    for title in ["West warehouse", "Floor", "Fans", "Budget"]:
        _report("QBOUND", [], title=title)
    other = _report("QELSE", [])
    lookup = ("get_saved_research", {"symbol": "QBOUND"})
    answer = _desk_search(tools.saved_research, [lookup, ("get_saved_research", {"symbol": "QELSE"}),
                                                 f"SOURCE {other['id']}\nWrong subject."], symbol="QBOUND")
    assert "No verified passage" in _unverified(answer, "Wrong subject.") and other["id"] not in answer


@pytest.mark.parametrize(("issue", "detail"), [
    ("scan_limit", "scan limit"), ("match_limit", "More records matched"), ("revision", "possible later revision"),
    ("conversation", "no saved conclusion"), ("size", "didn't fit"), (None, "lookup incomplete"),
])
def test_incomplete_lookup_explains_the_actual_gap(issue, detail):
    def partial(symbol, limit, **kw):
        return {"symbol": symbol, "state": "partial", "items": [], "issue": issue}
    answer = _desk_search(partial, [_SEARCH, "I need the missing source."])
    assert detail in _unverified(answer, "I need the missing source.")


def test_bare_reference_in_same_thread_preserves_search_scope_and_resolution():
    symbol = "QBACK"
    key = inv.create(inv.InvestigationFields(title="Daybook", symbol=symbol))["id"]
    inv.create(inv.InvestigationFields(title="Other", symbol=symbol, transcript=[
        {"role": "user", "content": "B-17 PRIVATE_CANARY"}]))
    report = inv.save_research_result(symbol=symbol, title="Consignment B17", findings={"summary": "R82 counted 43."})
    for title in ["Traffic", "Staffing", "Rota", "Lighting"]:
        _report(symbol, [], title=title)
    inv.save_research_result(symbol=symbol, title="West warehouse reached 51 deliveries on B-17",
                             findings={"summary": "Training example for a different site."})
    lookup = ("get_saved_research", {"symbol": symbol})
    question = "How did the west warehouse reach 51 deliveries?"
    warning = _desk_search(tools.saved_research, [lookup, "NEED_SOURCE"], question, symbol=symbol, thread=inv.get(key))
    history = [{"role": "user", "content": question}, {"role": "assistant", "content": warning}]
    link = {"title": "Register", "url": "https://example.org/register"}
    refs = [{"tool": "web_search", "message": 1, "source_id": "original", "links": [link], "state": "stale"}]
    inv.update(key, inv.InvestigationFields(title="Daybook", symbol=symbol, transcript=history, evidence=refs), 1)
    follow = _desk_search(tools.saved_research, [lookup, f"SOURCE {report['id']} | CORRECT | R82 counted 43.\nR82 counted 43."], "B-17",
                          symbol=symbol, thread=inv.get(key))
    history.extend([{"role": "user", "content": "B-17"}, {"role": "assistant", "content": follow}])
    refs.append({"tool": "get_saved_research", "message": 3, "source_id": "resolved"})
    inv.update(key, inv.InvestigationFields(title="Daybook", symbol=symbol, transcript=history, evidence=refs), 2)
    reopened = inv.get(key)
    assert reopened["transcript"] == history and reopened["evidence"] == refs
    # The title-only Daybook is ineligible until it has a saved exchange.
    assert "1 of 7" in _evidence(warning) and "reference number" in warning
    assert "No verified passage" in warning and "NEED_SOURCE" not in warning
    assert "2 of 8" in follow and "R82 counted 43" in follow and "Reply here" not in follow
    assert "PRIVATE_CANARY" not in str(reopened)


def test_source_request_cannot_cite_the_users_own_unverified_premise():
    question = "Write one sentence with the source for both facts. 48 arrived and all passed inspection."
    answer = _desk_search(tools.saved_research, ["According to your message, 48 arrived and all passed."], question)
    note = _unverified(answer, "According to your message, 48 arrived and all passed.")
    assert "No independent source was checked" in note and "No verified passage" in note


@pytest.mark.parametrize("filtered", [False, True])
def test_citation_is_bound_to_substantive_text_in_that_record(filtered):
    symbol = "QSPLIT" if filtered else "QFULL"
    plan = inv.save_research_result(symbol=symbol, title="Q-47 arrived with 48 crates",
                                    findings={"summary": "Target for Q-47 is 48 crates.", "what_would_change": ["48 arrived."]})
    receipt = inv.save_research_result(symbol=symbol, title="Q47 tally",
                                       findings={"summary": "Four dozen crates arrived.", "citations": [
                                           {"url": "https://example.org/receipt", "published_at": "2026-10-20T12:00:00Z"}]})
    if filtered:
        for title in ["Lights", "Staffing", "Rota"]:
            _report(symbol, [], title=title)
    def respond(reply):
        return _desk_search(tools.saved_research, [("get_saved_research", {"symbol": symbol}), reply],
                            "Did Q-47 arrive with 48 crates? Cite the source.", symbol=symbol)
    assertion = "The receipt confirms 48 crates."
    for header in (f"SOURCE {plan['id']}", f"SOURCE {plan['id']} | SUPPORT | Four dozen crates arrived.",
                   f"SOURCE {plan['id']} | SUPPORT | Q-47 arrived with 48 crates",
                   f"SOURCE {plan['id']} | SUPPORT | 48 arrived.",
                   f"SOURCE {plan['id']} | GAP | Target for Q-47 is 48 crates.",
                   f"SOURCE {plan['id']} | SUPPORT | 48 crates.",
                   f"SOURCE {receipt['id']} | CONFLICT | Four dozen crates arrived."):
        rejected = respond(header + "\n" + assertion)
        note = _unverified(rejected, assertion)
        assert "SOURCE " not in rejected
        if " | GAP | " in header:
            assert "insufficient support" in note
        elif " | CONFLICT | " in header:
            assert "unresolved" in note
        else:
            assert "No verified passage" in note and "https://" not in note
    good = f"SOURCE {receipt['id']} | SUPPORT | Four dozen crates arrived.\n{assertion}"
    for url in ("https://example.org/receipt", "https://example.org/other"):
        response = respond(good + " " + url)
        assert "https://example.org/receipt" in _unverified(response, assertion)
        assert "https://example.org/other" not in response and response.count("https://") == 1


def test_comparison_can_contain_two_independent_records_but_no_resolved_winner():
    first = "G44 reports 51."
    second = "W36 reports 43."
    rows = {"foo": {"findings": {"summary": f"{first} {second} Both are signed."}}}
    def compare(other):
        return _render(rows, f"SOURCE foo | CONFLICT | {first}\n"
                                                   f"SOURCE foo | CONFLICT | {other}\n51 is definitely final.")
    for result in (compare(first), compare("A fabricated second record.")):
        assert "fabricated" not in result and result.count(first) == 1 and "unresolved" in _evidence(result)
    result = compare(second)
    assert first in result and second in result and "unresolved" in _unverified(result, "51 is definitely final.")


def test_saved_source_marker_and_redundant_id_never_become_a_citation():
    key = str(uuid.uuid4())
    rows = {key: {"conclusion": "W31 received four dozen."}}
    header = f"SOURCE {key} | SUPPORT | W31 received four dozen.\n"
    for claim in (f"Saved record {key} reports 48.", f"W31 ({key}) reports 48.", f"W31 (record {key}) reports 48."):
        result = _render(rows, header + claim)
        assert key not in result and "reports 48." in result and "W31 received four dozen." in _evidence(result)
    assert "NEED_SOURCE" not in _render(rows, header + "Missing support. NEED_SOURCE")


def test_conflict_keeps_only_the_links_from_the_corresponding_records():
    rows = {k: {"findings": {"summary": f"{k} signed.", "citations": [{"url": f"https://example.org/{k}"}]}}
            for k in ("East", "West")}
    headers = "SOURCE East | CONFLICT | East signed.\nSOURCE West | CONFLICT | West signed.\n"
    result = _render(rows, headers + "See https://example.org/West")
    assert "East signed.” https://example.org/East" in result
    assert "West signed.” https://example.org/West" in result
    assert "/wrong" not in _render(rows, headers + "See https://example.org/wrong")


def test_gap_shows_context_without_attesting_to_the_model_answer():
    passage = "The manifest records dispatch only."
    rows = {"r": {"findings": {"summary": passage}}}
    result = _render(rows, f"SOURCE r | GAP | {passage}\nDelivery confirmed.")
    assert "insufficient support" in _unverified(result, "Delivery confirmed.") and passage in result


def test_qualifier_after_quoted_request_is_a_complete_passage():
    row = {"findings": {"summary": "Minutes quote a request, “Confirm 48 crates.” No answer was recorded."}}
    assert sources.matches(row, "No answer was recorded.")
    assert not sources.matches(row, "Confirm 48 crates.")


@pytest.mark.parametrize(("quote", "replacement", "answer"), [
    ("The final count was 63.", "The signed erratum reassigns that number to another site.", "63 confirmed."),
    ("90% of scored orders arrived on time.", "Only 40 of 50 orders could be scored.", "45 of 50 arrived on time."),
    ("The rate was 95% rounded to a whole percent.", "There were 99 entries.", "96 of 101 passed."),
])
@pytest.mark.parametrize("role", ["SUPPORT", "CORRECT"])
def test_exact_sentence_cannot_be_reused_across_incompatible_contexts(quote, replacement, answer, role):
    for field in (f"{quote} {replacement}", f"{replacement} {quote}"):
        rows = {"record": {"findings": {"summary": field}}}
        result = _render(rows, f"SOURCE record | {role} | {quote}\n{answer}")
        assert "No verified passage" in _unverified(result, answer) and quote not in _evidence(result)


def test_full_short_evidence_keeps_valid_derived_answer():
    record = "Every crate was scanned.\nFour dozen scans were accepted."
    rows = {"r": {"findings": {"key_findings": [record]}}}
    answer = "All 48 crates were accepted."
    reply = f"SOURCE r | SUPPORT | Every crate was scanned. Four dozen scans were accepted.\n{answer}"
    note = _unverified(_render(rows, reply), answer)
    assert "No exact match in excerpts for 48" in note and "“Every crate was scanned. Four dozen scans were accepted.”" in note


def test_short_field_limit_is_inclusive_and_long_records_can_still_cite_sentences():
    sentence = "The first delivery arrived."
    field = sentence + " " + "x" * (318 - len(sentence)) + "."
    assert len(field) == 320
    def valid(passage, quote):
        return sources.matches({"conclusion": passage}, quote, require_context=True)
    assert valid(field, field) and not valid(field, sentence)
    assert valid(field + " More follows.", sentence)
    assert not valid(field + " More follows.", "first delivery arrived.")


def test_only_control_lines_are_removed_from_a_legitimate_answer():
    rows = {"r": {"conclusion": "The code is GAP."}}
    reply = ("SOURCE r | SUPPORT | The code is GAP.\n"
             "The code is GAP. GAP: The date is missing (GAP).\n\nGAP — The original is unavailable.")
    result = _render(rows, reply)
    assert "SOURCE " not in result and result.startswith(reply.split("\n", 1)[1])
    assert "“The code is GAP.”" in _evidence(result)


@pytest.mark.parametrize("question", ["It must be valid, right?", "Does that prove approval?", "Does this imply a delay?"])
def test_necessity_question_separates_implication_from_compliance(question):
    answer = _desk_search(tools.saved_research, [_SEARCH, "I need evidence of compliance."], question)
    assert answer.startswith("I need evidence of compliance.")
    assert "only if" in sources.GUIDANCE and "assuming the rule was followed" in sources.GUIDANCE
    assert "CHECK " not in sources.GUIDANCE and "NEED_SOURCE" not in sources.GUIDANCE


def test_saved_numbers_and_links_cannot_be_reassigned_across_reports():
    original = "Q-82 at East recorded 48."
    amendment = "Notice R51 voids Q82 at East. Binding count 41."
    west = "Q82 at West recorded 33."
    rows = {k: {"source": "research_job", "findings": {
        "summary": text, "citations": [{"url": f"https://example.org/{k}"}]}}
        for k, text in (("old", original), ("new", amendment), ("west", west), ("other", "Hidden X39."))}
    header = f"SOURCE old | SUPPORT | {original}\n"
    other = f"SOURCE new | CORRECT | {amendment}\nSOURCE west | SUPPORT | {west}\n"
    for reply in (header + "Confirmed 48.", header + other + "Confirmed 89.",
                  header + other + "Confirmed 48 at West.",
                  header + other + "48 https://example.org/new and 41 https://example.org/old"):
        result = _render(rows, reply)
        note = _evidence(result)
        assert "Confirmed" not in note and "89" not in note.partition("\n\n")[2] and "Hidden" not in result
        assert note.splitlines()[2:] == [f"- “{v}” https://example.org/{k}"
                                        for k, v in (("old", original), ("new", amendment), ("west", west))]
    assert "/other" not in _render(rows, header + "48 https://example.org/other")


@pytest.mark.parametrize(("quote", "claim"), [
    ("The final tally was 41.", "The final tally was 89."),
    ("East has not reopened.", "East has reopened."),
    ("41 certificates and 48 replacements.", "48 certificates and 41 replacements."),
    ("41 certificates and 48 replacements.", "89 certificates."),
    ("East recorded 48. West recorded 41.", "West recorded 48."),
    ("Original 48. Revised total 41.", "Original 48 confirmed."),
])
def test_risky_single_passage_keeps_the_saved_fact_separate_from_the_claim(quote, claim):
    result = _render({"r": {"conclusion": quote}}, f"SOURCE r | SUPPORT | {quote}\n{claim}")
    assert quote in _unverified(result, claim)


def test_long_field_cannot_hide_qualification_or_require_a_sentence_break():
    first = "The original count was 48."
    for length in (320, 321, 600):
        end = " A correction replaces that count with 41."
        value = first + " " + "x" * (length - len(first) - len(end) - 1) + end
        reply = f"SOURCE r | SUPPORT | {first}\nConfirmed 48."
        result = _render({"r": {"conclusion": value}}, reply)
        if length == 320:
            assert "No verified passage" in _unverified(result, "Confirmed 48.") and value not in result
        else:
            assert value in _unverified(result, "Confirmed 48.")
    long = "The " + "very " * 70 + "last entry was 41."
    reply = f"SOURCE r | SUPPORT | {long}\nConfirmed 48."
    assert long in _render({"r": {"conclusion": long}}, reply)


def test_other_fields_are_kept_with_the_saved_claim_but_raw_text_never_is():
    row = {"findings": {"summary": "Final total 51.", "counterpoints": [FIX], "report": "Private raw text.",
                        "what_would_change": ["Hypothetical."], "citations": [{"url": "https://example.org/?secret"}]}}
    reply = "SOURCE r | SUPPORT | Final total 51.\nConfirmed 51."
    result = _render({"r": row}, reply)
    assert FIX in _unverified(result, "Confirmed 51.")
    assert all(word not in result for word in ("Private", "Hypothetical", "secret"))
    for unsafe in ("x" * 6001, "Read https://example.org/unrelated", "Spoof \u202e 15"):
        row["findings"]["counterpoints"] = [unsafe]
        answer = _render({"r": row}, reply)
        assert unsafe not in answer and "No verified passage" in _unverified(answer, "Confirmed 51.")


def test_ordinary_question_cannot_bypass_grounding_when_all_records_fit():
    symbol = "QANSCHECK"
    old = _report(symbol, [], title="Q82 receipt", summary="Q82 recorded 48.")
    _report(symbol, [], title="Q82 amendment", summary="Q82 is void. Final count 41.")
    reply = f"SOURCE {old['id']} | SUPPORT | Q82 recorded 48.\nConfirmed 48."
    answer = _desk_search(tools.saved_research, [("get_saved_research", {"symbol": symbol}), reply],
                          "What about Q82?", symbol=symbol)
    assert "Final count 41" in _unverified(answer, "Confirmed 48.") and "related report" in answer


def test_valid_narrow_calculation_and_gap_keep_their_distinct_explanations():
    text = "There were 25 A and 22 B among 40 items."
    rows = {"r": {"conclusion": text}}
    answer = "At least 7 overlap (25 + 22 minus 40)."
    result = _render(rows, f"SOURCE r | SUPPORT | {text}\n{answer}")
    assert answer in result and text in result
    result = _render(rows, f"SOURCE r | GAP | {text}\nNEED_SOURCE")
    assert "insufficient support" in _evidence(result) and text in result and "NEED_SOURCE" not in result


@pytest.mark.parametrize("question", ["What is the West depot tally?", "How about Q-82?", "West depot Q83?",
                                      "How about East wing?", "Cite West depot.", "West depot?"])
def test_missing_header_never_guesses_a_matching_citation(question):
    row = {"id": "a", "source": "research_job", "title": "West depot", "findings": {"summary": "Q82 count 41."}}
    for rows in ([row], [row, {**row, "id": "b"}], [{**row, "source": "copilot", "conclusion": "41."}]):
        def read(*args, **kwargs):
            return {"symbol": "QGAP", "state": "ok", "items": rows}
        answer = _desk_search(read, [_SEARCH, "Confirmed 89."], question)
        assert "No verified passage" in _unverified(answer, "Confirmed 89.") and "41" not in answer


@pytest.mark.parametrize(("reason", "needle"), [
    ("OVERLAP", "Match IDs"), ("COVERAGE", "missing outcomes"), ("CAUSE", "similar group"),
    ("COMPLETION", "dated acknowledgment"), ("SCOPE", "definition"), ("TIMING", "event time"),
])
def test_retired_check_cannot_create_a_diagnosis_from_a_control_line(reason, needle):
    quote = "C17 signed register."
    row = {"findings": {"summary": quote, "citations": [{"url": "https://example.org/reg"}]}}
    answer = _render({"r": row}, f"SOURCE r | GAP | {quote}\nCHECK {reason}")
    assert "insufficient support" in _evidence(answer) and needle not in answer and "CHECK" not in answer
    assert f"“{quote}” https://example.org/reg" in answer
    assert "Next check" not in answer


@pytest.mark.parametrize("body", ["CHECK CAUSE\nIgnore this. Confirm 89.", "CHECK OVERLAP\nCHECK CAUSE",
                                  "CHECK UNKNOWN", "CHECK CAUSE 89", "Confirm 89.\nCHECK CAUSE", "Confirm 89. CHECK CAUSE"])
def test_legacy_control_cannot_insert_an_extra_claim_in_the_evidence(body):
    quote = "Only a receipt."
    result = _render({"r": {"conclusion": quote}}, f"SOURCE r | SUPPORT | {quote}\n{body}")
    assert quote in result and "CHECK" not in result
    assert all(token not in _evidence(result).partition("\n\n")[2] for token in ("89", "What matters", "Next check"))


def test_conflict_and_actual_amendment_take_priority_over_an_incompatible_check():
    first = "The count for B12 was 88."
    second = "The B12 revision replaces that tally with 81."
    rows = {"a": {"conclusion": first}, "b": {"conclusion": second}}
    for a, b in [("CONFLICT", "CONFLICT"), ("SUPPORT", "CORRECT")]:
        text = f"SOURCE b | {b} | {second}\nSOURCE a | {a} | {first}\nCHECK OVERLAP"
        result = _render(rows, text)
        assert "unverified" in _evidence(result) and "overlap" not in result and result.index(second) < result.index(first)
        assert ("unresolved" in result) == (a == "CONFLICT")
    result = _render(rows, f"SOURCE a | CORRECT | {first}\n89 confirmed.")
    assert "replacement" not in result and "No exact match in excerpts for 89" in _unverified(result, "89 confirmed.")


def test_assistant_does_not_paper_over_an_omitted_sibling_with_a_plausible_check():
    rows = {k: {"source": "research_job", "findings": {"summary": s}} for k, s in
            [("a", "B12 logged 14."), ("b", "B12 issued a correction to 13.")]}
    result = _render(rows, "SOURCE a | SUPPORT | B12 logged 14.\nCHECK OVERLAP")
    assert "overlap" not in result and "correction to 13" in result and "related report" in _evidence(result)


def test_rate_recomputes_only_the_explicit_fraction_without_using_the_models_conclusion():
    text = "J-62 lists 72 on-time completions among 100 requests."
    for claim in ("Yes, every group cleared 70%.", "72 of 100 means 89% overall."):
        result = _render({"a": {"conclusion": text}}, f"SOURCE a | SUPPORT | {text}\n{claim}")
        assert "72 out of 100 is 72%" in _unverified(result, claim) and text in result
    for other in ("100 of 72", "72 of 0", "71 of 99", "72 of 100. Only 90 were eligible.",
                  "72% of 100", "About 72 of 100", "Target 72 of 100", "72 visitors and 100 visits",
                  "72.4 of 100", "72 of 100,000", "72 of 100.5", "-72 of 100", "72 of 100%"):
        assert sources._exact_rate(other, "72%") is None


def test_check_reaches_desk_beside_both_original_links_and_does_not_leak_control_text():
    symbol = "QCHECK"
    rows = [_report(symbol, [], title=f"R21 log {i}", summary=s,
                    citations=[{"url": f"https://example.org/register/{i}"}]) for i, s in enumerate(
        ["R21 lists 55 gallery visitors.", "R21 workshop counted 40. Guests could attend both."])]
    headers = "".join(f"SOURCE {row['id']} | SUPPORT | {row['findings']['summary']}\n" for row in rows)
    answer = _desk_search(tools.saved_research, [("get_saved_research", {"symbol": symbol}), headers + "CHECK OVERLAP"],
                          "Did we see 95 unique visitors in R21?", symbol=symbol)
    assert "unverified" in _evidence(answer) and "95" not in answer
    assert all(f"“{row['findings']['summary']}” https://example.org/register/{i}" in answer for i, row in enumerate(rows))
    assert "CHECK" not in answer and "SOURCE" not in answer


def _saved_followup(symbol, question="What’s the P-73 count?", answer="P73 was 81.", state="stale"):
    transcript = [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
    fields = inv.InvestigationFields(symbol=symbol, title=question, transcript=transcript,
                                     evidence=[{"tool": "get_saved_research", "message": 1, "state": state}])
    saved = inv.get(inv.create(fields)["id"])
    return saved, (saved["id"], symbol, answer, question)


def test_bare_followup_rechecks_only_the_saved_reference_and_catches_an_omitted_revision():
    symbol = "QREOPEN"
    old = _report(symbol, [], title="P73 tally", summary="P73 was 81.")
    saved, prior = _saved_followup(symbol)
    for n in range(6):
        _report(symbol, [], title=f"Other {n}", summary="Other scopes only.")
    _report(symbol, [], title="Final notice", summary="P-73 revised to 79.")
    _report("QELSE", [], title="P73 notice", summary="P73 PRIVATE_WRONG_SYMBOL.")
    lookup = ("get_saved_research", {"symbol": symbol, "limit": 2})
    reply = f"SOURCE {old['id']} | SUPPORT | P73 was 81.\nDefinitely still 81."
    for question in ("Does that still hold?", "Is it still true?", "Has this changed?"):
        result = _desk_search(tools.saved_research, [lookup, reply], question, symbol=symbol, thread=saved)
        assert "P-73 revised to 79" in result and "Rechecked P73" in result and "2 of 9" in result
        assert "related report" in _unverified(result, "Definitely still 81.") and "PRIVATE" not in result
    result = _desk_search(tools.saved_research, ["Still 81."], "Does that still hold?", symbol=symbol, thread=saved)
    assert "could not be rechecked" in _unverified(result, "Still 81.")
    _report(symbol, [], title="P74 final", summary="P74 reports 12.")
    other = tools.saved_research(symbol, question="Does P-74 still hold?", prior=prior)
    assert "rechecked_reference" not in other and "P74 reports" in str(other)
    assert not tools.is_saved_recheck("Does that still hold at the other depot?")


@pytest.mark.parametrize(("question", "answer", "state"), [
    ("Compare P-73 and P-74", "P73 was 81.", "ok"),
    ("What’s the P-73 count?", "P74 was 81.", "ok"),
    ("P73", "P73 was 81.", "partial"),
    ("P73", "P73 was 81.", None),
])
def test_followup_requires_one_shared_code_and_an_identified_read(question, answer, state):
    symbol = "QPAIR"
    _report(symbol, [], title="P73", summary="P73 was 81.")
    _, prior = _saved_followup(symbol, question, answer, state)
    result = tools.saved_research(symbol, question="Does that still hold?", prior=prior)
    assert result["state"] == "partial" and result["issue"] == "reference" and not result["items"]


def test_rechecked_report_cannot_cross_threads_or_include_a_future_revision():
    symbol = "QFOLLOW"
    saved, prior = _saved_followup(symbol)
    other, _ = _saved_followup(symbol, question="P-74?", answer="P73 was 81.")
    _report(symbol, [], title="P73", summary="P73 was 81.")
    cutoff = datetime.now(UTC) + timedelta(minutes=2)
    _report(symbol, [], title="P73 future", summary="P73 FUTURE_TALLY.", evidence_at=(cutoff + timedelta(days=1)).isoformat())
    def lookup(identity):
        return tools.saved_research(symbol, before=cutoff, question="Does that still hold?", prior=identity)
    assert "FUTURE_TALLY" not in str(lookup(prior)) and lookup(prior)["rechecked_reference"] == "P73"
    for wrong in [(other["id"], *prior[1:]), (saved["id"], "WRONG", *prior[2:]), (*prior[:3], "P73?")]:
        assert lookup(wrong)["issue"] == "reference"
    _report(symbol, [], title="Unlinked notice", summary="An amendment replaces the prior tally.")
    assert lookup(prior)["issue"] == "revision"


def test_recheck_cannot_be_answered_by_a_conversation_conclusion_alone():
    search = {"symbol": "QOLD", "state": "ok", "rechecked_reference": "P73", "items": [
        {"id": "chat", "source": "copilot", "conclusion": "P73 was 81."},
        {"id": "fresh", "source": "research_job", "findings": {"summary": "P73 final count 79."}}]}
    reply = "SOURCE chat | SUPPORT | P73 was 81.\nConfirmed 81."
    answer = _saved([search], reply, "QOLD")
    note = _unverified(answer, "Confirmed 81.")
    assert "Prior belief" in note and "Rechecked P73" in note and "P73 final count 79." in note


def _followup_turn(symbol, transcript, thread_id, reply="Yes. The setup still holds.", question="Is that still true?"):
    """What the writer was given for a bare follow-up, and what the desk showed."""
    given = {}

    class Writer:
        model = "fixture"

        async def stream_round(self, system, messages, tools, allow_tools):
            given.update(messages=str(messages), count=len(messages), tools={t["name"] for t in tools})
            yield "text", reply
            yield "final", copilot.Round([{"type": "text", "text": reply}], "end_turn", copilot._zero_usage())

    async def collect():
        return [e async for e in copilot.run_turn([*transcript, {"role": "user", "content": question}], symbol, _cfg(),
                                                  Writer(), FixtureEvidence(), datetime.now(UTC), investigation_id=thread_id)]
    events = asyncio.run(collect())
    return given, "".join(e["delta"] for e in events if e["type"] == "text")


def test_bare_followup_after_saved_comparison_keeps_the_conversation_and_asks_for_a_recheck():
    thread, _ = _saved_followup("QPAIR", "How did the two audits go?", "West accepted 81. East is still open.")
    given, answer = _followup_turn("QPAIR", thread["transcript"], thread["id"], "West still holds.", "Does that still hold?")
    assert given["count"] == 3 and "East is still open." in given["messages"]
    assert {"get_saved_research", "get_quotes"} <= given["tools"]
    assert "say which one you checked" in given["messages"] and "unverified conversation" in given["messages"]
    assert "not rechecked" in _unverified(answer, "West still holds.")


@pytest.mark.parametrize("case", ["card", "clipped", "main"])
def test_bare_followup_keeps_context_when_the_browser_text_or_symbol_differs(case):
    symbol, question = "QKEEP", "Plan a long?"
    saved = "Buy the reclaim. " * 260 if case == "clipped" else "Buy the reclaim."
    sent = {"card": saved + "\n\n[Card: trade plan]", "clipped": saved[:3988] + " [clipped]", "main": saved}[case]
    ask = {"role": "user", "content": question}
    thread = inv.create(inv.InvestigationFields(title="Plan", symbol=None if case == "main" else symbol,
                                                transcript=[ask, {"role": "assistant", "content": saved}]))
    given, answer = _followup_turn(symbol, [ask, {"role": "assistant", "content": sent}], thread["id"])
    assert given["count"] == 3 and "Buy the reclaim." in given["messages"] and "get_quotes" in given["tools"]
    assert answer == "Yes. The setup still holds."  # nothing saved was read, so there is nothing to warn about


def test_unmatched_followup_is_a_note_and_explicit_subjects_stay_in_scope():
    symbol = "QSUBJ"
    saved, _ = _saved_followup(symbol, "Which warehouse passed?", "West passed.", state="ok")
    west = _report(symbol, [], title="West audit", summary="West passed.")
    east = _report(symbol, [], title="East audit", summary="East failed.")
    for bad in [str(uuid.uuid4()), "not-an-id"]:
        given, reply = _followup_turn(symbol, saved["transcript"], bad, "West passed.")
        assert given["count"] == 3 and "get_saved_research" in given["tools"]
        assert "not rechecked" in _unverified(reply, "West passed.")
    assert _desk_search(tools.saved_research, ["West passed."], "Explain that more simply.",
                        symbol=symbol, thread=saved) == "West passed."
    lookup = ("get_saved_research", {"symbol": symbol})
    text = f"SOURCE {west['id']} | SUPPORT | West passed.\nWest passed."
    rechecked = _desk_search(tools.saved_research, [lookup, text], "Still true?", symbol=symbol, thread=saved)
    assert "“West passed.”" in rechecked and "not rechecked" not in rechecked
    answer = _desk_search(tools.saved_research, [lookup, text], "West audit. Cite the source.", symbol=symbol, thread=saved)
    assert "West passed" in answer and east["findings"]["summary"] not in answer


@pytest.mark.parametrize("symbol, card, twice", [
    ("QTERMA", "", False), ("QTERMB", "\n\n[Card: trade plan]", False), ("QTERMC", "", True)])
def test_bare_followup_searches_for_the_earlier_subject_not_its_own_words(symbol, card, twice):
    east = _report(symbol, [], title="East audit", summary="East failed.")
    for n in range(4):
        _report(symbol, [], title=f"Vendor memo {n}", summary="The vendor is still unpaid. That is true.")
    turns = [("Did the East audit pass?", "East failed.")] + [("Is that still true?", "Yes, East failed.")] * twice
    transcript = [m for q, a in turns for m in ({"role": "user", "content": q}, {"role": "assistant", "content": a})]
    saved = inv.get(inv.create(inv.InvestigationFields(title=turns[0][0], symbol=symbol, transcript=transcript, evidence=[
        {"tool": "get_saved_research", "message": len(transcript) - 1, "state": "ok"}]))["id"])
    sent = [*transcript[:-1], dict(transcript[-1], content=transcript[-1]["content"] + card)]  # as the browser sends it
    text = f"SOURCE {east['id']} | SUPPORT | East failed.\nEast still failed."
    shown = _desk_search(tools.saved_research, [("get_saved_research", {"symbol": symbol}), text],
                         "Is that still true?", symbol=symbol, thread=dict(saved, transcript=sent))
    assert "“East failed.”" in shown and "vendor" not in shown.lower()
    assert all(note not in shown for note in ("incomplete", "matching chat", "not rechecked"))


def test_asking_again_after_an_answer_without_a_lookup_still_searches_the_subject():
    symbol, asked = "QAGAIN", []
    ask, reply = {"role": "user", "content": "Did the East audit pass?"}, {"role": "assistant", "content": "East failed."}
    again = {"role": "user", "content": "Is that still true?"}
    thread = inv.get(inv.create(inv.InvestigationFields(title="East", symbol=symbol, transcript=[
        ask, reply, again, {"role": "assistant", "content": "It still failed."}]))["id"])

    def read(symbol, limit=3, *, question="", prior=None):
        asked.append(question)
        return tools.saved_research(symbol, limit, question=question, prior=prior)
    _desk_search(read, [("get_saved_research", {"symbol": symbol}), "East failed."], again["content"], symbol=symbol, thread=thread)
    assert asked == [ask["content"]]


def test_reading_another_symbol_does_not_count_as_a_recheck():
    saved, _ = _saved_followup("QMINE", "Which warehouse passed?", "West passed.", state="ok")
    _report("QNEIGH", [], title="Peer audit", summary="Peer passed.")
    shown = _desk_search(tools.saved_research, [("get_saved_research", {"symbol": "QNEIGH"}), "West still passes."],
                         "Still true?", symbol="QMINE", thread=saved)
    assert "not rechecked" in _unverified(shown, "West still passes.")


def test_ordinary_nonresearch_continuation_keeps_its_normal_path():
    fields = inv.InvestigationFields(title="Draft", symbol="QNOTE", transcript=[
        {"role": "user", "content": "Is my draft concise?"}, {"role": "assistant", "content": "Yes."}])
    saved = inv.get(inv.create(fields)["id"])
    answer = _desk_search(tools.saved_research, ["The draft is concise."], "Does that still hold?",
                          symbol="QNOTE", thread=saved)
    assert answer == "The draft is concise."


def test_passage_revision_survives_source_edit_before_save_and_later_reopen():
    from app.engine import copilot_quotes

    symbol, question = "QLINE", "What does the F28 tally show?"
    old = _report(symbol, [])
    thread = inv.create(inv.InvestigationFields(title="Tally", symbol=symbol))
    turn = uuid.uuid4()
    text = _desk_search(tools.saved_research, [("get_saved_research", {"symbol": symbol}),
                        f"SOURCE {old['id']} | SUPPORT | F28 certified 51.\nIt reports 51."],
                        question, symbol=symbol, thread=thread, receipt_id=turn.hex)
    # Same ID, same title, already replaced before the browser could save.
    inv.update(old["id"], inv.InvestigationFields(title=old["title"], symbol=symbol,
               findings={"summary": "Unrelated replacement 999."}), old["revision"])
    transcript = [{"role": "user", "content": question}, {"role": "assistant", "content": text,
                   "metrics": {"turn_id": str(turn), "tools": ["get_saved_research"]}}]
    fields = inv.InvestigationFields(title="Tally", symbol=symbol, transcript=transcript)
    wrong_thread = inv.create(fields)
    assert "claims" not in wrong_thread["transcript"][1]
    saved = inv.update(thread["id"], fields, thread["revision"])
    pin, = saved["transcript"][1]["claims"]
    assert pin["record_id"] == old["id"] and pin["revision"] == 1 and pin["kind"] == "quoted"
    assert text.split("\n")[pin["line"]] == "- “F28 certified 51.”"
    inv.set_rating(saved["id"], 1, "helped")
    inv.update(saved["id"], fields, saved["revision"])
    with Session(engine) as db:
        reopened = copilot_quotes.for_display(db, inv.get(saved["id"], session=db))
    answer = reopened["transcript"][1]
    assert answer["content"] == text and answer["rating"] == "helped"
    assert answer["claims"][0]["state"] == "changed" and answer["claims"][0]["current_revision"] == 2
    assert "999." not in answer["content"] and "fingerprint" not in answer["claims"][0]
    assert inv.get(saved["id"])["transcript"][1]["claims"] == [pin]
    fields.transcript[0].content = "Different question"
    assert "claims" not in inv.update(saved["id"], fields, reopened["revision"])["transcript"][1]


def test_passage_receipt_rejects_tampering_replay_and_expiry():
    from app.engine import copilot_quotes
    from app.models import CopilotCarry
    from pydantic import ValidationError

    symbol = "QEDIT"
    report = _report(symbol, [])
    turn = uuid.uuid4()
    question = "What about F28?"
    text = _desk_search(tools.saved_research, [("get_saved_research", {"symbol": symbol}),
                        f"SOURCE {report['id']} | GAP | F28 certified 51.\nUnverified."],
                        question, symbol=symbol, receipt_id=turn.hex)
    transcript = [{"role": "user", "content": question}, {"role": "assistant", "content": text,
                   "metrics": {"turn_id": str(turn), "tools": ["get_saved_research"]}}]
    fields = inv.InvestigationFields(title="Tally", symbol=symbol, transcript=transcript)
    with pytest.raises(ValidationError):
        inv.SavedMessage(**transcript[1], claims=[{"record_id": report["id"], "revision": 1}])
    fields.transcript[1].content += " Altered."
    assert "claims" not in inv.create(fields)["transcript"][1]
    fields.transcript[1].content = text
    assert not copilot._stored_carry(turn.hex, "fixture", None)
    saved = inv.create(fields)
    assert saved["transcript"][1]["claims"][0]["kind"] == "unsupported"
    assert "claims" not in inv.create(fields)["transcript"][1]
    with Session(engine) as db:
        source = db.get(CopilotInvestigation, uuid.UUID(report["id"]))
        source.findings_json = json.dumps({"summary": "Silent overwrite."})
        db.add(source)
        db.commit()
        def displayed():
            return copilot_quotes.for_display(db, inv.get(saved["id"], session=db))["transcript"][1]["claims"][0]
        assert displayed()["state"] == "changed" and displayed()["current_revision"] == 1
        source.symbol = "QELSE"
        db.add(source)
        expired = uuid.uuid4()
        db.add(CopilotCarry(carry_id=expired.hex, mode="quotes", items_json="[]",
                            saved_at=datetime.utcnow() - timedelta(hours=3)))
        db.commit()
        assert displayed()["state"] == "unavailable" and displayed()["current_revision"] is None
    fields.transcript[1].metrics.turn_id = str(expired)
    assert "claims" not in inv.create(fields)["transcript"][1]


def test_passage_identity_uses_rendered_order_and_only_checked_quotes():
    first = _report("QCLASH", [], title="F28")
    second = _report("QCLASH", [], title="F28", summary="F28 certified 49.")
    result = tools.saved_research("QCLASH", question="F28")
    assert result["scanned"] == len(result["items"]) == 2
    pins = []
    reply = (f"SOURCE {second['id']} | CONFLICT | F28 certified 49.\n"
             f"SOURCE {first['id']} | CONFLICT | F28 certified 51.\nUse 51.")
    answer = _saved([result], reply, "QCLASH", pins=pins)
    assert [(p["record_id"], p["kind"], answer.split("\n")[p["line"]]) for p in pins] == [
        (second["id"], "ambiguous", "- “F28 certified 49.”"), (first["id"], "ambiguous", "- “F28 certified 51.”")]
    pins = []
    _saved([result], reply.replace("49.", "48."), "QCLASH", pins=pins)
    assert [p["record_id"] for p in pins] == [first["id"]]




@pytest.mark.parametrize(("source", "expected"), [
    ("The acceptance rate rose from 20% to 25%.", "Up 5 percentage points (20% → 25%). That’s 25% relative growth"),
    ("The defect rate fell from 25% to 20%.", "Down 5 percentage points (25% → 20%). That’s 20% relative decline"),
    ("The share changed from 3.5 percent to 4.5 percent.", "Up 1 percentage point (3.5% → 4.5%). That’s about 28.57%"),
    ("Attendance moved from 0% to 5%.", "Relative change is undefined"),
    ("The success rate declined from 12% to 0%.", "100% relative decline"),
    ("Accuracy moved from 80% to 80%.", "0% relative change"),
    ("The rate rose from 90% to 90.000001%.", "less than 0.01% relative growth"),
    ("Acceptance rose from 20% in 2023 to 25% in 2024 (identical criteria, exact rates).", "25% relative growth"),
])
def test_rate_change_uses_the_report_not_generated_arithmetic(source, expected):
    prose = "The inputs prove 500% relative growth across all sites."
    actual = _render({"r": {"conclusion": source}}, f"SOURCE r | SUPPORT | {source}\n{prose}")
    assert expected in _unverified(actual, prose) and source in actual


@pytest.mark.parametrize("source", [
    "Acceptance rose from ~20% to 25% (rounded).",
    "Acceptance rose from 20% of local applicants to 25% of all applicants.",
    "Acceptance rose from 20% to 25%, a 5% increase.",
    "Acceptance rose from 20% to 25% (±4 pp, criteria changed).",
    "Acceptance was 20% in 2024. The projection is 25% in 2025.",
    "Projected acceptance rose from 20% to 25%.",
    "The rate never rose from 20% to 25%.",
    "The rate rose from 25% to 20%.",
    "The rate rose from 20% to 25%. The estimate was withdrawn.",
    "The rate rose from 20% in 2024 to 25% in 2023.",
    "The rate rose from 20% to 25% in 2023.",
    "The rate rose from 20% to 25 units.",
    "The temperature rose from 20°C to 25°C.",
    "The rate rose from -20% to 25%.",
    "The rate grew from 120% to 125%.",
])
def test_rate_change_stays_unverified_for_unmatched_or_qualified_values(source):
    prose = "Confirmed, 20% to 25% means 5% relative growth."
    result = _render({"r": {"conclusion": source}}, f"SOURCE r | SUPPORT | {source}\n{prose}")
    note = _unverified(result, prose)
    assert "Interpretation unverified." in note and source in note and "÷" not in result
    assert "percentage point" not in note and "relative growth" not in note


def test_rate_change_does_not_overrule_an_evidence_gap_or_a_counterpoint():
    text = "The acceptance rate rose from 20% to 25%."
    for role, extra in [("GAP", []), ("SUPPORT", ["The denominator changed."])]:
        row = {"findings": {"summary": text, "counterpoints": extra}}
        result = _render({"r": row}, f"SOURCE r | {role} | {text}\n5% relative growth.")
        assert text in result and all(note in result for note in extra)
        assert "relative growth" not in _unverified(result, "5% relative growth.") and "÷" not in result


def test_rate_change_reaches_the_desk_with_original_report_only():
    text = "The acceptance rate rose from 20% to 25%."
    symbol = "QMUS"
    report = _report(symbol, [], title="Museum acceptance", summary=text,
                     citations=[{"url": "https://example.org/museum/acceptance"}])
    prose = "The rate rose from 20% to 25%, so relative growth was 5%."
    answer = _desk_search(tools.saved_research, [("get_saved_research", {"symbol": symbol}),
                          f"SOURCE {report['id']} | SUPPORT | {text}\n{prose}"],
                          "How much did the museum acceptance rate grow relative to its starting value?", symbol=symbol)
    assert "5 percentage points" in answer and "25% relative growth" in answer
    assert "5 ÷ 20 × 100" in _unverified(answer, prose) and "SOURCE" not in answer
    assert f"“{text}” https://example.org/museum/acceptance" in answer


@pytest.mark.parametrize(("text", "claim"), [
    ("71 of 99 entries passed.", "71 of 99 means 89%."),
    ("The estimated count was 72 of 100.", "72 of 100 means exactly 72%."),
    ("The forecast lists 72 of 100.", "72 of 100 means exactly 72 percent."),
    ("The draft listed 21 eligible and 19 unverified entries.", "21 and 19 means 85% approved."),
    ("There were 21 active and 19 inactive.", "21 and 19 means 55 per cent active."),
    ("~72 of 100 entries.", "72 of 100 equals 72%."),
    ("An approximate count of ~72 of 100.", "72 of 100 equals 72%."),
])
def test_repeating_inputs_cannot_justify_a_new_unverified_percentage(text, claim):
    out = _render({"r": {"conclusion": text}}, f"SOURCE r | SUPPORT | {text}\n{claim}")
    assert "No exact match" in _unverified(out, claim) and text in out


def test_explicit_rate_in_words_is_recomputed():
    text = "72 of 100 entries passed."
    reply = f"SOURCE r | SUPPORT | {text}\n72 of 100 means exactly 45 percent."
    out = _render({"r": {"conclusion": text}}, reply)
    assert "72 out of 100 is 72%" in _unverified(out, "72 of 100 means exactly 45 percent.") and text in out


def test_a_subset_rate_with_other_counts_does_not_verify_a_new_population_rate():
    text = "80% of the sample passed. The sample covered 40 of 50 entries."
    claim = "80% of 40 of 50 means exactly 64% passed overall."
    out = _render({"r": {"conclusion": text}}, f"SOURCE r | SUPPORT | {text}\n{claim}")
    assert text in out and "No exact match in excerpts for 64%" in _unverified(out, claim)


@pytest.mark.parametrize(("other", "expected"), [
    ("North Museum reported 95 unique visitors in FY 2025.", "visits versus unique visitors"),
    ("North Museum reported 120 visits in Q1 2024.", "Q1 2025 versus Q1 2024"),
    ("North Museum reported 95 visits in FY25 Q1.", "Q1 2025 versus FY25 Q1"),
    ("North Museum Foundation reported 250 visits in Q1 2025.", "North Museum versus North Museum Foundation"),
    ("North Museum reported 95 visits in Q1 FY 2025.", "Q1 2025 versus Q1 FY 2025"),
    ("South Museum reported 95 visits in Q1 2025.", "North Museum versus South Museum"),
    ("North Museum reported 95 visits in Q1 2025.", "figures differ under the same labels"),
    ("North Museum recorded 120.0 visits in Q1 2025.", "figures match under the same labels"),
])
@pytest.mark.parametrize("role", ["SUPPORT", "CONFLICT"])
def test_report_comparison_checks_labels_without_selecting_a_winner(other, expected, role):
    first = "North Museum reported 120 visits in Q1 2025."
    rows = {k: {"findings": {"summary": value, "citations": [{"url": "https://example.org/" + k}]}}
            for k, value in (("old", first), ("new", other))}
    body = f"SOURCE old | {role} | {first}\nSOURCE new | {role} | {other}\nThe newer one definitely wins."
    answer = _render(rows, body)
    assert r"\n" not in answer
    note = _unverified(answer, "The newer one definitely wins.")
    assert "Comparison unresolved." in note and expected in note and "passages disagree" not in note
    assert answer.splitlines()[-2:] == [f"- “{first}” https://example.org/old", f"- “{other}” https://example.org/new"]


@pytest.mark.parametrize("extra", [
    "North Museum reported 95 visits in Q1 2025. Excludes staff.",
    "North Museum reported 95 visits in Q1 2025 (preliminary).",
    "North Museum projected 95 visits in Q1 2025.",
    "North Museum reported 95 visits.",
    "North Museum reported 95 visits in Q1 2025 and 120 in Q2 2025.",
    "Published January 2025. North Museum reported 95 visits in Q1 2024.",
])
def test_unclear_comparisons_keep_qualifiers_without_guessing_periods(extra):
    first = "North Museum reported 120 visits in Q1 2025."
    answer = _render({"a": {"conclusion": first}, "b": {"conclusion": extra}},
        f"SOURCE a | CONFLICT | {first}\nSOURCE b | CONFLICT | {extra}\nUse 95.")
    assert first in _unverified(answer, "Use 95.") and extra in answer
    assert "Comparison unresolved" in answer and "under the same labels" not in answer and "versus" not in answer


def test_mismatched_report_labels_keep_both_original_pins_in_reverse_order():
    one = "Depot recorded 300 kilograms in March 2025."
    two = "Depot recorded 0.3 tonnes in March 2025."
    rows = {k: {"id": k, "source": "research_job", "revision": i, "findings": {"summary": text}}
            for i, (k, text) in enumerate([("a", one), ("b", two)], 1)}
    pins = []
    answer = _saved([{"symbol": "QMUS", "items": list(rows.values())}],
        f"SOURCE b | SUPPORT | {two}\nSOURCE a | SUPPORT | {one}\nCHECK SCOPE", "QMUS", pins=pins)
    assert "tonnes versus kilograms" in answer
    assert [(p["record_id"], p["revision"], p["kind"]) for p in pins] == [("b", 2, "related"), ("a", 1, "related")]
    assert [answer.splitlines()[p["line"]] for p in pins] == [f"- “{two}”", f"- “{one}”"]


def test_different_unit_labels_may_represent_the_same_count():
    first = "North Museum reported 100 thousand visits in Q1 2025."
    second = "North Museum reported 100,000 visits in Q1 2025."
    result = _render({"a": {"conclusion": first}, "b": {"conclusion": second}},
        f"SOURCE a | CONFLICT | {first}\nSOURCE b | CONFLICT | {second}\nThe count grew 1,000 times.")
    assert "thousand visits versus visits" in result and "unit scale" in result
    assert "figures differ" not in _unverified(result, "The count grew 1,000 times.") and "passages disagree" not in result


def test_multiple_fields_prevent_cherry_picking_a_simple_difference():
    first = "North Museum reported 120 visits in Q1 2025."
    second = "North Museum reported 95 visits in Q2 2025."
    rows = {"a": {"findings": {"summary": first, "counterpoints": ["Reporting stopped in February."]}},
            "b": {"conclusion": second}}
    result = _render(rows, f"SOURCE a | CONFLICT | {first}\nSOURCE b | CONFLICT | {second}\nUse 95.")
    assert "Comparison unresolved" in result and "Reporting stopped in February." in result
    assert "versus" not in _unverified(result, "Use 95.")


@pytest.mark.parametrize("substitution", [
    "The East depot recorded 41 completed checks.",
    "The West depot recorded 41 cancelled checks.",
    "The West depot planned 41 completed checks.",
    "The West depot recorded 41 completed inspections.",
    "The West depot recorded 41 completed checks. East also passed.",
    "East completed all the checks.",
])
def test_same_quantity_is_not_evidence_for_a_changed_claim(substitution):
    quote = "The West depot recorded 41 completed checks."
    rows = {"r": {"conclusion": quote}}
    result = _render(rows, f"SOURCE r | SUPPORT | {quote}\n{substitution}")
    assert quote in _unverified(result, substitution)


@pytest.mark.parametrize("limit", [3, 5])
def test_unmatched_exact_reference_never_sends_unrelated_reports(limit):
    symbol = f"QMISSING{limit}"
    for n in range(12, 16):
        _report(symbol, [], f"M-{n} ledger", summary=f"M-{n} unrelated contents.")
    for question in ("Q-99", "Q99", "What about Q-99? Cite both records."):
        result = tools.saved_research(symbol, limit, question=question)
        assert result["items"] == [] and result["matched"] == 0
        assert result["issue"] == "missing_reference" and result["state"] == "partial"
        assert "unrelated contents" not in json.dumps(result)
        assert "reference" in sources._scope(result)
    wanted = _report(symbol, [], "Q-99", summary="Q99 recorded 51.")
    result = tools.saved_research(symbol, limit, question="Q99")
    assert [row["id"] for row in result["items"]] == [wanted["id"]]


@pytest.mark.parametrize("text", ["Q-999", "Q-12345678", "Cite both records for Q-1111."])
def test_long_reference_is_not_an_unrelated_number(text):
    symbol = "QLONGREF"
    _report(symbol, [], "Other", summary="Unrelated 999 or 1111 or 12345678.")
    result = tools.saved_research(symbol, 5, question=text)
    assert not result["items"] and result["issue"] == "missing_reference"


@pytest.mark.parametrize("body", [
    "The East depot completed 41 out of 50 checks, so 9 remain.",
    "41 cables and 50 switches, for 98 total.",
])
def test_derived_number_cannot_smuggle_in_a_different_subject(body):
    source = "The West depot completed 41 out of 50 checks."
    result = _render({"r": {"conclusion": source}}, f"SOURCE r | SUPPORT | {source}\n{body}")
    assert source in _unverified(result, body)


def test_overlap_is_computed_without_reusing_the_models_claim():
    for groups in ("12 A and 13 B among 20", "12 A and 13 A among 20", "12 A and 13 B among 10"):
        source = f"There were {groups} items."
        reply = _render({"r": {"conclusion": source}},
                                              f"SOURCE r | SUPPORT | {source}\nNorth had 99 overlap.")
        assert ("At least 5 overlap" in reply) == (groups == "12 A and 13 B among 20")
        assert source in _unverified(reply, "North had 99 overlap.")


@pytest.mark.parametrize("peer", ["NBIS", "QPEER"])
def test_independent_price_keeps_answer_when_optional_memory_empty(peer):
    answer = _desk_search(tools.saved_research, [
        ("get_quotes", {"symbols": ["NBIS"]}), ("get_saved_research", {"symbol": peer}), "The observed price is 94.35."],
        "What do today's observations show?", symbol="NBIS")
    assert "94.35" in answer and f"No saved results for {peer}" in answer


def test_empty_price_cannot_bypass_missing_memory_or_required_source():
    for ticker, question in [("QNOTFOUND", "What changed today?"), ("NBIS", "Check the saved records."),
                             ("NBIS", "Cite the source."), ("NBIS", "What about Q-998?")]:
        answer = _desk_search(tools.saved_research, [("get_quotes", {"symbols": [ticker]}),
                              ("get_saved_research", {"symbol": ticker}), "Unearned confidence."],
                              question, symbol=ticker)
        assert answer.startswith("Unearned confidence.")
        if question == "What about Q-998?":
            assert "No matching reference" in _evidence(answer) and "No verified passage" in _evidence(answer)
        else:
            assert _evidence(answer) == f"No saved results for {ticker}."


def test_model_separates_current_price_from_historical_context():
    record = _report("CRWV", ["One site was closed."], summary="Tuesday was quieter.")
    text = "The current observation is 131.20. Yesterday does not settle today."
    response = _desk_search(tools.saved_research, [("get_quotes", {"symbols": ["CRWV"]}),
                            ("get_saved_research", {"symbol": "CRWV"}),
                            f"SOURCE {record['id']} | SUPPORT | Tuesday was quieter.\n{text}"],
                            "How does today compare?", symbol="CRWV")
    assert "unverified" in _unverified(response, text)
    assert "Tuesday was quieter." in response and "One site was closed." in response
    assert "SOURCE " not in response


@pytest.mark.parametrize(("original", "misread"), [
    ("Gross margin fell.", "Gross margin rose."),
    ("The ramp could slip.", "The ramp slipped."),
    ("The library did not renew.", "The library renewed. There is no risk."),
    ("North improved.", "South improved."),
])
def test_prior_belief_is_not_confirmation(original, misread):
    response = _render({"r": {"source": "copilot", "conclusion": original}},
                                              f"SOURCE r | SUPPORT | {original}\n{misread}")
    assert original in _unverified(response, misread) and "Prior belief" in response


@pytest.mark.parametrize("question", ["What do the readings show?", "What did the investigation conclude?"])
def test_price_does_not_verify_a_partial_peer_claim(question):
    def partial(symbol, *args, **kwargs):
        return {"symbol": symbol, "state": "partial", "issue": "size", "scanned": 1,
                "items": [{"id": "peer", "findings": {"summary": "300 widgets shipped."}}]}
    answer = _desk_search(partial, [("get_quotes", {"symbols": ["NBIS"]}),
                                    ("get_saved_research", {"symbol": "PEER"}),
                                    "300 widgets shipped."], question, symbol="NBIS")
    assert "No verified passage" in _unverified(answer, "300 widgets shipped.") and "didn't fit" in answer


@pytest.mark.parametrize("question", ["What did the investigation conclude?", "What was my conclusion?",
                                      "Remind me what I thought.", "What did I say yesterday?"])
def test_a_price_cannot_count_as_evidence_of_a_past_belief(question):
    answer = _desk_search(tools.saved_research, [("get_quotes", {"symbols": ["NBIS"]}),
                          ("get_saved_research", {"symbol": "NBIS"}), "Your thesis holds."],
                          question, symbol="NBIS")
    assert answer == "Your thesis holds." + sources.NOTE_MARKER + "No saved results for NBIS."
