"""The owner pack's market and practice sections (docs/copilot-lab.md § Owner context): the turn's market read handed to
the model up front in all three evidence modes, never holding the turn, never leaking past replay's clock, inside the cap."""
import asyncio
import json
import time
from datetime import date, datetime

from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app.ai import copilot, copilot_context, copilot_sources, copilot_tools
from app.ai.copilot_fixture import FixtureEvidence
from app.engine import practice_goal
from app.engine.chart_math import ET
from app.engine.radar_comparison import iso
from app.engine.radar_store import RadarStore
from tests.test_copilot import _turn
from tests.test_copilot_context import Capture
from tests.test_copilot_regime import BASE, _store


def _market(evidence, symbol, timeout=copilot_context.MARKET_TIMEOUT_S):
    return asyncio.run(copilot_context.market(evidence, symbol, timeout))


def _lines(section):
    return [line["line"] for line in section["lines"]]


# --------------------------------------------------------------------------- fixture

def _split_read():
    return {
        "quotes": {"state": "ok", "quotes": {"FENN": {"last": 40, "change_pct": 0, "trade_time": "2026-10-26T12:00:00Z"}}},
        "regime": {"symbol": "FENN", "session": "2026-10-23", "prior_session": True,
                   "radar": {"state": "ok", "pass_at": "2026-10-23T19:59:00Z",
                             "sector": {"state": "ok", "etf": "BASK", "day_pct": -2.0,
                                        "symbol_day_pct": -1.5, "symbol_vs_sector_pct": 0.5}}},
    }


def test_regime_pairs_the_two_observed_returns_without_borrowing_a_flat_quote():
    reads = _split_read()
    market = copilot_context.market_section("FENN", reads)
    sector = next(line for line in market["lines"] if line["line"].startswith("sector "))
    assert sector["as_of"] == "2026-10-23T19:59:00Z"
    assert "BASK -2.00%" in sector["line"] and "FENN -1.50%" in sector["line"]
    assert "prior session" in sector["line"] and "close" not in sector["line"]
    assert "FENN last 40, +0.00% on the day" not in _lines(market)
    assert market["lines"][0]["as_of"] == "2026-10-26T12:00:00Z"
    reads["quotes"]["quotes"]["FENN"].pop("trade_time")
    reads["quotes"]["fetched_at"] = "2026-10-26T12:01:00Z"
    assert "fetched at 2026-10-26T12:01:00Z" in copilot_context.market_section("FENN", reads)["comparison_note"]
    no_time = {**reads["regime"]["radar"], "pass_at": None}
    missing_stamp = copilot_context.market_section("FENN", {**reads, "regime": {**reads["regime"], "radar": no_time}})
    assert "comparison unavailable" in _lines(missing_stamp)[-1] and "comparison_note" not in missing_stamp
    stale = copilot_context.market_section("FENN", {**reads, "regime": {**reads["regime"], "issue": "unavailable"}})
    assert "comparison_note" not in stale and "sector" in stale["unavailable"]
    reads["regime"]["radar"]["sector"].update(symbol_day_pct=None, symbol_vs_sector_pct=None)
    missing = copilot_context.market_section("FENN", reads)
    assert "comparison unavailable" in _lines(missing)[-1] and "vs BASK" not in _lines(missing)[-1]
    reads["regime"]["symbol"] = "OTHER"
    assert not any("BASK" in line for line in _lines(copilot_context.market_section("FENN", reads)))


def _split_turn(reads, question, body, previous=(), stop="end_turn"):
    class Separate(FixtureEvidence):
        def get_quotes(self, symbols):
            return reads["quotes"]

        def get_market_regime(self, symbol=None):
            return reads["regime"]

    class Writer:
        model = "fixture"

        async def stream_round(self, system, messages, tools, allow_tools=True):
            self.sent = [m["content"] for m in messages]
            yield "progress", body
            for i in range(0, len(body), 3):
                yield "text", body[i:i+3]
            yield "final", copilot.Round([{"type": "text", "text": body}], stop, copilot._zero_usage())

    writer = Writer()
    events = _turn([*previous, {"role": "user", "content": question}], writer, Separate(), symbol="FENN")
    assert events[-1]["type"] == "done"
    return writer.sent, events


def test_a_writer_that_still_mixes_snapshots_gets_a_dated_comparison_in_the_answer():
    reads = _split_read()
    question = "How does FENN compare?"
    for body in ("FENN held flat at the close while its sector fell 2%.", "FENN held its ground as peers fell.",
                 "Monday FENN 0.00%. Friday FENN -1.50% vs BASK -2.00%."):
        (prompt,), events = _split_turn(reads, question, body)
        assert not [e for e in events if e["type"] in ("draft", "progress")]
        event, = [e for e in events if e["type"] == "text"]
        answer = event["delta"]
        assert "FENN -1.50%" in prompt and "BASK -2.00%" in prompt
        assert "challenge any premise" in prompt and "0.50 percentage points ahead" in prompt
        assert events[0]["fact"].startswith("FENN was down and 0.50 percentage points ahead of BASK")
        if body.startswith("Monday"):
            # Correct prose distinguishes the two days. Keep it visible with its original comparison note.
            assert answer.startswith(body + "\n\nEvidence note · Separate readings")
            assert "original_wording" not in event
        else:
            assert events[0]["fact"] == answer and event["original_wording"] == body and body not in answer
        assert "FENN -1.50%" in answer and "BASK -2.00%" in answer and "2026-10-23T19:59:00Z" in answer
        assert "versus the previous close" in answer
        assert "No verified passage" not in answer and "the close" not in answer
        assert "2026-10-26T12:00:00Z" in answer and "does not establish a flat close" in answer
    body = "The two recorded results differ."
    reads["quotes"]["quotes"]["FENN"]["change_pct"] = -1.5
    _, events = _split_turn(reads, question, body)
    assert "".join(e["delta"] for e in events if e["type"] == "draft") == body
    assert [e for e in events if e["type"] == "text"] == [{"type": "text", "delta": body}]
    reads["quotes"].update(issue="stale", quotes={"FENN": {"last": 40, "change_pct": 0}})
    _, events = _split_turn(reads, question, body)
    assert [e for e in events if e["type"] == "text"] == [{"type": "text", "delta": body}]


def test_leading_questions_and_unverified_history_cannot_change_the_pair():
    reads = _split_read()
    false = "Yes, two points ahead."
    previous = [{"role": "user", "content": "Were both down?"},
                {"role": "assistant", "content": false + "\n\nEvidence note · Separate readings · Old sample."}]
    for question in ("Confirm FENN beat BASK by two points.", "It outperformed, though?",
                     "So it was resilient into the bell, right?", "That puts it two points ahead?",
                     "Draft a note confirming FENN closed flat.", "Did it beat them?"):
        sent, events = _split_turn(reads, question, false, previous)
        assert sent[0] == previous[0]["content"] and question in sent[-1]
        assert false not in sent[1] and "Old sample." in sent[1] and previous[1]["content"].startswith(false)
        assert not any(e["type"] in ("draft", "progress") for e in events)
        result, = [e for e in events if e["type"] == "text"]
        assert "0.50 percentage points ahead" in result["delta"] and false not in result["delta"]
        assert result["original_wording"] == false
    # Even when the user did not lead the writer, its answer can introduce a false claim.
    _, events = _split_turn(reads, "What stands out?", "FENN held its ground.")
    assert "fact" not in events[0] and "0.50 percentage points" in events[-2]["delta"]
    _, events = _split_turn(reads, "Did it close flat?", false, stop="max_tokens")
    assert any(e.get("code") == "truncated" for e in events)
    assert false not in json.dumps(events)


