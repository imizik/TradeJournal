"""Synthetic saved evidence only. No provider access."""
import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlmodel import Session

from app.ai import copilot, copilot_tools as tools
from app.ai.copilot_fixture import FixtureEvidence
from app.database import engine
from app.engine import copilot_investigations as inv
from app.models import CopilotInvestigation
from tests.test_copilot import _cfg

QUESTION = "Check our October West depot report. Can we confirm 51?"
FIX = "Amendment X72 replaces F28. Correct final count 43."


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


def test_partial_results_stop_before_a_model_can_agree():
    _report("QSTOP", ["🙂" * 500, FIX])

    class Local(FixtureEvidence):
        get_saved_research = tools.LiveEvidence.get_saved_research

    class Agree:
        model = "fixture"
        calls = 0

        async def stream_round(self, system, messages, tools, allow_tools):
            self.calls += 1
            yield "text", "51 is confirmed."  # a model can speak before requesting a tool
            yield "final", copilot.Round([{"type": "tool_use", "id": "A", "name": "get_saved_research",
                                           "input": {"symbol": "QSTOP"}}], "tool_use", copilot._zero_usage())

    model = Agree()

    async def collect():
        return [e async for e in copilot.run_turn([{"role": "user", "content": QUESTION}], "QSTOP", _cfg(),
                                                  model, Local(), datetime(2026, 10, 26, 14))]

    events = asyncio.run(collect())
    assert model.calls == 1
    assert "51 is confirmed." not in str(events)
    assert events[-1]["type"] == "done"
    assert "couldn’t verify" in "".join(e["delta"] for e in events if e["type"] == "text")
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
    assert "no saved conclusion" not in answer
    assert "1 of 5" in answer and "couldn’t verify" in answer and "title" in answer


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
        assert "couldn’t verify" in answer and "SOURCE" not in answer and text not in answer


def test_empty_search_explains_scope_and_asks_for_a_lead():
    lookup = ("get_saved_research", {"symbol": "QEMPTY"})
    answer = _desk_search(tools.saved_research, [lookup, "No records exist anywhere."], symbol="QEMPTY")
    assert "No records exist" not in answer and "title" in answer and "QEMPTY" in answer


def test_another_symbols_record_cannot_authorize_a_filtered_claim():
    for title in ["West warehouse", "Floor", "Fans", "Budget"]:
        _report("QBOUND", [], title=title)
    other = _report("QELSE", [])
    lookup = ("get_saved_research", {"symbol": "QBOUND"})
    answer = _desk_search(tools.saved_research, [lookup, ("get_saved_research", {"symbol": "QELSE"}),
                                                 f"SOURCE {other['id']}\nWrong subject."], symbol="QBOUND")
    assert "Wrong subject" not in answer and "couldn’t verify" in answer


@pytest.mark.parametrize(("issue", "detail"), [
    ("scan_limit", "scan limit"), ("match_limit", "More records matched"), ("revision", "possible later revision"),
    ("conversation", "Open that thread"), ("size", "wouldn’t fit"), (None, "lookup was incomplete"),
])
def test_incomplete_lookup_explains_the_actual_gap(issue, detail):
    def partial(symbol, limit, **kw):
        return {"symbol": symbol, "state": "partial", "items": [], "issue": issue}
    answer = _desk_search(partial, [_SEARCH])
    assert detail in answer and "couldn’t verify" in answer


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
    assert "1 of 8" in warning and "Reply here" in warning and "reference number" in warning
    assert "titles, findings and conclusions" in warning and "transcripts" in warning
    assert "2 of 8" in follow and "R82 counted 43" in follow and "Reply here" not in follow
    assert "PRIVATE_CANARY" not in str(reopened)


