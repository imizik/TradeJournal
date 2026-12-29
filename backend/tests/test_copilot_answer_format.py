"""Desk and phone chat use prose. Saved and scripted answers still support the structured Verdict format."""
import asyncio
from datetime import date
import re

from app.ai import copilot, copilot_answer, copilot_prompt
from app.engine import premarket_prep, week_review_auto
from app.models import PremarketPrep
from tests.test_copilot import _text, _turn

# The fixed set, kept in step with VERDICTS in frontend/lib/copilot.ts.
VERDICTS = ("Hold", "Wait", "Pass", "Focus", "Draft", "Pattern", "Broken", "Unclear")
VERDICT_LINE = re.compile(rf"^Verdict: ({'|'.join(VERDICTS)}) — [^\n*]+$")


def _lines(text: str) -> list[str]:
    return text.split("\n")


def test_chat_leads_with_the_take_without_turning_the_evidence_into_a_report():
    for job in ("desk", "telegram"):
        fmt, shape = copilot_prompt.FORMAT[job], copilot_prompt.SHAPE[job]
        for instruction in (fmt, shape):
            assert "Lead with the take" in instruction and "two to five plain sentences" in instruction
            assert "no report labels" in instruction and "one or two numbers" in instruction
            assert "Never invent a number" in instruction and "claim an order was placed" in instruction
            assert "Verdict:" not in instruction and "Read:" not in instruction and "Compare:" not in instruction
        assert "Push back" in fmt and "say when they're right" in fmt
        assert "strongest counterargument" in fmt and "what would change your mind" in fmt
        assert "unsupported" in fmt and "what evidence is missing" in fmt
        assert "as-of" in fmt and "simulated" in fmt and "that quote is old" in fmt
        assert "cut price" in fmt and "opening sentence" in fmt
        assert "Never give an order" in fmt and "their rule" in fmt
        assert "Never tell them to sell or hold as an order" in copilot_prompt.PROMPTS[job]
        assert "even for a joke" in fmt and "as a hypothetical" in fmt
        assert "one short sentence" in fmt and "card fields" in fmt
        assert "never recommend a specific contract as advice" in copilot_prompt.PROMPTS[job].lower()


def test_saved_verdict_answers_still_parse_alongside_plain_chat():
    legacy = ("Verdict: Wait — No confirmation.\nRead: Thesis intact · Timing early · Contract n/a\n"
              "Peers are flat.\nAgainst: The group is improving.\nChanges if: Volume picks up.")
    parts = copilot_answer.answer_parts(legacy)
    assert parts and (parts.verdict, parts.headline, parts.body) == ("Wait", "No confirmation.", "Peers are flat.")
    assert parts.read == (("Thesis", "intact"), ("Timing", "early"), ("Contract", "n/a"))
    assert (parts.against, parts.changes_if) == ("The group is improving.", "Volume picks up.")
    assert copilot_answer.answer_parts("No confirmation. Peers are flat.") is None


def test_a_scripted_group_read_carries_the_read_line_and_the_case_against_before_changes_if():
    answer = copilot.scripted("Wait", "Not yet.", "The body.", "a longer window agrees.", against="the window is short.",
                              read="Thesis unclear · Timing early · Contract n/a")
    lines = [line for line in _lines(answer) if line]
    assert lines == ["Verdict: Wait — Not yet.", copilot.SCRIPTED_NOTE, "Read: Thesis unclear · Timing early · Contract n/a",
                     "The body.", "Against: the window is short.", "Changes if: a longer window agrees."]


def test_every_scripted_answer_leads_with_a_verdict_and_keeps_the_simulated_note():
    fake = copilot.FakeAdapter
    answers = [
        fake._moment({}), fake._changes({}), fake._review({}), fake._week({}), fake._options({}),
        fake._trade_plan_text("NBIS", {}), fake._write("NBIS", "", {"propose_plan": {"proposal": {"kind": "memory"}}}),
        fake._write("NBIS", "plan it", {}), fake._write("NBIS", "", {}),
        fake._changes({"state": "ok", "investigation": {"updated_at": "2026-10-27T15:00:00Z", "title": "NBIS bounce", "conclusion": None},
                       "alerts": [{"symbol": "NBIS", "fired": {"price": 92.1, "at": "10:31"}}], "research_jobs": []}),
    ]
    for answer in answers:
        first, blank, note = _lines(answer)[:3]
        assert VERDICT_LINE.match(first), first
        assert blank == "" and note == copilot.SCRIPTED_NOTE
    assert _lines(answers[-1])[0] == "Verdict: Focus — 1 linked alert fired since you last looked."
    assert answers[-1].endswith("\n\nChanges if: a fresh read of the group or the level disagrees with the saved conclusion.")


def test_a_streamed_turn_is_in_the_format_end_to_end():
    first = _turn([{"role": "user", "content": "NBIS looks like it might recover. Is the whole neocloud group confirming?"}],
                  copilot.FakeAdapter(0))
    answer = _text(first)
    assert VERDICT_LINE.match(_lines(answer)[0])
    assert re.search(r"\n\nChanges if: [^\n]+$", answer)
    pushback = _turn([{"role": "user", "content": "NBIS looks like it might recover."}, {"role": "assistant", "content": answer},
                      {"role": "user", "content": "But CRWV and APLD are recovering too."}], copilot.FakeAdapter(0))
    assert _lines(_text(pushback))[0] == "Verdict: Wait — The group is confirming; NBIS is lagging it."