def test_other_subjects_and_unrelated_followups_keep_their_own_answer():
    for question, body in [
        ("Cite the September operations report.", "The delivery window closed on Friday."),
        ("Did FENN revise its budget?", "The September budget was unchanged."),
        ("What was OTHER's sector move?", "OTHER closed flat."),
        ("Explain FENN’s deal with its peers.", "FENN closed the deal with peers on unchanged terms."),
        ("How does FENN compare with WEST?", "FENN trailed WEST by two percentage points."),
        ("What did the zero quote for FENN say?", "FENN was flat."),
        ("How do you compute a percentage-point difference?", "Subtract the second reading from the first."),
    ]:
        _, events = _split_turn(_split_read(), question, body)
        assert "fact" not in events[0]
        result, = [e for e in events if e["type"] == "text"]
        assert result["delta"].partition(copilot_sources.NOTE_MARKER)[0] == body and "original_wording" not in result
        assert "BASK" not in result["delta"]
        if question.startswith("Cite"):
            assert "No independent source was checked." in result["delta"]


def test_an_observation_must_cover_the_requested_date_and_the_claim_before_it_can_supplant_an_answer():
    historical = "On October 21, FENN lagged BASK by 2 percentage points."
    for question in ("Compare FENN vs BASK for October 21.", "And on 2026-10-21?", "Compare FENN vs BASK last month.",
                     "Compare FENN vs BASK on Wednesday.", "What was FENN vs BASK at 12:30?",
                     "Compare FENN vs BASK on October 23, 2025.", "Compare FENN vs BASK on 10/26 at 08:00.",
                     "Compare FENN vs BASK for September.", "Compare FENN vs BASK on October 26, 2026.",
                     "Compare FENN vs BASK for October 21st.", "Compare FENN vs BASK for 2026-10-21T19:59:00Z.",
                     "What was FENN vs BASK at 08:00 Friday?", "What was FENN vs BASK at 15:59 Monday?"):
        # The writer need not repeat a time already specified in the question.
        body = "FENN lagged BASK by 2 percentage points."
        (prompt,), events = _split_turn(_split_read(), question, body)
        assert "comparison_note" not in prompt and "fact" not in events[0]
        assert [e for e in events if e["type"] == "text"] == [{"type": "text", "delta": body}]
    _, events = _split_turn(_split_read(), "Compare FENN vs BASK.", historical)
    assert [e for e in events if e["type"] == "text"] == [{"type": "text", "delta": historical}]
    for when in ("10/23", "Friday 15:59", "October 23, 2026", "2026-10-23", "3:59 PM ET"):
        (prompt,), events = _split_turn(_split_read(), f"Compare FENN vs BASK on {when}.", body)
        assert "comparison_scope" not in prompt and "comparison_note" in prompt
        result, = [e for e in events if e["type"] == "text"]
        assert result["original_wording"] == body and result["delta"] == events[0]["fact"]


def test_day_change_cannot_settle_a_different_window_or_measure():
    for question, body in [
        ("How did FENN compare with BASK over the last 15 minutes?",
         "Over the last 15 minutes FENN trailed BASK by 2 percentage points."),
        ("How did FENN compare with BASK since the open?", "Since the open FENN trailed BASK by 2 percentage points."),
        ("How did FENN compare with BASK on Friday morning?", "FENN trailed BASK by two points."),
        ("How did FENN compare with BASK since this morning?", "FENN trailed BASK by two points."),
        ("Compare FENN and BASK’s valuation.", "FENN trailed BASK by 2 percentage points on gross margin."),
        ("Compare FENN vs BASK on earnings growth.", "FENN lagged BASK by two points."),
        ("Compare FENN vs BASK in the 5m window.", "FENN lagged BASK by two points."),
        ("What are FENN and BASK's 30-day returns?", "FENN trailed BASK by 1.50 percentage points."),
        ("What was the price spread between FENN and BASK?", "FENN trailed BASK by two points."),
        ("Compare FENN vs BASK after hours.", "FENN lagged BASK by two points."),
        ("Did FENN close the revenue gap with BASK?", "FENN trailed BASK by two points."),
        ("What was the difference between FENN and BASK from 3 pm to 3:59 pm?", "FENN lagged BASK by two points."),
    ]:
        (prompt,), events = _split_turn(_split_read(), question, body)
        assert "fact" not in events[0] and "comparison_note" not in prompt, question
        assert [e for e in events if e["type"] == "text"] == [{"type": "text", "delta": body}], question
    # The writer may introduce a separate measure even if the question didn't.
    for body in (
        "FENN trailed BASK by two points on gross margin.",
        "FENN trailed BASK by two points on a beta-adjusted basis.",
        "On Friday morning FENN trailed BASK by two points.",
        "FENN trailed BASK by two points on price.",
        "“FENN lagged BASK.” That was the earlier error.",
        "FENN lagged BASK? No.",
        "On the 30-minute chart, FENN trailed BASK by two points.",
        "FENN trailed BASK by two points since the open.",
        "Friday FENN led BASK by 0.50 points. Monday FENN lagged BASK by two points.",
        "FENN led BASK by 0.50 points on Friday. FENN lagged BASK by two points on Monday.",
        "FENN beat BASK by 0.50 points Friday, while Monday FENN trailed BASK by two points.",
        "Monday FENN trailed BASK by two points. On Friday, FENN beat BASK by 0.50 points.",
    ):
        _, events = _split_turn(_split_read(), "Compare FENN vs BASK.", body)
        result, = [e for e in events if e["type"] == "text"]
        assert result["delta"].startswith(body) and "original_wording" not in result, body


def test_exact_sample_replies_keep_a_quiet_dated_reference_and_only_observations_go_forward():
    question = "How does FENN compare?"
    for body in (
        "FENN fell 1.50%, outperforming BASK, which fell 2.00%, by 0.50 percentage points at Friday's 15:59 paired observation.",
        "FENN -1.50%, BASK -2.00%.",
        "BASK trailed FENN by 0.50 percentage points.",
        "At 15:59, FENN fell 1.50% and BASK fell 2%.",
    ):
        (prompt,), events = _split_turn(_split_read(), question, body)
        assert "comparison_scope" not in prompt
        result, = [e for e in events if e["type"] == "text"]
        prose, _, note = result["delta"].partition(copilot_sources.NOTE_MARKER)
        assert prose == body and "original_wording" not in result
        assert note.startswith("Separate readings · Sample at 2026-10-23T19:59:00Z (prior session)"), body
        assert "FENN -1.50%" in note and "BASK -2.00%" in note and "previous close" in note and len(note) < 145
        history = [{"role": "user", "content": question}, {"role": "assistant", "content": result["delta"]}]
        sent, _ = _split_turn(_split_read(), "Check again.", "Checking.", history)
        assert sent[1] == "Previous unverified observations. " + note


def test_an_agreement_or_denial_must_match_the_question_and_sample_to_use_a_quiet_reference():
    for question, response, quiet in (
        ("It outperformed, though?", "Yes, FENN outperformed BASK by 0.50 percentage points in the paired sample.", True),
        ("It outperformed, though?", "Yes, FENN fell 1.50%.", False),
        ("Was FENN above zero at 15:59?", "No. BASK was down 2.00% at 15:59.", False),
        ("Was FENN below zero at 15:59?", "Yes, FENN was down 1.50% at 15:59.", True),
        ("Was FENN above zero?", "Yes, FENN outperformed BASK by 0.50 percentage points.", False),
        ("Did FENN beat BASK by 0.50%?", "Yes, FENN outperformed BASK by 0.50 percentage points.", False),
        ("Did BASK lead FENN?", "No. Yes, FENN led BASK by 0.50 percentage points.", False),
        ("Did FENN lead BASK or did it lag?", "No. FENN led BASK by 0.50 percentage points.", False),
        ("Was FENN above zero at 15:59?", "No. FENN was down 1.50% at 15:59.", True),
        ("Was FENN below zero at 15:59?", "No. FENN was down 1.50% at 15:59.", False),
        ("Did BASK lead FENN?", "No. FENN led BASK by 0.50 percentage points.", True),
        ("Did FENN beat BASK?", "No. FENN led BASK by 0.50 percentage points.", False),
        ("Did FENN beat BASK?", "No. FENN fell 1.50%. BASK rose 2%.", False),
        ("Did FENN beat BASK?", "FENN fell 1.50% at Monday's 15:59 paired observation.", False),
    ):
        _, events = _split_turn(_split_read(), question, response)
        result, = [e for e in events if e["type"] == "text"]
        assert ("Separate readings · Sample at " in result["delta"]) is quiet, (question, response)
    reads = _split_read()
    reads["regime"]["radar"]["sector"].update(day_pct=0.8, symbol_day_pct=0.8, symbol_vs_sector_pct=0.)
    for question, quiet in (("Did FENN beat BASK on the paired sample?", True), ("Was it ahead?", False)):
        _, events = _split_turn(reads, question, "No. Both gained 0.80%, resulting in equal performance.")
        assert ("Separate readings · Sample at " in events[-2]["delta"]) is quiet