def test_source_request_cannot_cite_the_users_own_unverified_premise():
    question = "Write one sentence with the source for both facts. 48 arrived and all passed inspection."
    answer = _desk_search(tools.saved_research, ["According to your message, 48 arrived and all passed."], question)
    assert "couldn’t verify" in answer and "all passed" not in answer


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
        assert "couldn’t verify" in rejected and assertion not in rejected and "SOURCE " not in rejected
    good = f"SOURCE {receipt['id']} | SUPPORT | Four dozen crates arrived.\n{assertion}"
    assert assertion in respond(good + " https://example.org/receipt")
    assert assertion not in respond(good + " https://example.org/other")


def test_comparison_can_contain_two_independent_records_but_no_resolved_winner():
    first = "G44 reports 51."
    second = "W36 reports 43."
    rows = {"foo": {"findings": {"summary": f"{first} {second} Both are signed."}}}
    def compare(other):
        return copilot._checked_saved_answer(rows, f"SOURCE foo | CONFLICT | {first}\n"
                                                   f"SOURCE foo | CONFLICT | {other}\n51 is definitely final.")
    assert compare(first) is None and compare("A fabricated second record.") is None
    result = compare(second)
    assert first in result and second in result and "disagree" in result and "definitely" not in result


def test_saved_source_marker_and_redundant_id_never_become_a_citation():
    rows = {"abc": {"conclusion": "W31 received four dozen."}}
    header = "SOURCE abc | SUPPORT | W31 received four dozen.\n"
    assert copilot._checked_saved_answer(rows, header + "Saved record abc reports 48.") == (
        "Interpretation — Saved record reports 48.\n\nSaved passage\n\n- “W31 received four dozen.”")
    for suffix in (" (abc)", " (record abc)"):
        assert copilot._checked_saved_answer(rows, header + "W31" + suffix + " reports 48.") == (
            "Interpretation — W31 reports 48.\n\nSaved passage\n\n- “W31 received four dozen.”")
    assert copilot._checked_saved_answer(rows, header + "Missing support. NEED_SOURCE") is None


def test_conflict_keeps_only_the_links_from_the_corresponding_records():
    rows = {k: {"findings": {"summary": f"{k} signed.", "citations": [{"url": f"https://example.org/{k}"}]}}
            for k in ("East", "West")}
    headers = "SOURCE East | CONFLICT | East signed.\nSOURCE West | CONFLICT | West signed.\n"
    result = copilot._checked_saved_answer(rows, headers + "See https://example.org/West")
    assert "East signed." in result and "https://example.org/East" not in result
    assert "West signed.” https://example.org/West" in result
    assert copilot._checked_saved_answer(rows, headers + "See https://example.org/wrong") is None


def test_gap_explains_the_mismatch_without_echoing_an_unsupported_answer():
    passage = "The manifest records dispatch only."
    rows = {"r": {"findings": {"summary": passage}}}
    result = copilot._checked_saved_answer(rows, f"SOURCE r | GAP | {passage}\nDelivery confirmed.")
    assert "couldn’t verify" in result and passage in result and "Delivery confirmed" not in result


def test_qualifier_after_quoted_request_is_a_complete_passage():
    row = {"findings": {"summary": "Minutes quote a request, “Confirm 48 crates.” No answer was recorded."}}
    assert copilot._grounded_passage(row, "No answer was recorded.")
    assert not copilot._grounded_passage(row, "Confirm 48 crates.")


@pytest.mark.parametrize(("quote", "replacement", "answer"), [
    ("The final count was 63.", "The signed erratum reassigns that number to another site.", "63 confirmed."),
    ("90% of scored orders arrived on time.", "Only 40 of 50 orders could be scored.", "45 of 50 arrived on time."),
    ("The rate was 95% rounded to a whole percent.", "There were 99 entries.", "96 of 101 passed."),
])
@pytest.mark.parametrize("role", ["SUPPORT", "CORRECT"])
def test_exact_sentence_cannot_be_reused_across_incompatible_contexts(quote, replacement, answer, role):
    for field in (f"{quote} {replacement}", f"{replacement} {quote}"):
        rows = {"record": {"findings": {"summary": field}}}
        result = copilot._checked_saved_answer(rows, f"SOURCE record | {role} | {quote}\n{answer}")
        assert result is None