def test_an_image_note_goes_under_the_verdict_line_in_the_stream_and_the_final_text():
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "A" * 4096}}
    messages = [{"role": "user", "content": "Remember that NBIS reclaims 90 on volume.", "images": [image]}]

    async def collect():
        return [pair async for pair in copilot.FakeAdapter(0).stream_round("", messages, [], allow_tools=False)]
    events = asyncio.run(collect())
    streamed = "".join(value for kind, value in events if kind == "text")
    final = next(value for kind, value in events if kind == "final").content[0]["text"]
    assert streamed == final
    first, _, note = _lines(final)[:3]
    assert VERDICT_LINE.match(first) and note.startswith("_(Simulated: received 1 image (3 KB)")


def test_the_lock_screen_drops_the_verdict_label_and_the_saved_answer_keeps_it():
    assert week_review_auto.answer_lines("Verdict: Pattern — 6 trades, +$120.\n\n- Planned 4")[:2] == ["Pattern — 6 trades, +$120.", "Planned 4"]
    row = PremarketPrep(day=date(2026, 10, 28), body="Verdict: Focus — NBIS 95C expires today.\nNBIS 2% from its trigger.")
    _, body, _ = premarket_prep.message(row)
    assert body == "Focus — NBIS 95C expires today.\nNBIS 2% from its trigger."
    assert premarket_prep.unlabelled("**Verdict:** Hold — Nothing expires today.") == "Hold — Nothing expires today."  # the saved conclusion too


def test_both_chat_jobs_explain_the_tradeoff_in_prose_without_losing_the_evidence_rules():
    for job in ("desk", "telegram"):
        prompt = copilot_prompt.PROMPTS[job]
        assert "which side the evidence favours" in prompt and "if neither has an edge" in prompt
        assert "Premium, spread and break-even move" in prompt and "chain's as-of" in prompt
        assert "get_option_candidates" in prompt and "never estimate" in prompt
        assert "You cannot place orders" in prompt and "propose_plan only proposes" in prompt


def test_a_scripted_compare_names_both_sides_and_keeps_the_row_order():
    answer = _text(_turn([{"role": "user", "content": "Which: NBIS 10/30 vs 11/6 calls?"}], copilot.FakeAdapter(0)))
    lines = [line for line in _lines(answer) if line]
    assert VERDICT_LINE.match(lines[0]) and lines[1] == copilot.SCRIPTED_NOTE
    assert lines[2] == "Read: Thesis unclear · Timing unclear · Contract unclear"
    assert lines[3] == "Compare: NBIS 10/30 | 11/6 calls"
    assert [line.split(":")[0] for line in lines[4:]] == ["Needs", "Risks", "Breaks if", "Costs", "Against", "Changes if"]
    assert all(line.count(" | ") == 1 for line in lines[3:8])
    plain = copilot.FakeAdapter._compare("Which is better, enter now or wait for 95.9?")
    assert "Compare: enter now | wait for 95.9\n" in plain and "Costs:" not in plain and "Contract n/a" in plain


# --------------------------------------------------------------------------- the length rule where the answer is written

def test_chat_and_legacy_formats_keep_the_same_word_limit():
    from app.ai import copilot_graders
    budgets = (copilot_answer.HEADLINE_WORDS, copilot_answer.BULLET_WORDS, copilot_answer.AGAINST_WORDS, copilot_answer.CHANGES_WORDS)
    assert budgets[0] + 3 * budgets[1] + budgets[2] + budgets[3] < copilot_answer.MAX_WORDS == 120
    assert budgets[0] + 10 * copilot_answer.COMPARE_CELL_WORDS + budgets[2] + budgets[3] < copilot_answer.MAX_WORDS  # five compare rows
    assert copilot_graders.MAX_WORDS is copilot_answer.MAX_WORDS  # the eval's length check measures the rule the prompt states
    for job in ("desk", "telegram"):
        shape = copilot_prompt.SHAPE[job]
        for instruction in (copilot_prompt.FORMAT[job], shape):
            assert f"under {copilot_answer.MAX_WORDS} words" in instruction
            assert "asks for more" in instruction and "trade or week review" in instruction
            assert "sentence and word limits" in instruction and "Deep read" in instruction and "250 words" in instruction
            assert "full coverage" in instruction and "35 to 55 words" in instruction
        assert shape.startswith("[Answer shape:") and shape.endswith("]")
        assert copilot_answer.word_count(shape) <= copilot_answer.MAX_WORDS
        assert copilot_answer.without_shape("Why?\n\n" + shape) == "Why?"


def test_the_answer_shape_reminder_ends_the_owner_message_and_follows_every_tool_result():
    from app.ai import copilot_context
    from tests.test_copilot_adversarial import Scripted, _say, _use
    adapter = Scripted([_use("get_quotes", {"symbols": ["NBIS"]})], [_use("get_peer_moves", {"symbol": "NBIS"}, 1)],
                       [_say("Verdict: Hold — Fine.")])
    events = _turn([{"role": "user", "content": "Is NBIS holding?"}], adapter)
    assert _text(events) == "Verdict: Hold — Fine." and len(adapter.seen) == 3
    first = adapter.seen[0]["messages"][-1]["content"]
    assert first.endswith("Is NBIS holding?\n\n" + copilot_answer.ANSWER_SHAPE)
    assert copilot_context.user_text(first) == "Is NBIS holding?"  # the scripted model reads only the owner's words
    for round_no in (1, 2):
        blocks = adapter.seen[round_no]["messages"][-1]["content"]
        assert blocks[-1] == {"type": "text", "text": copilot_answer.ANSWER_SHAPE}
        assert blocks and all(b["type"] == "tool_result" for b in blocks[:-1])  # the API wants the results first
    assert adapter.seen[2]["messages"][-1]["content"][0]["tool_use_id"] == "s_get_peer_moves_1"