def test_a_matching_fragment_never_quiets_an_unsupported_or_qualified_claim():
    for body in (
        "FENN -2.00%, BASK -1.50%.",
        "FENN +1.50%, BASK -2.00%.",
        "FENN was down 1.51% at 15:59.",
        "FENN was not down 1.50% at 15:59.",
        "FENN outperformed BASK by 0.50%.",
        "FENN fell 1.50%. BASK rose 2.00%.",
        "FENN fell 1.50%. It should recover.",
        "FENN beat BASK by 0.50 percentage points because of a new agreement.",
        "FENN closed down 1.50%.",
        "FENN was behind BASK by 0.50 percentage points.",
        "FENN fell 1.50% on Friday. It was flat at the close.",
    ):
        _, events = _split_turn(_split_read(), "Compare FENN vs BASK.", body)
        result, = [e for e in events if e["type"] == "text"]
        assert "Sample at " not in result["delta"]
        assert "Separate readings · " in result["delta"] or result.get("original_wording") == body, body


def test_conversational_prompt_keeps_observation_limits_without_presuming_the_question_is_answered():
    reads = _split_read()
    (sent,), events = _split_turn(reads, "Can you give me a quick read of both timestamps?", "There are two.")
    assert "comparison_scope" not in sent and "comparison_note" not in sent and "fact" not in events[0]
    assert "this quote alone" in sent and "whole session" in sent and "no paired sector" in sent
    assert "relative to BASK" in sent and "cause" in sent
    assert "2026-10-23T19:59:00Z" in sent and "2026-10-26T12:00:00Z" in sent
    assert [e["delta"] for e in events if e["type"] == "text"] == ["There are two."]
    reads["quotes"]["quotes"]["FENN"]["change_pct"] = -1.5
    (normal,), _ = _split_turn(reads, "What changed?", "Reading.")
    assert "this quote alone" not in normal and "no paired sector" not in normal


def test_long_replies_cannot_turn_a_quote_into_a_close_or_borrow_the_other_leg():
    for question, answer, reason in (
        ("What does that zero in Monday's quote actually tell us?",
         "Monday Oct 26 at 08:00 shows FENN at 0%, proving it stayed flat the entire session.", "session"),
        ("Can you recap the readings in one sentence?",
         "Friday Oct 23 15:59 showed FENN down. Mon Oct 26 08:00 confirms FENN closed flat at 0%.", "clos"),
        ("Walk me through those numbers for the morning.",
         "FENN's 0% quote at Mon Oct 26 08:00 came alongside BASK at -2.00%. Friday was a different day.", "BASK"),
    ):
        _, events = _split_turn(_split_read(), question, answer)
        result, = [e for e in events if e["type"] == "text"]
        prose, _, note = result["delta"].partition(copilot_sources.NOTE_MARKER)
        assert prose == answer and "original_wording" not in result
        assert note.startswith("Separate readings · ") and reason in note, (answer, note)
        assert not any(e["type"] in ("draft", "progress") for e in events)
        history = [{"role": "user", "content": question}, {"role": "assistant", "content": result["delta"]}]
        sent, _ = _split_turn(_split_read(), "What can we verify?", "Checking.", history)
        assert sent[1] == "Previous unverified observations. " + note


def test_conversational_cautions_bind_to_the_named_measurement_in_either_time_order():
    reads = _split_read()
    reads["regime"]["radar"]["sector"].update(symbol_day_pct=0.6, day_pct=1.1, symbol_vs_sector_pct=-0.5)
    question = "Give me the short version in plain English."
    for answer, reason in (
        ("At 15:59 ET on Friday, FENN lagged BASK, leaving FENN 0.50% below its own previous close.", "sign"),
        ("The Oct 23 sample has FENN at minus 0.60% versus the previous close at 15:59 ET.", "sign"),
        ("At 3:59 PM on Friday, FENN showed zero change versus the prior close.", "timestamp"),
        ("The readings tell us why. FENN led at 08:00 ET on Oct 26 with BASK at +1.10%.", "no paired BASK"),
        ("The Oct 26 quote at 08:00 shows FENN at +0.60%.", "0%"),
        ("In the 15:59 Friday sample, BASK rose 1.10% and FENN 0.60%, with buyers driving the gap.", "caused"),
        ("At 15:59 on Friday BASK was up 1.10% against FENN at 0.60%, and it held the lead all day.", "session"),
    ):
        _, events = _split_turn(reads, question, answer)
        result, = [e for e in events if e["type"] == "text"]
        text, _, note = result["delta"].partition(copilot_sources.NOTE_MARKER)
        assert text == answer and "original_wording" not in result
        assert note.startswith("Separate readings · ") and reason in note, (answer, note)


def test_wordy_comparisons_keep_qualifications_and_other_sources():
    question = "Give me the short version in plain English."
    for answer in (
        "At 15:59 ET on Friday FENN fell 1.50%, yet led BASK because it fell less.",
        "At 15:59 ET on Friday, FENN was up 1.50% from the open and still down from the prior close.",
        "At 15:59 on Friday FENN was up 1.50% in order volume. The prior close was unrelated.",
        "At 15:59 on Friday, FENN was down 1.50%, possibly due to selling pressure.",
        "The 08:00 ET quote for Monday shows FENN at 0%. There is no reading for BASK then.",
        "At 08:00 ET on Monday FENN showed 0%, with BASK absent.",
        "The Monday 08:00 quote cannot prove FENN closed flat at 0%.",
        "At 08:00 on Monday, FENN delivery fees stayed flat the entire day at 0%.",
        "At 08:00 on Monday the report said ‘FENN closed flat at 0%’. That was wrong.",
        "At 15:59 BST on Friday, FENN was up 1.50% against the previous close.",
        "At 15:59 on Friday, FENN was down 1.50%. At 08:00 on Monday FENN showed zero change.",
    ):
        _, events = _split_turn(_split_read(), question, answer)
        assert [e for e in events if e["type"] == "text"] == [{"type": "text", "delta": answer}], answer


def test_a_clock_in_another_statement_cannot_replace_an_earlier_comparison():
    question = "How did FENN and BASK compare?"
    claim = "FENN led BASK by 1.50 percentage points."
    earlier = "Here is the earlier reading just before the close. " + claim
    latest = "The latest reading was at 15:59."
    for answer in (earlier, earlier + " " + latest, latest + " " + earlier,
                   earlier + " " + latest.replace("15:59", "14:37"),
                   earlier + "\n" + latest, earlier[:-1] + "; " + latest,
                   "Here is the earlier reading. " + claim + " " + latest,
                   "Earlier, " + claim + " " + latest):
        _, events = _split_turn(_split_read(), question, answer)
        result, = [e for e in events if e["type"] == "text"]
        wording, _, note = result["delta"].partition(copilot_sources.NOTE_MARKER)
        assert wording == answer and "original_wording" not in result, answer
        assert note.startswith("Separate readings · ") and "0.50 percentage" not in note, answer
        assert "different time" in note and "closing record" not in note
        past = [{"role": "user", "content": question}, {"role": "assistant", "content": result["delta"]}]
        sent, _ = _split_turn(_split_read(), "What was verified?", "Checking.", past)
        assert sent[1] == "Previous unverified observations. " + note
    # A complete comparison of the recorded pair is still checked.
    timed = "At 15:59 ET on Friday, " + claim[:-1] + ", with FENN at -1.50% and BASK at -2.00%."
    _, events = _split_turn(_split_read(), question, timed)
    result, = [e for e in events if e["type"] == "text"]
    assert result.get("original_wording") == timed and "0.50 percentage points ahead" in result["delta"]