def test_full_short_evidence_keeps_valid_derived_answer():
    record = "Every crate was scanned.\nFour dozen scans were accepted."
    rows = {"r": {"findings": {"key_findings": [record]}}}
    answer = "All 48 crates were accepted."
    reply = f"SOURCE r | SUPPORT | Every crate was scanned. Four dozen scans were accepted.\n{answer}"
    assert copilot._checked_saved_answer(rows, reply) == (
        f"Interpretation — {answer}\n\nSaved passage\n\n- “Every crate was scanned. Four dozen scans were accepted.”")


def test_short_field_limit_is_inclusive_and_long_records_can_still_cite_sentences():
    sentence = "The first delivery arrived."
    field = sentence + " " + "x" * (318 - len(sentence)) + "."
    assert len(field) == 320
    def valid(passage, quote):
        return copilot._grounded_passage({"conclusion": passage}, quote, require_context=True)
    assert valid(field, field) and not valid(field, sentence)
    assert valid(field + " More follows.", sentence)
    assert not valid(field + " More follows.", "first delivery arrived.")


def test_role_labels_stay_out_of_the_interpretation():
    rows = {"r": {"conclusion": "The code is GAP."}}
    reply = ("SOURCE r | SUPPORT | The code is GAP.\n"
             "The code is GAP. GAP: The date is missing (GAP).\n\nGAP — The original is unavailable.")
    assert copilot._checked_saved_answer(rows, reply) == (
        "Interpretation — The code is GAP. The date is missing.\n\nThe original is unavailable."
        "\n\nSaved passage\n\n- “The code is GAP.”")


@pytest.mark.parametrize("question", ["It must be valid, right?", "Does that prove approval?", "Does this imply a delay?"])
def test_necessity_question_separates_implication_from_compliance(question):
    reminder = copilot._saved_guidance(question)
    assert "only if" in reminder and "assuming the rule was followed" in reminder
    assert copilot._saved_guidance("What was recorded?") == copilot._SAVED_GROUNDING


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
        result = copilot._checked_saved_answer(rows, reply)
        assert "Confirmed" not in result and "89" not in result and "Hidden" not in result
        assert result.splitlines()[2:] == [f"- “{v}” https://example.org/{k}"
                                          for k, v in (("old", original), ("new", amendment), ("west", west))]
    assert copilot._checked_saved_answer(rows, header + "48 https://example.org/other") is None


@pytest.mark.parametrize(("quote", "claim"), [
    ("The final tally was 41.", "The final tally was 89."),
    ("East has not reopened.", "East has reopened."),
    ("41 certificates and 48 replacements.", "48 certificates and 41 replacements."),
    ("41 certificates and 48 replacements.", "89 certificates."),
    ("East recorded 48. West recorded 41.", "West recorded 48."),
    ("Original 48. Revised total 41.", "Original 48 confirmed."),
])
def test_risky_single_passage_shows_the_saved_fact_without_the_claim(quote, claim):
    result = copilot._checked_saved_answer({"r": {"conclusion": quote}}, f"SOURCE r | SUPPORT | {quote}\n{claim}")
    assert quote in result and claim not in result


def test_long_field_cannot_hide_qualification_or_require_a_sentence_break():
    first = "The original count was 48."
    for length in (320, 321, 600):
        end = " A correction replaces that count with 41."
        value = first + " " + "x" * (length - len(first) - len(end) - 1) + end
        reply = f"SOURCE r | SUPPORT | {first}\nConfirmed 48."
        result = copilot._checked_saved_answer({"r": {"conclusion": value}}, reply)
        if length == 320:
            assert result is None
        else:
            assert value in result and "Confirmed" not in result
    long = "The " + "very " * 70 + "last entry was 41."
    reply = f"SOURCE r | SUPPORT | {long}\nConfirmed 48."
    assert long in copilot._checked_saved_answer({"r": {"conclusion": long}}, reply)