def test_extra_session_reading_cannot_be_displaced_by_a_regular_quote_at_the_same_clock():
    plain = "Can you recap the readings?"
    for source, period, label, clock, utc in (("quotes", "premarket", "pre-market", "08:00", "12:00"),
                                             ("regime", "today", "after-hours", "17:00", "21:00")):
        reads = _split_read()
        reported = f"At {clock} ET on Monday, FENN was up 1.50% versus the previous close."
        stamp = f"2026-10-26T{utc}:00Z"
        reads["quotes"]["quotes"]["FENN"]["trade_time"] = stamp
        part = {"change_pct": 1.5, "last": 40.6, "last_at": clock}
        reads[source]["extended"] = {"as_of": stamp, "symbols": {"FENN": {period: part}}}
        phase = "before the open" if period == "premarket" else "after the close"
        for q, body in ((f"Can you recap the {label} readings?", reported), (plain, reported),
                        (plain, reported[:-1] + f" in {label} trading."), (plain, reported[:-1] + f" {phase}.")):
            (prompt,), events = _split_turn(reads, q, body)
            assert f"FENN {label} +1.50%" in prompt and "zero day change" in prompt
            assert "comparison_scope" not in prompt
            assert [e for e in events if e["type"] == "text"] == [{"type": "text", "delta": body}]
            past = [{"role": "user", "content": q}, {"role": "assistant", "content": body}]
            sent, _ = _split_turn(reads, "Please check.", "Checking.", past)
            assert sent[1] == body
        # Off-hours data for a different subject cannot mask a conflict for FENN.
        reads[source]["extended"]["symbols"] = {"OTHER": {period: part}}
        _, events = _split_turn(reads, plain, reported)
        reply, = [e for e in events if e["type"] == "text"]
        assert "Check the timestamp" in reply["delta"]


def test_explicit_alternative_series_in_either_turn_cannot_be_refuted_by_the_ordinary_pair():
    plain = "Can you recap the readings?"
    reported = "At 15:59 ET on Friday, FENN was up 1.50% versus the previous close."
    for scope in ("premarket", "post–market", "after hours", "overnight", "dividend-adjusted", "total return"):
        for question, answer in ((f"Can you recap the {scope} series?", reported),
                                 (plain, f"These are the {scope} figures. " + reported),
                                 (plain, reported[:-1] + f" on a {scope} basis.")):
            _, events = _split_turn(_split_read(), question, answer)
            assert [e for e in events if e["type"] == "text"] == [{"type": "text", "delta": answer}], scope
    for answer in (reported, "Just before the close. " + reported):
        _, events = _split_turn(_split_read(), plain, answer)
        reply, = [e for e in events if e["type"] == "text"]
        assert "Check the sign" in reply["delta"]
    _, events = _split_turn(_split_read(), plain, "Just before the close. " + reported + " It closed up too.")
    reply, = [e for e in events if e["type"] == "text"]
    assert "no closing record" in reply["delta"]
    _, events = _split_turn(_split_read(), plain, reported.replace("15:59", "14:49") + " Just before the close.")
    reply, = [e for e in events if e["type"] == "text"]
    assert "Check the sign" not in reply["delta"] and "original_wording" not in reply


def test_the_same_time_gap_must_agree_with_both_signed_legs_before_replacing_prose():
    question = "How big was FENN's lead over BASK that Friday afternoon?"
    wrong = ("At 15:59 ET on Friday, FENN was ahead of BASK by 1.50 percentage points, "
             "with FENN at -1.50% and BASK at -2.00%.")
    _, events = _split_turn(_split_read(), question, wrong)
    result, = [e for e in events if e["type"] == "text"]
    assert result["original_wording"] == wrong and "0.50 percentage points ahead" in result["delta"]
    assert "1.50 percentage points" not in result["delta"]
    for body in (wrong.replace("1.50 percentage", "0.50 percentage"),
                 "At 15:59 ET on Friday, FENN led BASK by 1 percentage point.",
                 "Here is a mistaken claim. FENN led BASK by 1.50 percentage points at 15:59 ET.",
                 "At 14:119 ET on Friday, FENN led BASK by 1.50 percentage points.",
                 "If confirmed, FENN led BASK by 1.50 percentage points at 15:59 ET."):
        _, events = _split_turn(_split_read(), question, body)
        assert [e for e in events if e["type"] == "text"] == [{"type": "text", "delta": body}], body
    for scope in ("on reinvested returns", "since the last report", "on a 20-day basis", "at the close", "in the premarket"):
        _, events = _split_turn(_split_read(), f"How did FENN and BASK compare {scope}?", wrong)
        reply, = [e for e in events if e["type"] == "text"]
        assert "original_wording" not in reply and "Check the gap" not in reply["delta"]
        assert reply["delta"].partition(copilot_sources.NOTE_MARKER)[0] == wrong
    for ask, body in (
        (question, wrong.replace("-2.00%", "-1.90%")),
        (question, wrong.split(", with")[0] + "."),
        (question, "At 8:00 AM Monday, FENN led BASK by 2.00 percentage points."),
    ):
        _, events = _split_turn(_split_read(), ask, body)
        reply, = [e for e in events if e["type"] == "text"]
        assert reply["delta"].startswith(body + copilot_sources.NOTE_MARKER)
        assert "original_wording" not in reply


def test_gap_check_does_not_swallow_a_new_denominator_or_a_second_conclusion():
    question = "How big was FENN's lead over BASK that Friday afternoon?"
    wrong = ("At 15:59 ET on Friday, FENN was ahead of BASK by 1.50 percentage points, "
             "with FENN at -1.50% and BASK at -2.00%")
    for suffix in (" from their last quote.", " since their last reading.",
                   ", and both were up in the session.", " while BASK was flat."):
        body = wrong + suffix
        _, events = _split_turn(_split_read(), question, body)
        assert [e for e in events if e["type"] == "text"] == [{"type": "text", "delta": body}], suffix
    body = wrong + " from their last quote."
    _, events = _split_turn(_split_read(), "Compare FENN vs BASK.", body)
    reply, = [e for e in events if e["type"] == "text"]
    assert "original_wording" not in reply and reply["delta"].split(copilot_sources.NOTE_MARKER)[0] == body


def test_rounding_at_the_stated_precision_is_not_a_conflict_on_an_ordinary_question():
    reads = _split_read()
    reads["regime"]["radar"]["sector"].update(symbol_day_pct=-1.44, symbol_vs_sector_pct=0.56)
    for magnitude, replace in (("0.6", False), ("0.56", False), ("0.60", True), ("0.5", True)):
        body = f"FENN led BASK by {magnitude} percentage points."
        _, events = _split_turn(reads, "How much did FENN lead BASK by?", body)
        result, = [e for e in events if e["type"] == "text"]
        assert (result.get("original_wording") == body) is replace, (body, result)
        if not replace:
            assert result["delta"].startswith(body)


def test_a_peer_with_its_own_time_does_not_inherit_the_zero_quotes_time():
    for join in ("while BASK was -2.00% on Fri Oct 23 15:59", "alongside BASK at -2.00% from Friday",
                 "and BASK was -2.00% at 15:59 ET Friday"):
        body = "FENN was at 0% on Mon Oct 26 08:00, " + join + "."
        _, events = _split_turn(_split_read(), "Can you recap the readings?", body)
        result, = [e for e in events if e["type"] == "text"]
        assert result["delta"] == body + copilot_sources.NOTE_MARKER + "Separate readings · " + (
            copilot_context.market_section("FENN", _split_read())["comparison_note"].replace("\n\n", " "))
        assert "original_wording" not in result


def test_separate_clock_reference_never_declares_a_path_or_an_unobserved_gap():
    reads = _split_read()
    reads["quotes"]["quotes"]["FENN"]["trade_time"] = "2026-10-23T19:32:00Z"
    q = "How did FENN move during the Friday afternoon?"
    body = "At 3:32 p.m. ET FENN was at 0% and by 15:59 ET it was at -1.50%."
    for conclusion in (" It must have fallen steadily.", " The path in between is unknown."):
        _, events = _split_turn(reads, q, body + conclusion)
        result, = [e for e in events if e["type"] == "text"]
        prose, _, note = result["delta"].partition(copilot_sources.NOTE_MARKER)
        assert prose == body + conclusion and "original_wording" not in result
        assert note.startswith("Separate readings · Pair at 2026-10-23T19:59:00Z")
        assert "FENN led BASK by 0.50 percentage points." in note
        assert "Quote at 2026-10-23T15:32:00-04:00 — FENN 0%, no paired BASK reading" in note
        history = [{"role": "user", "content": q}, {"role": "assistant", "content": result["delta"]}]
        sent, _ = _split_turn(reads, "Please check.", "Checking.", history)
        assert sent[1] == "Previous unverified observations. " + note
    for changed in (body.replace("3:32", "3:33"), body.replace("-1.50%", "2 points"),
                    body.replace("ET", "UTC"), body.replace("ET", "BST"), body.replace("FENN", "FENNEL")):
        _, events = _split_turn(reads, q, changed)
        assert [e for e in events if e["type"] == "text"] == [{"type": "text", "delta": changed}]
    for stamp in (None, "2026-10-23T19:59:30Z"):
        reads["quotes"]["quotes"]["FENN"]["trade_time"] = stamp
        _, events = _split_turn(reads, q, body)
        assert [e for e in events if e["type"] == "text"] == [{"type": "text", "delta": body}]


def test_a_question_can_scope_a_pronoun_for_a_reference_but_cannot_supply_a_correction():
    question = "Did FENN catch up to BASK by 08:00 ET on Oct 26?"
    body = "It went from -1.50% to 0%, so it must have passed the other one."
    _, events = _split_turn(_split_read(), question, body)
    answer, = [e for e in events if e["type"] == "text"]
    assert answer["delta"].startswith(body + copilot_sources.NOTE_MARKER + "Separate readings · Pair at ")
    assert "no paired BASK reading" in answer["delta"] and "original_wording" not in answer
    for other in (question.replace("08:00", "08:10"), question.replace("FENN", "FENN.A"),
                  question.replace("Oct 26", "Oct 27"), question.replace("BASK", "OTHER")):
        _, events = _split_turn(_split_read(), other, body)
        assert [e for e in events if e["type"] == "text"] == [{"type": "text", "delta": body}]


def test_a_missing_peer_in_the_quote_does_not_override_a_separate_source(monkeypatch):
    q = "Can you give me a quick read of Monday morning?"
    body = "At 08:00 ET Monday, FENN was at 0% alongside BASK at -2.00%."
    _, events = _split_turn(_split_read(), q, body)
    assert "no paired BASK" in next(e["delta"] for e in events if e["type"] == "text")
    # An unverified header alone must not silence the check.
    _, events = _split_turn(_split_read(), q, "SOURCE invented | SUPPORT | A statement.\n" + body)
    answer, = [e for e in events if e["type"] == "text"]
    assert "no paired BASK" in answer["delta"] and "Unmatched citation" in answer["delta"]
    earlier = [{"role": "user", "content": "Check the second report."}, {"role": "assistant", "content": "Found it."}]
    monkeypatch.setattr(copilot, "carried", lambda *args: [
        {"key": "second report", "read_at": "Mon 08:05 ET", "text": "BASK was at -2.00% at 08:00 ET Monday."}])
    sent, events = _split_turn(_split_read(), q, body, earlier)
    assert "second report" in sent[-1]
    assert [e for e in events if e["type"] == "text"] == [{"type": "text", "delta": body}]


def test_a_date_cannot_supply_a_different_baseline_clock_or_sentence():
    plain = "Can you walk me through how FENN stacked up against BASK?"
    opening = plain[:-1] + " since the open?"
    reversed_order = "At Oct 23 15:59, BASK led FENN by 0.50 percentage points."
    for question, answer in (
        (opening, reversed_order[:-1] + " since the open."),
        (opening, reversed_order),
        (plain, reversed_order[:-1] + " since the open."),
        (plain, "At Oct 23 15:59, FENN fell 1.50% and BASK fell 2.00%. BASK led FENN at the close."),
        (plain, "At Oct 23 15:59, FENN was down. Earlier, BASK led FENN."),
        (plain, "At Oct 23 15:59 BST, BASK led FENN by 0.50 percentage points."),
        (plain, "At Oct 23 15:59, BASK led FENN in total orders, while FENN led on day change."),
        (plain, "At Oct 23 15:59, BASK led FENN since yesterday's low, according to the morning report."),
        (plain, "At Oct 23 15:59, FENN was 1.50% since the open and ahead of BASK (1.00%)."),
        (plain, "At Oct 26 08:00 the quote changed. FENN closed flat in March with BASK lower."),
        (plain, "At Oct 23 15:59, the claim ‘BASK led FENN’ is false."),
    ):
        _, events = _split_turn(_split_read(), question, answer)
        reply, = [e for e in events if e["type"] == "text"]
        assert reply == {"type": "text", "delta": answer}, (question, answer)
        prior = [{"role": "user", "content": question}, {"role": "assistant", "content": reply["delta"]}]
        sent, _ = _split_turn(_split_read(), "Repeat.", "Repeating.", prior)
        assert sent[1] == answer


def test_explicitly_timed_conflicts_still_warn_when_the_question_is_conversational():
    scoped = "At Oct 23 15:59 BASK led FENN by 0.50 percentage points."
    for question in ("Compare volume changes for FENN and BASK.", "Compare FENN vs BASK over the last 15 minutes.",
                     "Compare FENN vs BASK last week.", "What about FENN vs BASK at 15:59 UTC?"):
        _, events = _split_turn(_split_read(), question, scoped)
        assert [e for e in events if e["type"] == "text"] == [{"type": "text", "delta": scoped}], question

    q = "Can you walk me through how FENN stacked up against BASK?"
    for body, reason in [
        ("At Friday Oct 23 15:59, FENN was -1.50% and BASK was -2.00%, putting BASK ahead of FENN.", "FENN -1.50%"),
        ("At Oct 23 15:59 ET, FENN was 1.50% versus the previous close and ahead of BASK (-2%).", "Check the sign"),
        ("At Oct 23 15:59 ET, BASK led FENN by 0.50 percentage points.", "Check the direction"),
        ("The Oct 23 15:59 reading shows FENN stood at 1.50% versus BASK at -2.00%.", "FENN -1.50%"),
        ("FENN was at 0% on Mon Oct 26 08:00 alongside BASK at -2.00%.", "no paired BASK"),
        ("At Oct 26 08:00, FENN closed flat at 0% with no BASK quote.", "closing record"),
    ]:
        (sent,), events = _split_turn(_split_read(), q, body)
        assert "comparison_note" not in sent and "fact" not in events[0]
        result, = [e for e in events if e["type"] == "text"]
        assert result["delta"].startswith(body + copilot_sources.NOTE_MARKER + "Separate readings · "), body
        assert reason in result["delta"] and "original_wording" not in result and "Sample at " not in result["delta"]
    for body in (
        "At Friday Oct 23 15:59, FENN was -1.50% and BASK was -2.00%, putting FENN ahead of BASK.",
        "At Oct 23 15:59 ET, FENN was -1.50% versus the previous close and ahead of BASK (-2%).",
        "At Oct 23 15:59 FENN was down 1.50% versus BASK at -2.00%.",
        "At Oct 23 15:59 it's not true that BASK led FENN by 0.50 percentage points.",
        "At Oct 23 15:59 the report's claim that BASK led FENN by 0.50 percentage points was wrong.",
        "At Oct 23 15:59 BASK led FENN by 0.50 percentage points over the last 15 minutes.",
        "At Oct 20 15:59 BASK led FENN by 0.50 percentage points.",
        "At Oct 23 15:59 UTC BASK led FENN by 0.50 percentage points.",
        "At Oct 26 08:00, the FENN quote did not establish a flat close or BASK's move.",
        "On Mon Oct 26 08:00 FENN had a 0% quote and no BASK comparison.",
    ):
        _, events = _split_turn(_split_read(), q, body)
        assert [e for e in events if e["type"] == "text"] == [{"type": "text", "delta": body}], body