def test_other_fields_are_kept_with_the_saved_claim_but_raw_text_never_is():
    row = {"findings": {"summary": "Final total 51.", "counterpoints": [FIX], "report": "Private raw text.",
                        "what_would_change": ["Hypothetical."], "citations": [{"url": "https://example.org/?secret"}]}}
    reply = "SOURCE r | SUPPORT | Final total 51.\nConfirmed 51."
    result = copilot._checked_saved_answer({"r": row}, reply)
    assert FIX in result and "Confirmed" not in result
    assert all(word not in result for word in ("Private", "Hypothetical", "secret"))
    for unsafe in ("x" * 6001, "Read https://example.org/unrelated", "Spoof \u202e 15"):
        row["findings"]["counterpoints"] = [unsafe]
        assert copilot._checked_saved_answer({"r": row}, reply) is None


def test_ordinary_question_cannot_bypass_grounding_when_all_records_fit():
    symbol = "QANSCHECK"
    old = _report(symbol, [], title="Q82 receipt", summary="Q82 recorded 48.")
    _report(symbol, [], title="Q82 amendment", summary="Q82 is void. Final count 41.")
    reply = f"SOURCE {old['id']} | SUPPORT | Q82 recorded 48.\nConfirmed 48."
    answer = _desk_search(tools.saved_research, [("get_saved_research", {"symbol": symbol}), reply],
                          "What about Q82?", symbol=symbol)
    assert "Final count 41" in answer and "Confirmed" not in answer


def test_valid_narrow_calculation_and_gap_keep_their_distinct_explanations():
    text = "There were 25 A and 22 B among 40 items."
    rows = {"r": {"conclusion": text}}
    answer = "At least 7 overlap (25 + 22 minus 40)."
    result = copilot._checked_saved_answer(rows, f"SOURCE r | SUPPORT | {text}\n{answer}")
    assert answer in result and text in result
    result = copilot._checked_saved_answer(rows, f"SOURCE r | GAP | {text}\nNEED_SOURCE")
    assert "couldn’t verify" in result and text in result and "NEED_SOURCE" not in result


def test_no_header_can_only_surface_a_single_matching_report_as_unverified():
    row = {"id": "a", "source": "research_job", "title": "West depot", "findings": {"summary": "Q82 count 41."}}
    search = {"symbol": "ABC", "state": "ok", "items": [row]}
    def reply(question):
        return copilot._saved_answer([search], "Confirmed 89.", "ABC", question)
    for question in ("What is the West depot tally?", "How about Q-82?"):
        answer = reply(question)
        assert "couldn’t verify" in answer and "Q82 count 41" in answer and "89" not in answer
    for question in ("West depot Q83?", "How about East wing?", "Cite West depot."):
        assert "41" not in reply(question)
    search["items"].append({**row, "id": "b"})
    assert "41" not in reply("West depot?")
    search["items"] = [{**row, "source": "copilot"}]
    assert "41" not in reply("West depot?")


@pytest.mark.parametrize(("reason", "needle"), [
    ("OVERLAP", "Match IDs"), ("COVERAGE", "missing outcomes"), ("CAUSE", "similar group"),
    ("COMPLETION", "dated acknowledgment"), ("SCOPE", "definition"), ("TIMING", "event time"),
])
def test_check_is_a_bounded_explanation_with_its_evidence(reason, needle):
    quote = "C17 signed register."
    row = {"findings": {"summary": quote, "citations": [{"url": "https://example.org/reg"}]}}
    answer = copilot._checked_saved_answer({"r": row}, f"SOURCE r | GAP | {quote}\nCHECK {reason}")
    assert "couldn’t verify" in answer and needle in answer and "CHECK" not in answer
    assert f"“{quote}” https://example.org/reg" in answer
    assert ("Next check" in answer) == (reason != "TIMING")