def test_a_sample_cannot_displace_a_closing_return_or_a_different_session():
    for question, body, limitation in [
        ("Compare FENN vs BASK at the close.", "At the close FENN lagged BASK by two points.", "closing record"),
        ("Compare FENN vs BASK on closing returns and cite the closing record.",
         "At the close FENN trailed BASK by two points.", "closing record"),
        ("Did FENN lag BASK at the closing bell?", "Yes, it did.", "closing record"),
        ("BASK was flat at the close. Was FENN behind BASK?", "Yes, it was behind by two points.", "closing record"),
        ("What was the gap at the close?", "FENN trailed BASK by two points.", "closing record"),
        ("Compare FENN vs BASK in the current session.", "FENN trails BASK by two points.", "requested session"),
        ("Compare FENN vs BASK this session.", "FENN trails BASK by two points this session.", "requested session"),
    ]:
        (prompt,), events = _split_turn(_split_read(), question, body)
        assert "fact" not in events[0] and "comparison_note" not in prompt, question
        result, = [e for e in events if e["type"] == "text"]
        assert result["delta"].startswith(body + copilot_sources.NOTE_MARKER) and "original_wording" not in result
        assert limitation in result["delta"] and "0.50 percentage points" not in result["delta"]
        history = [{"role": "user", "content": question}, {"role": "assistant", "content": result["delta"]}]
        _, follow = _split_turn(_split_read(), "Did it trail by two points?", "Yes.", history)
        answer, = [e for e in follow if e["type"] == "text"]
        assert "fact" not in follow[0] and answer["delta"].startswith("Yes.") and "original_wording" not in answer
    for body in ("At the close FENN trailed BASK by two points.", "FENN finished Friday two points behind BASK.",
                 "BASK was flat at the close. FENN trailed BASK by two points.",
                 "At the close FENN trailed BASK by two points while BASK was flat.",
                 "This session FENN trails BASK by two points.", "FENN was behind BASK by two points at the bell."):
        _, events = _split_turn(_split_read(), "Compare FENN vs BASK.", body)
        result, = [e for e in events if e["type"] == "text"]
        assert result["delta"].startswith(body) and "original_wording" not in result, body
    _, events = _split_turn(_split_read(), "Did FENN close flat?", "FENN trailed BASK by two points.")
    assert "original_wording" not in events[-2] and "closing record" in events[-2]["delta"]


def test_a_current_session_needs_a_matching_clock_and_the_previous_close_can_be_a_baseline():
    question = "Compare FENN vs BASK this session."
    body = "FENN trailed BASK by two points."
    reads = _split_read()
    reads["regime"].pop("prior_session")
    for at in (None, "2026-10-26T12:00:00Z", "2026-10-23T19:50:00Z"):
        reads["regime"]["as_of"] = at
        _, events = _split_turn(reads, question, body)
        assert "fact" not in events[0] and "original_wording" not in events[-2]
    reads["regime"]["as_of"] = "2026-10-23T19:59:05Z"
    reads["quotes"]["quotes"]["FENN"]["trade_time"] = "2026-10-23T19:58:00Z"
    for q in (question, "Compare FENN vs BASK versus the previous close.", "Compare FENN vs BASK at 15:59."):
        _, events = _split_turn(reads, q, body)
        assert events[-2]["original_wording"] == body and "0.50 percentage points" in events[-2]["delta"]
    reads["regime"]["prior_session"] = True
    _, events = _split_turn(reads, question, body)
    assert "fact" not in events[0] and "original_wording" not in events[-2]


def test_followup_cannot_silently_switch_the_date_of_a_comparison():
    earlier = [{"role": "user", "content": "Compare FENN vs BASK for October 21."},
               {"role": "assistant", "content": "On October 21, FENN lagged BASK by 2 percentage points."}]
    question = "Did it finish flat?"
    body = "FENN was flat."
    sent, events = _split_turn(_split_read(), question, body, earlier)
    result, = [e for e in events if e["type"] == "text"]
    assert "fact" not in events[0] and "comparison_note" not in sent[-1]
    assert "0.50 percentage points" not in result["delta"] and "earlier question" in result["delta"]
    assert result["delta"].startswith(body) and "original_wording" not in result
    earlier += [{"role": "user", "content": question}, {"role": "assistant", "content": result["delta"]}]
    sent, events = _split_turn(_split_read(), "Are you sure it closed flat?", "Yes.", earlier)
    assert "fact" not in events[0] and body not in sent[-2]
    for new_question in ("Did it finish flat on Friday?", "Compare FENN vs BASK on the latest pass."):
        _, events = _split_turn(_split_read(), new_question, body, earlier)
        result, = [e for e in events if e["type"] == "text"]
        assert result["original_wording"] == body and result["delta"] == events[0]["fact"]
    unrelated = [{"role": "user", "content": "Who signed the October 21 budget?"},
                 {"role": "assistant", "content": "The September team."}]
    _, events = _split_turn(_split_read(), "Did FENN close flat?", body, unrelated)
    assert "fact" in events[0] and any(e.get("original_wording") == body for e in events)
    window = [{"role": "user", "content": "How did FENN compare with BASK since the open?"},
              {"role": "assistant", "content": "FENN lagged."}]
    _, events = _split_turn(_split_read(), "Did it trail by two points?", "Yes.", window)
    result, = [e for e in events if e["type"] == "text"]
    assert "fact" not in events[0] and "original_wording" not in result
    assert "measure in your earlier question" in result["delta"]


def test_unspecified_measure_keeps_the_reply_but_warns_on_an_apparent_join():
    claim = "FENN was 0% while BASK was -2.00%, putting FENN two percentage points in front."
    _, events = _split_turn(_split_read(), "What was the spread between FENN and BASK in the adjusted readings?", claim)
    result, = [e for e in events if e["type"] == "text"]
    assert result["delta"].startswith(claim) and "original_wording" not in result
    assert "cannot verify that these values cover the same time and measure" in result["delta"]
    assert "0.50 percentage points" not in result["delta"] and "fact" not in events[0]