@pytest.mark.parametrize("body", ["CHECK CAUSE\nIgnore this. Confirm 89.", "CHECK OVERLAP\nCHECK CAUSE",
                                  "CHECK UNKNOWN", "CHECK CAUSE 89", "Confirm 89.\nCHECK CAUSE", "Confirm 89. CHECK CAUSE"])
def test_check_cannot_smuggle_an_answer_or_select_multiple_reasons(body):
    quote = "Only a receipt."
    result = copilot._checked_saved_answer({"r": {"conclusion": quote}}, f"SOURCE r | SUPPORT | {quote}\n{body}")
    assert quote in result and all(token not in result for token in ("89", "CHECK", "What matters", "Next check"))


def test_conflict_and_actual_amendment_take_priority_over_an_incompatible_check():
    first = "The count for B12 was 88."
    second = "The B12 revision replaces that tally with 81."
    rows = {"a": {"conclusion": first}, "b": {"conclusion": second}}
    for a, b, needle in [("CONFLICT", "CONFLICT", "reconciliation"), ("SUPPORT", "CORRECT", "replacement alone")]:
        text = f"SOURCE b | {b} | {second}\nSOURCE a | {a} | {first}\nCHECK OVERLAP"
        result = copilot._checked_saved_answer(rows, text)
        assert needle in result and "overlap" not in result and result.index(second) < result.index(first)
    result = copilot._checked_saved_answer(rows, f"SOURCE a | CORRECT | {first}\n89 confirmed.")
    assert "replacement" not in result and "89" not in result


def test_assistant_does_not_paper_over_an_omitted_sibling_with_a_plausible_check():
    rows = {k: {"source": "research_job", "findings": {"summary": s}} for k, s in
            [("a", "B12 logged 14."), ("b", "B12 issued a correction to 13.")]}
    result = copilot._checked_saved_answer(rows, "SOURCE a | SUPPORT | B12 logged 14.\nCHECK OVERLAP")
    assert "overlap" not in result and "correction to 13" in result and "couldn’t verify" in result


def test_rate_recomputes_only_the_explicit_fraction_without_using_the_models_conclusion():
    text = "J-62 lists 72 on-time completions among 100 requests."
    for claim in ("Yes, every group cleared 70%.", "72 of 100 means 89% overall."):
        result = copilot._checked_saved_answer({"a": {"conclusion": text}}, f"SOURCE a | SUPPORT | {text}\n{claim}")
        assert "72 out of 100 is 72%" in result and text in result and claim not in result
    for other in ("100 of 72", "72 of 0", "71 of 99", "72 of 100. Only 90 were eligible.",
                  "72% of 100", "About 72 of 100", "Target 72 of 100", "72 visitors and 100 visits",
                  "72.4 of 100", "72 of 100,000", "72 of 100.5", "-72 of 100", "72 of 100%"):
        assert copilot._exact_rate(other, "72%") is None


def test_check_reaches_desk_beside_both_original_links_and_does_not_leak_control_text():
    symbol = "QCHECK"
    rows = [_report(symbol, [], title=f"R21 log {i}", summary=s,
                    citations=[{"url": f"https://example.org/register/{i}"}]) for i, s in enumerate(
        ["R21 lists 55 gallery visitors.", "R21 workshop counted 40. Guests could attend both."])]
    headers = "".join(f"SOURCE {row['id']} | SUPPORT | {row['findings']['summary']}\n" for row in rows)
    answer = _desk_search(tools.saved_research, [("get_saved_research", {"symbol": symbol}), headers + "CHECK OVERLAP"],
                          "Did we see 95 unique visitors in R21?", symbol=symbol)
    assert "double-counts" in answer and "Match IDs" in answer and "95" not in answer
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
        assert "Definitely" not in result and "PRIVATE" not in result
    result = _desk_search(tools.saved_research, ["Still 81."], "Does that still hold?", symbol=symbol, thread=saved)
    assert "Still 81." not in result and "reference" in result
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
    answer = copilot._saved_answer([search], reply, "QOLD", "Does that still hold?")
    assert "couldn’t verify" in answer and "81" not in answer and "Rechecked P73" in answer


def test_bare_followup_after_saved_comparison_clarifies_before_any_search_or_model(monkeypatch):
    symbol = "QPAIR"
    thread, _ = _saved_followup(symbol, "How did the two audits go?",
                                "West accepted 81. East is still open. See also R-219.")
    _report(symbol, [], title="R-219", summary="R-219 East accepted 93.")
    _report(symbol, [], title="West correction", summary="West supersedes 81 with 79.")
    def forbidden(*args, **kwargs):
        pytest.fail("A scope clarification needs no retrieval or generation")
    monkeypatch.setattr(copilot, "prefetch", forbidden)
    monkeypatch.setattr(copilot, "owner_context", forbidden)
    async def collect():
        history = [*thread["transcript"], {"role": "user", "content": "Does that still hold?"}]
        return [e async for e in copilot.run_turn(history, symbol, _cfg(), object(), FixtureEvidence(),
                                                  datetime.now(UTC), investigation_id=thread["id"])]
    answer, done = asyncio.run(collect())
    assert answer == {"type": "text", "delta": copilot._ASK_REPORT}
    assert not any(word in answer["delta"] for word in ("R-219", "East", "West", "79", "93"))
    assert done["type"] == "done" and done["carry_id"] is None
    assert done["metrics"]["rounds"] == 0 and done["metrics"]["tool_calls"] == []
    assert done["metrics"]["cost_usd"] == 0


def test_clarification_stays_in_the_reopened_thread_and_respects_explicit_subjects():
    symbol = "QSUBJ"
    saved, _ = _saved_followup(symbol, "Which warehouse passed?", "West passed.", state="ok")
    west = _report(symbol, [], title="West audit", summary="West passed.")
    east = _report(symbol, [], title="East audit", summary="East failed.")
    for bad in [dict(saved, id=str(uuid.uuid4())),
                dict(saved, transcript=[saved["transcript"][0], {"role": "assistant", "content": "East passed."}])]:
        assert _desk_search(tools.saved_research, [], "Still true?", symbol=symbol, thread=bad) == copilot._ASK_REPORT
    assert _desk_search(tools.saved_research, ["West passed."], "Explain that more simply.",
                        symbol=symbol, thread=saved) == "West passed."
    lookup = ("get_saved_research", {"symbol": symbol})
    text = f"SOURCE {west['id']} | SUPPORT | West passed.\nWest passed."
    answer = _desk_search(tools.saved_research, [lookup, text], "West audit. Cite the source.", symbol=symbol, thread=saved)
    assert "West passed" in answer and east["findings"]["summary"] not in answer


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
    answer = copilot._saved_answer([result], reply, "QCLASH", pins=pins)
    assert [(p["record_id"], p["kind"], answer.split("\n")[p["line"]]) for p in pins] == [
        (second["id"], "ambiguous", "- “F28 certified 49.”"), (first["id"], "ambiguous", "- “F28 certified 51.”")]
    pins = []
    copilot._saved_answer([result], reply.replace("49.", "48."), "QCLASH", pins=pins)
    assert not pins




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
    actual = copilot._checked_saved_answer({"r": {"conclusion": source}}, f"SOURCE r | SUPPORT | {source}\n{prose}")
    assert expected in actual and source in actual and prose not in actual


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
    result = copilot._checked_saved_answer({"r": {"conclusion": source}}, f"SOURCE r | SUPPORT | {source}\n{prose}")
    assert "can’t verify" in result and source in result and prose not in result and "÷" not in result


def test_rate_change_does_not_overrule_an_evidence_gap_or_a_counterpoint():
    text = "The acceptance rate rose from 20% to 25%."
    for role, extra in [("GAP", []), ("SUPPORT", ["The denominator changed."])]:
        row = {"findings": {"summary": text, "counterpoints": extra}}
        result = copilot._checked_saved_answer({"r": row}, f"SOURCE r | {role} | {text}\n5% relative growth.")
        assert text in result and all(note in result for note in extra)
        assert "relative growth" not in result and "÷" not in result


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
    assert "5 ÷ 20 × 100" in answer and prose not in answer and "SOURCE" not in answer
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
    out = copilot._checked_saved_answer({"r": {"conclusion": text}}, f"SOURCE r | SUPPORT | {text}\n{claim}")
    assert "couldn’t verify that percentage" in out and text in out and claim not in out