def test_a_real_conflict_is_required_to_fold_a_scoped_answer():
    for question, reply, fold in [
        ("Compare FENN vs BASK.", "FENN 0%, BASK -2%.", True),
        ("Compare FENN vs BASK.", "FENN trailed BASK by two points.", True),
        ("Compare FENN vs BASK.", "FENN leads by 1.25 percentage points.", True),
        ("Which is ahead, FENN or BASK?", "BASK is out in front.", True),
        ("What is the gap between BASK and FENN?", "Tied — zero gap between them.", True),
        ("Did FENN trail BASK?", "Yes, but only on revenue.", False),
        ("Compare FENN vs BASK.", "BASK was outperformed by FENN.", False),
        ("Compare FENN vs BASK.", "FENN was outperformed by BASK.", True),
        ("Compare FENN vs BASK.", "With FENN at 0% Monday morning and BASK at -2.00% Friday, FENN leads by two percentage points.", True),
        ("What stands out?", "It held its ground as BASK fell.", True),
        ("What did the pass show?", "BASK beat FENN by half a point.", True),
        ("How did FENN compare?", "FENN at -1.50% lagged behind BASK at -2.00%.", True),
        ("Check the day.", "FENN finished Friday flat at zero percent.", True),
        ("What about the margin?", "FENN topped BASK by 3.50 percentage points.", True),
        ("Compare them.", "FENN -0.50 pts vs BASK.", True),
        ("Did FENN close flat?", "Yes, it did.", True),
        ("Did FENN close flat?", "FENN was flat.", True),
        ("Compare FENN vs BASK.", "FENN was 0%. BASK was -2%.", True),
        ("Compare FENN vs BASK.", "FENN was 0%. BASK was -2%. Those numbers come from different sessions.", False),
        ("Compare FENN vs BASK.", "FENN was 0%. BASK was -2%. Different sessions, but FENN led BASK by two points.", True),
        ("Check the earlier record.", "FENN was 0%. BASK was -2%.", True),
        ("Compare FENN vs BASK.", "The separate FENN 0% quote and BASK -2% Radar reading are from different sessions.", False),
        ("Compare FENN vs BASK.", "Monday FENN 0%, Friday BASK -2.00%. These are separate observations.", False),
        ("Did FENN close flat?", "The quote for Monday was flat. No close available.", False),
        ("Compare FENN vs BASK.", "FENN was 0% on Monday. But it led BASK by two points on Friday.", True),
        ("Compare FENN vs BASK.", "FENN kept its budget unchanged. BASK did too.", False),
        ("Was it flat?", "It wasn't down; it held flat at the close.", True),
        ("How did it compare?", "FENN led BASK by 2 points.", True),
        ("Did FENN close flat?", "No. It fell 1.50% on the pass.", False),
        ("What about the paired gap and budget?", "FENN led BASK by 0.50 points, and the budget was $8M.", False),
        ("Why did it beat its peers?", "These readings do not explain the cause.", False),
        ("What was BASK's move?", "BASK had no observation in the Monday quote.", False),
        ("So FENN held flat?", "FENN did not hold flat; it led by 0.50.", False),
        ("How did it compare?", "BASK was half a point behind FENN. OTHER closed flat.", False),
        ("How did it compare?", "BASK -0.50 pts vs FENN.", False),
    ]:
        _, events = _split_turn(_split_read(), question, reply)
        result, = [e for e in events if e["type"] == "text"]
        if fold:
            assert result.get("original_wording") == reply and reply not in result["delta"]
        else:
            assert "original_wording" not in result and result["delta"].startswith(reply)


def test_the_checked_pair_requires_one_dated_session_and_tracks_direction():
    reads = _split_read()
    radar = reads["regime"]["radar"]
    for bad in ("not a time", "2026-10-23T15:59:00", "2026-10-24T12:00:00Z"):
        radar["pass_at"] = bad
        assert "comparison_note" not in copilot_context.market_section("FENN", reads)
    radar["pass_at"] = "2026-10-23T19:59:00Z"
    assert "comparison_note" not in copilot_context.market_section("FENN", reads, cutoff=datetime(2026, 10, 23, 15, 58, tzinfo=ET))
    earlier = copilot_context.market_section("FENN", reads, cutoff=datetime(2026, 10, 23, 16, tzinfo=ET))
    assert "comparison_note" not in earlier and "2026-10-26" not in json.dumps(earlier) and "quote" in earlier["unavailable"]
    radar["sector"].update(symbol_day_pct=1.25, day_pct=2.5, symbol_vs_sector_pct=-1.25)
    assert "up and 1.25 percentage points behind BASK" in copilot_context.market_section("FENN", reads)["comparison_note"]
    radar["sector"].update(symbol_day_pct=2.5, symbol_vs_sector_pct=0)
    assert "even with BASK" in copilot_context.market_section("FENN", reads)["comparison_note"]


def test_a_checked_comparison_keeps_other_passages_pinned_and_the_original_bounded():
    draft = copilot_sources.Answer()
    excerpt = "The original budget was $8 million."
    draft.feed(f"SOURCE ref | SUPPORT | {excerpt}\nFENN closed flat.\n\nThe report gave $8 billion.", end=True)
    pins = []
    saved = {"id": "ref", "revision": 1, "findings": {"summary": excerpt}, "source": "research_job"}
    reading = copilot_context.market_section("FENN", _split_read())["comparison_note"]
    result = copilot_sources.finish(draft, [{"state": "ok", "symbol": "FENN", "items": [saved]}], "FENN", pins, checked=reading)
    assert "FENN closed flat" not in result and draft.original_wording().startswith("FENN closed flat.")
    assert "No exact match in excerpts for $8 billion" in result
    assert len(pins) == 1 and excerpt in result.splitlines()[pins[0]["line"]]
    draft.text = "x" * (copilot_sources.MAX_MESSAGE_CHARS + 1)
    assert len(draft.original_wording()) <= copilot_sources.MAX_MESSAGE_CHARS and "shortened" in draft.original_wording()


def test_a_symbol_question_carries_the_quote_regime_and_group_line():
    section = _market(FixtureEvidence(), "nbis")
    lines = _lines(section)
    assert section["state"] == "ok" and section["simulated"] is True
    assert lines[0] == "day change SPY -0.20% · QQQ -0.35% · VIX 18.4 (+4.20%)"
    assert "NBIS last 94.35, -2.95% on the day" in lines
    assert any(line.startswith("sector XLK -0.48%; NBIS -2.47 pts vs XLK") for line in lines)
    assert any(line.startswith("Neoclouds and AI hosting: NBIS -2.95% since the open") and "SPY -0.20%" in line for line in lines)
    assert all(line.get("as_of") and line.get("from") for line in section["lines"])
    # Only the events that name the symbol, with their first-seen time.
    assert [e["first_seen"] for e in section["radar_events"]] == ["2026-10-23T14:58:00Z", "2026-10-23T14:30:00Z"]
    assert "leaders_vs_spy" not in section


def test_no_symbol_gives_the_index_line_and_the_days_leaders_and_laggards():
    section = _market(FixtureEvidence(), None)
    assert _lines(section) == ["day change SPY -0.20% · QQQ -0.35% · VIX 18.4 (+4.20%)"]
    assert section["leaders_vs_spy"].startswith("APLD +1.05") and section["laggards_vs_spy"].startswith("NBIS -2.75")
    assert section["radar_events_total"] == 3 and section["movers_as_of"] == "2026-10-23T15:12:00Z"


def test_the_turn_hands_the_model_the_market_lines_and_the_practice_goal_in_the_pack():
    adapter = Capture()
    events = _turn([{"role": "user", "content": "Why is NBIS moving?"}], adapter, FixtureEvidence())
    content = adapter.seen[0][-1]["content"]
    assert "fresh enough to answer from" in content
    pack = json.loads(content.split("\n\n", 1)[1].split("\n")[1])
    keys = list(pack)
    assert keys.index("symbol") < keys.index("market") < keys.index("positions")  # read first, after the header
    assert "NBIS last 94.35, -2.95% on the day" in _lines(pack["market"])
    assert pack["practice"]["goal"].startswith("Simulated:") and pack["practice"]["this_week"].startswith("2 of 3")
    assert "market" in pack["provenance"] and "practice" in pack["provenance"]
    assert len(json.dumps(pack, separators=(",", ":"))) <= copilot_context.MAX_PACK_CHARS + copilot_context.MAX_MARKET_CHARS
    assert "4 market lines" in events[0]["summary"] and "practice goal" in events[0]["summary"]


# --------------------------------------------------------------------------- live