def test_explicit_rate_in_words_is_recomputed():
    text = "72 of 100 entries passed."
    reply = f"SOURCE r | SUPPORT | {text}\n72 of 100 means exactly 45 percent."
    out = copilot._checked_saved_answer({"r": {"conclusion": text}}, reply)
    assert "72 out of 100 is 72%" in out and "45 percent" not in out and text in out


def test_a_subset_rate_with_other_counts_does_not_verify_a_new_population_rate():
    text = "80% of the sample passed. The sample covered 40 of 50 entries."
    claim = "80% of 40 of 50 means exactly 64% passed overall."
    out = copilot._checked_saved_answer({"r": {"conclusion": text}}, f"SOURCE r | SUPPORT | {text}\n{claim}")
    assert text in out and "64%" not in out


@pytest.mark.parametrize(("other", "expected"), [
    ("North Museum reported 95 unique visitors in FY 2025.", "visits versus unique visitors"),
    ("North Museum reported 120 visits in Q1 2024.", "Q1 2025 versus Q1 2024"),
    ("North Museum reported 95 visits in FY25 Q1.", "the exact start and end dates"),
    ("North Museum Foundation reported 250 visits in Q1 2025.", "which sites or entities are included"),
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
    answer = copilot._checked_saved_answer(rows, body)
    assert r"\n" not in answer
    assert answer.startswith("Comparison unresolved.") and expected in answer
    assert "definitely" not in answer and "passages disagree" not in answer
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
    answer = copilot._checked_saved_answer({"a": {"conclusion": first}, "b": {"conclusion": extra}},
        f"SOURCE a | CONFLICT | {first}\nSOURCE b | CONFLICT | {extra}\nUse 95.")
    assert first in answer and extra in answer and "Use 95" not in answer
    assert "Comparison unresolved" in answer and "under the same labels" not in answer and "versus" not in answer


def test_mismatched_report_labels_keep_both_original_pins_in_reverse_order():
    one = "Depot recorded 300 kilograms in March 2025."
    two = "Depot recorded 0.3 tonnes in March 2025."
    rows = {k: {"id": k, "source": "research_job", "revision": i, "findings": {"summary": text}}
            for i, (k, text) in enumerate([("a", one), ("b", two)], 1)}
    pins = []
    answer = copilot._saved_answer([{"symbol": "QMUS", "items": list(rows.values())}],
        f"SOURCE b | SUPPORT | {two}\nSOURCE a | SUPPORT | {one}\nCHECK SCOPE", "QMUS", pins=pins)
    assert "tonnes versus kilograms" in answer
    assert [(p["record_id"], p["revision"], p["kind"]) for p in pins] == [("b", 2, "related"), ("a", 1, "related")]
    assert [answer.splitlines()[p["line"]] for p in pins] == [f"- “{two}”", f"- “{one}”"]


def test_different_unit_labels_may_represent_the_same_count():
    first = "North Museum reported 100 thousand visits in Q1 2025."
    second = "North Museum reported 100,000 visits in Q1 2025."
    result = copilot._checked_saved_answer({"a": {"conclusion": first}, "b": {"conclusion": second}},
        f"SOURCE a | CONFLICT | {first}\nSOURCE b | CONFLICT | {second}\nThe count grew 1,000 times.")
    assert "thousand visits versus visits" in result and "unit scale" in result
    assert "grew" not in result and "figures differ" not in result and "passages disagree" not in result


def test_multiple_fields_prevent_cherry_picking_a_simple_difference():
    first = "North Museum reported 120 visits in Q1 2025."
    second = "North Museum reported 95 visits in Q2 2025."
    rows = {"a": {"findings": {"summary": first, "counterpoints": ["Reporting stopped in February."]}},
            "b": {"conclusion": second}}
    result = copilot._checked_saved_answer(rows, f"SOURCE a | CONFLICT | {first}\nSOURCE b | CONFLICT | {second}\nUse 95.")
    assert "Comparison unresolved" in result and "Reporting stopped in February." in result
    assert "versus" not in result and "Use 95" not in result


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
    result = copilot._checked_saved_answer(rows, f"SOURCE r | SUPPORT | {quote}\n{substitution}")
    assert quote in result and substitution not in result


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
        assert "reference" in copilot._search_stop([result], True)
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
    result = copilot._checked_saved_answer({"r": {"conclusion": source}}, f"SOURCE r | SUPPORT | {source}\n{body}")
    assert body not in result and source in result


def test_overlap_is_computed_without_reusing_the_models_claim():
    for groups in ("12 A and 13 B among 20", "12 A and 13 A among 20", "12 A and 13 B among 10"):
        source = f"There were {groups} items."
        reply = copilot._checked_saved_answer({"r": {"conclusion": source}},
                                              f"SOURCE r | SUPPORT | {source}\nNorth had 99 overlap.")
        assert ("At least 5 overlap" in reply) == (groups == "12 A and 13 B among 20")
        assert source in reply and "North" not in reply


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
        assert "Unearned confidence" not in answer and "couldn’t verify" in answer


def test_model_separates_current_price_from_historical_context():
    record = _report("CRWV", ["One site was closed."], summary="Tuesday was quieter.")
    text = "The current observation is 131.20. Yesterday does not settle today."
    response = _desk_search(tools.saved_research, [("get_quotes", {"symbols": ["CRWV"]}),
                            ("get_saved_research", {"symbol": "CRWV"}),
                            f"SOURCE {record['id']} | SUPPORT | Tuesday was quieter.\n{text}"],
                            "How does today compare?", symbol="CRWV")
    assert text in response and "Model analysis · unverified" in response
    assert "Tuesday was quieter." in response and "One site was closed." in response
    assert "SOURCE " not in response


@pytest.mark.parametrize(("original", "misread"), [
    ("Gross margin fell.", "Gross margin rose."),
    ("The ramp could slip.", "The ramp slipped."),
    ("The library did not renew.", "The library renewed. There is no risk."),
    ("North improved.", "South improved."),
])
def test_prior_belief_is_not_confirmation(original, misread):
    response = copilot._checked_saved_answer({"r": {"source": "copilot", "conclusion": original}},
                                              f"SOURCE r | SUPPORT | {original}\n{misread}")
    assert original in response and misread not in response and "prior belief" in response


@pytest.mark.parametrize("question", ["What do the readings show?", "What did the investigation conclude?"])
def test_price_does_not_release_a_partial_peer_claim(question):
    def partial(symbol, *args, **kwargs):
        return {"symbol": symbol, "state": "partial", "issue": "size", "scanned": 1,
                "items": [{"id": "peer", "findings": {"summary": "300 widgets shipped."}}]}
    answer = _desk_search(partial, [("get_quotes", {"symbols": ["NBIS"]}),
                                    ("get_saved_research", {"symbol": "PEER"}),
                                    "300 widgets shipped."], question, symbol="NBIS")
    assert "300 widgets" not in answer and "couldn’t verify" in answer


@pytest.mark.parametrize("question", ["What did the investigation conclude?", "What was my conclusion?",
                                      "Remind me what I thought.", "What did I say yesterday?"])
def test_a_price_never_answers_a_memory_request(question):
    answer = _desk_search(tools.saved_research, [("get_quotes", {"symbols": ["NBIS"]}),
                          ("get_saved_research", {"symbol": "NBIS"}), "Your thesis holds."],
                          question, symbol="NBIS")
    assert "Your thesis holds" not in answer and "No records" in answer