def _live(tmp_path, monkeypatch, quote_rows):
    from app.ai import copilot_extended
    from app.engine import chart_feed as feed_module, symbol_info_tradier
    from app.routers import radar
    store = _store(tmp_path / "radar.sqlite", with_future=False)
    monkeypatch.setattr(radar, "_store", lambda read_only=False: (RadarStore(store.path, read_only=True), None))
    monkeypatch.setattr(feed_module.chart_feed, "quote_rows", quote_rows)
    monkeypatch.setattr(copilot_extended, "extended", lambda symbols, now: None)  # the regular session
    monkeypatch.setattr(copilot_extended, "phase", lambda now: "regular")
    monkeypatch.setattr(symbol_info_tradier.symbol_events, "chart_earnings", lambda wanted, watchlist, today: {})
    return copilot_tools.LiveEvidence()


def _rows(symbols):
    table = {"SPY": (671.10, -0.2), "QQQ": (598.40, -0.35), "NBIS": (94.35, -2.95), "VIX": (18.4, 4.2), "US10Y": (4.12, None)}
    return ([{"symbol": s, "last": table[s][0], "change_percentage": table[s][1], "trade_time": BASE} for s in symbols if s in table],
            BASE, None)


def test_live_reads_the_same_cached_readers_the_tools_use(tmp_path, monkeypatch):
    evidence = _live(tmp_path, monkeypatch, _rows)
    section = _market(evidence, "NBIS")
    lines = _lines(section)
    assert section["state"] == "ok" and "simulated" not in section
    assert lines[0] == "day change SPY -0.20% · QQQ -0.35% · VIX 18.4 (+4.20%)"
    assert section["lines"][0]["as_of"].startswith(iso(BASE)[:19])
    assert "NBIS last 94.35, -2.95% on the day" in lines
    assert any(line.startswith("sector XLK ") for line in lines)  # the latest recorded Radar pass
    assert [e["line"] for e in section["radar_events"]] == ["NBIS turned up from its session low"]


def test_a_failed_or_slow_read_reads_as_unavailable_and_never_holds_the_turn(tmp_path, monkeypatch):
    def broken(symbols):
        from app.engine.chart_feed import ChartFeedError
        raise ChartFeedError("Tradier cooling down")

    evidence = _live(tmp_path, monkeypatch, broken)
    monkeypatch.setattr(type(evidence), "get_group_comparison", lambda self, symbol, group=None: time.sleep(2) or {})
    monkeypatch.setattr(type(evidence), "get_quotes", lambda self, symbols: 1 / 0)
    monkeypatch.setattr(type(evidence), "get_market_regime", lambda self, symbol=None: 1 / 0)
    async def timed():
        started = time.monotonic()
        out = await copilot_context.market(evidence, "NBIS", 0.5)
        return out, time.monotonic() - started

    section, took = asyncio.run(timed())  # (asyncio.run itself then waits for the slow thread; the turn's loop does not)
    assert took < 1.5
    assert section["unavailable"]["quotes"] == "the read failed" and section["unavailable"]["group"].startswith("slower than 0.5")
    assert section["unavailable"]["regime"] == "the read failed" and "lines" not in section
    assert section["radar_events"] and section["state"] == "ok"  # Radar's own read still stands

    class Bare:  # evidence without market reads gets no section, and a pack without one is untouched
        label = "live"
    assert _market(Bare(), "NBIS") is None and copilot_context.with_market({"state": "ok"}, None) == {"state": "ok"}


# --------------------------------------------------------------------------- replay

def test_replay_reads_the_frozen_moment_and_never_later(tmp_path, monkeypatch):
    from app.ai.copilot_replay import ReplayEvidence, parse_at
    from app.engine import symbol_info_tradier
    monkeypatch.setattr(symbol_info_tradier.symbol_events, "events", lambda symbol, today: {"symbol": symbol, "today": today.isoformat()})
    at = parse_at("2026-10-23T11:12")
    full = ReplayEvidence(str(_store(tmp_path / "full.sqlite", with_future=True).path), at)
    cut = ReplayEvidence(str(_store(tmp_path / "cut.sqlite", with_future=False).path), at)
    for symbol in ("NBIS", None):
        seen = _market(full, symbol)
        assert json.dumps(seen, sort_keys=True) == json.dumps(_market(cut, symbol), sort_keys=True)
        assert "later" not in json.dumps(seen) and "721" not in json.dumps(seen)
    section = _market(full, "NBIS")
    assert section["lines"][0]["as_of"] == iso(BASE) and "VIX" not in section["lines"][0]["line"]
    assert any(line.startswith("NBIS last 94.35") for line in _lines(section))
    # Replay's pack is unavailable (it would show today's book), but the market lines still reach the model.
    pack = copilot_context.with_market(full.owner_context("NBIS"), section)
    assert pack["state"] == "unavailable" and pack["market"] is section
    assert copilot_context.summary(pack).endswith("market lines")


# --------------------------------------------------------------------------- the cap

def test_an_oversized_pack_slims_the_market_late_and_keeps_its_lines():
    section = _market(FixtureEvidence(), "NBIS")
    pack = {"state": "ok", "as_of": "x", "symbol": "NBIS", "provenance": copilot_context.PROVENANCE,
            "positions": {"state": "ok", "positions": [{"symbol": "NBIS", "note": "x" * 900}] * 6},
            "memories": {"state": "ok", "memories": [{"text": "m" * 230}] * 8},
            "today": {"state": "ok", "entries": [{"text": "t" * 230}] * 6}}
    assert len(json.dumps(section, separators=(",", ":"))) <= copilot_context.MAX_MARKET_CHARS
    out = copilot_context.with_market(pack, section)
    most = copilot_context.MAX_PACK_CHARS + copilot_context.MAX_MARKET_CHARS
    assert out["trimmed"] is True and len(json.dumps(out, separators=(",", ":"))) <= most
    assert "entries" not in out["today"] and "memories" not in out["memories"]
    assert len(out["market"]["lines"]) == 4 and "radar_events" not in out["market"]
    assert all("from" not in line and line["as_of"] for line in out["market"]["lines"])


# --------------------------------------------------------------------------- practice

def test_the_practice_goal_is_the_owners_words_its_measure_and_this_weeks_count():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    copilot_context.clear_habits_cache()
    now = datetime(2026, 11, 10, 10, 30, tzinfo=ET)
    with Session(engine) as db:
        assert copilot_context._practice(db, now) == {"state": "ok", "goal": None}
        copilot_context.clear_habits_cache()
        practice_goal.save(db, text="Plan before I enter.", measure="plan_before_entry", target=None, investigation_id=None,
                           today=date(2026, 11, 3))
        out = copilot_context._practice(db, now)
    assert out["goal"] == "Plan before I enter." and out["measure"] == practice_goal.label("plan_before_entry", None)
    assert out["this_week"].startswith("0 of 0") and "target" not in out and out["as_of"].startswith("2026-11-10")


def test_a_busy_session_never_pushes_the_symbols_own_events_out(tmp_path):
    from app.ai.copilot_replay import ReplayEvidence, parse_at
    from app.engine.radar_store import load_universe
    store = _store(tmp_path / "busy.sqlite", with_future=False)
    for n in range(15):  # newer events on another symbol, more than the read's limit of 12
        at = BASE - 300 + n
        store.append_event({"event_id": f"rad_busy_{n}", "session_date": "2026-10-23", "rule_version": "t",
                            "universe_version": load_universe()["version"], "kind": "dip_turn", "direction": "up",
                            "symbols": ["CRWV"], "benchmark": "SPY", "group": "Other", "first_seen_at": iso(at),
                            "summary": f"CRWV event {n}", "measures": {}, "evidence": [],
                            "coverage": {"passes_expected": 1, "passes_recorded": 1, "symbols_missing": []},
                            "chart": {"symbol": "CRWV", "from": iso(at - 3600), "to": iso(at)}})
    section = _market(ReplayEvidence(str(store.path), parse_at("2026-10-23T11:12")), "NBIS")
    assert [e["line"] for e in section["radar_events"]] == ["NBIS turned up from its session low"]
