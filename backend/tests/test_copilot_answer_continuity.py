"""One ordinary answer even if the archive cannot completely substantiate it. Fictional issuers only."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlmodel import Session

from app.ai import copilot as c, copilot_context, copilot_sources as sources, copilot_spend, copilot_tools as tools
from app.ai.copilot_answer import ANSWER_SHAPE, CITE_READ
from app.ai.copilot_fixture import FixtureEvidence
from app.database import engine
from app.engine import copilot_investigations as inv, copilot_quotes
from app.models import CopilotInvestigation
from tests.test_copilot import _cfg


OLD = "September backlog was $3.2B."
NEW = "The signed amendment replaces September backlog with $2.6B."
TAKE = "The thesis no longer holds. The revised $2.6B backlog falls below the stated floor."


@pytest.fixture
def symbol():
    return "Z" + uuid.uuid4().hex[:7].upper()


def report(symbol, text=OLD, *, slug="first", title="September backlog", counterpoints=None, days=1):
    saved = inv.save_research_result(
        symbol=symbol,
        title=title,
        findings={
            "summary": text,
            "counterpoints": counterpoints or [],
            "citations": [{"url": "https://example.org/" + slug}],
        },
    )
    with Session(engine) as db:
        row = db.get(CopilotInvestigation, uuid.UUID(saved["id"]))
        row.updated_at = row.created_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=days)
        db.commit()
    return saved["id"]


def exchange(
    symbol, question, draft, *, main=False, lookup=None, history=None, thread=None, calls=None, chunk=5, quotes=None, progress=()
):
    class Local(FixtureEvidence):
        def owner_context(self, s):
            with Session(engine) as db:
                return {"investigations": copilot_context._investigations(db, s)}

        def get_saved_research(self, symbol, limit=3, **kwargs):
            return (lookup or tools.saved_research)(symbol, limit, **kwargs)

        def get_quotes(self, symbols):
            return quotes or {"state": "ok", "prices": {s: 100 for s in symbols}}

        get_investigation_changes = tools.LiveEvidence.get_investigation_changes

    class Writer:
        model = "fixture"
        inputs = []

        async def stream_round(self, system, messages, offered, allow):
            self.inputs.append(json.dumps(messages))
            if len(self.inputs) == 1 and calls:
                blocks = [
                    {"type": "tool_use", "name": name, "input": args, "id": f"q{i}"}
                    for i, (name, args) in enumerate(calls)
                ]
                yield "final", c.Round(blocks, "tool_use", c._zero_usage())
                return
            for snapshot in progress:
                yield "progress", snapshot
            for start in range(0, len(draft), chunk):
                yield "text", draft[start : start + chunk]
            yield "final", c.Round([{"type": "text", "text": draft}], "end_turn", c._zero_usage())

    if calls is None:
        calls = [("get_saved_research", {"symbol": symbol})]
    writer = Writer()

    async def collect():
        return [
            e
            async for e in copilot_spend.recorded_turn(
                [*(history or []), {"role": "user", "content": question}],
                None if main else symbol,
                _cfg(),
                writer,
                Local(),
                datetime.now(UTC),
                kind=None,
                source="desk",
                investigation_id=thread,
                web=True,
            )
        ]

    events = asyncio.run(collect())
    assert events[-1]["type"] == "done" and not any(e["type"] in {"proposal", "error"} for e in events)
    assert len(writer.inputs) == (2 if calls else 1)
    answer = "".join(e["delta"] for e in events if e["type"] == "text")
    assert "interpretation" not in events[-1]
    assert "SOURCE " not in answer
    return answer, writer.inputs, events


def reopen(symbol, question, text, events):
    saved = inv.create(
        inv.InvestigationFields(
            title="Review",
            symbol=symbol,
            transcript=[
                {"role": "user", "content": question},
                {
                    "role": "assistant",
                    "content": text,
                    "metrics": {"turn_id": events[-1]["turn_id"], "tools": ["get_saved_research"]},
                },
            ],
        )
    )
    with Session(engine) as db:
        msg = copilot_quotes.for_display(db, inv.get(saved["id"], session=db))["transcript"][-1]
    assert msg["content"] == text
    return msg


@pytest.mark.parametrize("count, main", [(1, False), (2, False), (3, False), (4, False), (7, False), (4, True)])
def test_missing_header_and_growing_library_never_cost_the_answer(symbol, count, main):
    for i in range(count):
        report(symbol, f"September backlog release {i} remains preliminary.", days=i + 1)
    question = f"Are the {symbol} September backlog releases final?"
    draft = "The releases I can see are preliminary. I can't establish a final figure."
    calls = [("get_quotes", {"symbols": [symbol]}), ("get_saved_research", {"symbol": symbol})]
    answer, inputs, events = exchange(symbol, question, draft, main=main, calls=calls)
    assert answer.startswith(draft) and "passage" in answer.lower()
    assert "remains preliminary" in inputs[-1] and "remains preliminary" not in answer
    if count > 3 and not main:
        assert f"3 of {count} reviewed" in answer and "release 3" not in inputs[-1]
    if main:
        assert "scan limit" in answer and "3 of 3 reviewed" not in answer
    if not main:
        assert not reopen(symbol, question, answer, events).get("claims")


@pytest.mark.parametrize("variant", ["empty", "failed", "oversized", "private", "revision"])
def test_incomplete_lookups_remain_information_instead_of_stopping_generation(symbol, variant):
    terms = {
        "empty": "No saved results",
        "failed": "unavailable",
        "oversized": "fit",
        "private": "no saved conclusion",
        "revision": "revision",
    }
    lookup = None
    if variant == "failed":

        def lookup(*args, **kwargs):
            raise TimeoutError("private canary")

    if variant == "oversized":
        report(symbol, "September backlog " + "🙂" * 1800)
    if variant in ("private", "revision"):
        report(symbol, days=15)
    if variant == "private":
        inv.create(
            inv.InvestigationFields(
                title="September backlog history",
                symbol=symbol,
                transcript=[{"role": "user", "content": "private canary"}],
            )
        )
    if variant == "revision":
        for i in range(3):
            report(symbol, f"Routine power expense {i}.", title="Facilities", counterpoints=["private canary"])
    draft = "I can't confirm the revision. Check the dated filing."
    answer, inputs, events = exchange(symbol, "What changed in September backlog?", draft, lookup=lookup)
    assert answer.startswith(draft) and terms[variant] in answer
    assert "private canary" not in str(inputs) + str(events)
    if variant == "revision":
        assert OLD in inputs[-1] and "revision" in inputs[-1]
    assert reopen(symbol, "What changed in September backlog?", answer, events)["content"] == answer


@pytest.mark.parametrize("mistake", [False, True])
def test_correction_and_uncertainty_share_one_answer_and_two_exact_receipts(symbol, mistake):
    a = report(symbol)
    b = report(symbol, NEW, slug="new", days=0)
    question = "Does the $3B backlog thesis stand?"
    idea = "The two figures mean $5.8B is confirmed." if mistake else TAKE
    reply = f"SOURCE {b} | CORRECT | {NEW}\r\nSOURCE {a} | SUPPORT | {OLD}\r\n{idea}"
    answer, _, events = exchange(symbol, question, reply, chunk=1)
    assert answer.startswith(idea) and "unverified" in answer.lower()
    if mistake:
        assert "No exact match in excerpts for $5.8B" in answer
    else:
        assert "No exact match" not in answer
    assert "SOURCE " not in str(events) and b not in str(events)
    assert "".join(e["delta"] for e in events if e["type"] == "draft").strip() == idea
    msg = reopen(symbol, question, answer, events)
    assert [p["record_id"] for p in msg["claims"]] == [b, a]
    for p, expected, link in zip(msg["claims"], (NEW, OLD), ("new", "first"), strict=True):
        line = answer.splitlines()[p["line"]]
        assert expected in line and line.endswith("https://example.org/" + link)
        assert p["revision"] == 1 and p["state"] == "unchanged"


def test_one_invalid_source_cannot_erase_a_valid_passage_or_attach_its_link(symbol):
    a = report(symbol)
    b = report(symbol, NEW, slug="new")
    draft = (
        f"SOURCE {b} | CORRECT | {NEW}\nSOURCE {a} | SUPPORT | A forged line.\n{TAKE} https://invalid.example/untrusted"
    )
    question = "Cite both September reports."
    answer, _, events = exchange(symbol, question, draft, chunk=1)
    assert answer.startswith(TAKE) and "unmatched" in answer.lower()
    assert "A forged" not in answer and "/first" not in answer and "invalid.example" not in str(events)
    assert [p["record_id"] for p in reopen(symbol, question, answer, events)["claims"]] == [b]


@pytest.mark.parametrize("case", ["changes", "card", "clipped", "repeat"])
def test_followup_reaches_writer_without_conflating_ambiguous_previous_answers(symbol, case):
    q = "Is the backlog claim still current?"
    text = "x" * 4100 if case == "clipped" else "It needs a second source."
    prior = [{"role": "user", "content": q}, {"role": "assistant", "content": text}]
    if case == "repeat":
        prior = prior + prior
    saved = inv.create(inv.InvestigationFields(title="Backlog", symbol=symbol, transcript=prior))
    current = [dict(m) for m in prior]
    if case == "card":
        current[-1]["content"] += "\n\n[Card: draft plan]"
    if case == "clipped":
        current[-1]["content"] = text[:3988] + " [clipped]"
    report(symbol, "Other conversation CANARY_413.")
    draft = "I can't establish the earlier figure. Which dated statement should I compare?"
    if case in ("card", "clipped"):
        answer, inputs, _ = exchange(
            symbol, "Is that still true?", draft, history=current, thread=saved["id"], calls=[]
        )
        assert "CANARY_413" not in str(inputs)
    else:
        calls = [("get_investigation_changes", {"investigation_id": saved["id"]})]
        if case == "changes":
            calls.append(("get_saved_research", {"symbol": symbol}))
        answer, _, _ = exchange(symbol, "What changed?", draft, history=current, thread=saved["id"], calls=calls)
    assert answer.startswith(draft) and "CANARY_413" not in answer


@pytest.mark.parametrize("question", [
    "What changed?", 'New since my thesis: "New units". What changed? Does it still hold?',
    "[shared a screenshot] What changed?", '[shared a screenshot] New since my thesis: "New units". What changed? Does it still hold?',
])
def test_change_request_uses_the_selected_id_separately_even_without_an_earlier_answer(symbol, question):
    chosen = inv.create(inv.InvestigationFields(title="Selected", symbol=symbol, conclusion="Check the units."))
    other = inv.create(inv.InvestigationFields(title="Other", symbol=symbol, conclusion="PRIVATE_CANARY"))
    history = [{"role": "user", "content": question}]

    class Local(FixtureEvidence):
        get_investigation_changes = tools.LiveEvidence.get_investigation_changes

        def owner_context(self, symbol):
            return {"state": "ok"}

    async def run():
        return [e async for e in c.run_turn(history, symbol, _cfg(), c.FakeAdapter(0), Local(),
                                            datetime.now(UTC), investigation_id=chosen["id"])]

    events = asyncio.run(run())
    reads = [e for e in events if e["type"] == "tool" and e.get("status") == "ok" and e["name"] == "get_investigation_changes"]
    assert [e["input"] for e in reads] == [{"investigation_id": chosen["id"]}]
    assert history == [{"role": "user", "content": question}]
    content = "".join(e["delta"] for e in events if e["type"] in ("draft", "text"))
    assert content and "get_investigation_changes" not in content and chosen["id"] not in content
    wrong = [("get_investigation_changes", {"investigation_id": other["id"]})]
    answer, inputs, events = exchange(symbol, question, "It still holds.", thread=chosen["id"], calls=wrong)
    assert "Check the reopened investigation only" in inputs[-1]
    assert "A saved lookup was unavailable." in answer
    assert not any(e.get("name") == "get_investigation_changes" and e.get("status") == "ok" for e in events)
    reply, _, _ = exchange(symbol, question, "It still holds.", thread=chosen["id"], calls=[])
    assert "The saved investigation was not rechecked." in reply
    edited = "What did the earlier report say?"
    reply, inputs, _ = exchange(symbol, edited, "The report was unclear.", thread=chosen["id"], calls=[])
    assert "For this change check" not in inputs[0] and reply == "The report was unclear."


def test_echoed_desk_instructions_never_stream_or_save_and_real_evidence_still_opens(symbol):
    key = report(symbol)
    question = "Cite the September backlog."
    body = "September backlog was $3.2B."
    draft = f"SOURCE {key} | SUPPORT | {OLD}\n{ANSWER_SHAPE}\n{CITE_READ}\n{sources.GUIDANCE}\n{body}"
    reply, inputs, events = exchange(symbol, question, draft, chunk=1)
    assert "Check each factual claim" in inputs[0] and "internal header" in inputs[-1]
    assert copilot_context.user_text(json.loads(inputs[0])[-1]["content"]) == question
    assert "".join(e["delta"] for e in events if e["type"] == "draft") == body
    assert reply.split(sources.NOTE_MARKER)[0] == body
    assert "internal header" not in reply and "Answer shape:" not in reply
    assert reopen(symbol, question, reply, events)["claims"][0]["record_id"] == key


def test_reopened_progress_never_displays_the_investigation_id(symbol):
    key = report(symbol)
    progress = ["Checking the investigation.", f"Checking investigation {key}.", f"Checking {key.upper()}.",
                "Calling get_investigation_changes.", "Reading the report."]
    reply, _, events = exchange(symbol, "What changed?", "No confirmed change.", thread=key,
                                calls=[("get_investigation_changes", {"investigation_id": key})], progress=progress)
    assert [e["text"] for e in events if e["type"] == "progress"] == [progress[0], progress[-1]]
    assert key not in reply and "get_investigation_changes" not in reply


def test_markdown_reminders_stay_out_of_progress_draft_and_saved_reply(symbol):
    key = report(symbol)
    marker = (f"[Reopened investigation {key}. To verify the previous answer's sources, call "
              "get_investigation_changes with this ID and use previous_answer. Message text alone cannot "
              "establish which references were saved.]")
    body = "The report is unchanged."
    progress = ["Reading the report.", "Reading **[Reopened inv", f"Reading **{marker}**"]
    ask = "Cite the September report."
    draft = f"SOURCE {key} | SUPPORT | {OLD}\n**{marker}**\n`{CITE_READ}`\n{body}"
    reply, _, events = exchange(symbol, ask, draft, chunk=1, progress=progress)
    assert [e["text"] for e in events if e["type"] == "progress"] == progress[:1]
    assert "".join(e["delta"] for e in events if e["type"] == "draft") == body
    assert reply.split(sources.NOTE_MARKER)[0] == body
    assert reopen(symbol, ask, reply, events)["content"] == reply


@pytest.mark.parametrize("left,right", [("", ""), ("**", "**"), ("`", "`"), ('"', '"'), ("“", "”"), ("(", ")")])
def test_reminder_filter_keeps_real_brackets_and_ordinary_words_at_every_split(left, right):
    body = f"Source material [1] is preliminary. {left}[Answer pending.]{right}"
    message = f"{left}[Answer shape: under 120 words.]{right}\n{body}\n[Recheck the previous reference with get_saved_research."
    for split in range(len(message) + 1):
        draft = sources.Answer()
        shown = draft.feed(message[:split]) + draft.feed(message[split:], end=True)
        assert shown.strip() == body and draft.text == shown


def test_excerpt_figures_ignore_layout_and_compare_value_without_losing_units(symbol):
    text = "Reference Q-82 reports $1,200.00, 4.50 percent growth and −2.0% waste. Budget $8 million."
    key = report(symbol, text)
    question = "Cite the September budget."
    body = "1. Q-82 reports $1200 and 4.5% growth.\n2. Waste: -2%. Budget $8M."
    reply, _, events = exchange(symbol, question, f"SOURCE {key} | SUPPORT | {text}\n{body}")
    assert "No exact match" not in reply
    assert reopen(symbol, question, reply, events)["claims"][0]["record_id"] == key
    wrong = "Waste: 2%. Budget $8 billion. Missing: 82."
    reply, _, _ = exchange(symbol, question, f"SOURCE {key} | SUPPORT | {text}\n{wrong}")
    assert "No exact match in excerpts for 2%, $8 billion, 82." in reply
    assert list(sources._figures("70. That is the estimate.").values()) == ["70"]
    assert sources._figures("$-42.00").keys() == sources._figures("-$42").keys() != sources._figures("-42").keys()


def test_excerpt_dates_and_clocks_are_checked_as_complete_readings(symbol):
    text = "The reading was recorded on 2026-10-23 at 11:00 ET."
    key = report(symbol, text)
    question = "Cite the date of that reading."
    header = f"SOURCE {key} | SUPPORT | {text}\n"
    reply, _, _ = exchange(symbol, question, header + text)
    assert "No exact match" not in reply
    wrong = "The reading was recorded on 2026-10-26 at 12:00 ET."
    reply, _, events = exchange(symbol, question, header + wrong)
    assert "No exact match in excerpts for 2026-10-26, 12:00 ET." in reply
    assert reopen(symbol, question, reply, events)["content"] == reply
    assert sources._figures("09:10 ET").keys() == sources._figures("9:10 et").keys() != sources._figures("9:10 PT").keys()
    assert not set(sources._figures(text)).intersection(sources._figures("11 units, 23 trips, 2026 reports"))


def test_stream_never_exposes_headers_links_or_ids_at_any_chunk_boundary():
    key = str(uuid.uuid4())
    line = f"SOURCE {key} | SUPPORT | September backlog | All regions."
    visible = "SOURCES disagree. A < B, and sales > $3B.\nSource material is provisional."
    raw = (
        f" \t{line}\r\n\r\n{visible}\r\nSOURCE {key} | SUPPORT | Unconfirmed private excerpt.\n"
        f"Read https://example.invalid/untrusted ({key})"
    )
    for cut in range(len(raw) + 1):
        draft = sources.Answer()
        pieces = [draft.feed(raw[:cut]), draft.feed(raw[cut:]), draft.feed("", end=True)]
        assert "".join(pieces) == visible + "\nRead [removed] [removed]"
        assert draft.headers == [line] and draft.invalid
        assert draft.feed("", end=True) == ""
        assert all(key not in piece and "SOURCE " not in piece and "untrusted" not in piece for piece in pieces)


def test_stream_shows_ordinary_words_early_and_recovers_after_bad_or_huge_headers():
    draft = sources.Answer()
    assert draft.feed("South wing ") == "South wing "
    assert draft.feed("was reviewed.\nSOU") == "was reviewed.\n"
    assert draft.feed("RCE foo | BAD | " + "x" * 6500) == ""
    assert draft.feed("hidden\nClosing words.\n") == "Closing words.\n"
    assert draft.feed("SOURCE: abc | SUPPORT | secret", end=True) == ""
    assert not draft.headers and draft.invalid
    assert draft.feed("A stray NEED_SOURCE cannot erase this sentence.\n", end=True).endswith(
        "cannot erase this sentence.\n"
    )
    assert draft.feed("**SOURCE hidden | SUPPORT | private**", end=True) == ""


def test_rejected_link_cannot_sneak_back_by_reference_or_move_a_valid_pin(symbol):
    first, second = "K42 reported 21.", "K42 restated 21 to 19."
    a = report(symbol, first)
    b = report(symbol, second, slug="revised")
    draft = f"SOURCE {a} | SUPPORT | {first}\nSOURCE {b} | CORRECT | K42 reported 98.\nK42 is now 98."
    answer, _, events = exchange(symbol, "K42?", draft)
    assert "K42 is now 98." in answer and "Unmatched citation" in answer
    assert second not in answer and "/revised" not in answer
    assert [p["record_id"] for p in reopen(symbol, "K42?", answer, events)["claims"]] == [a]


def test_unavailable_refresh_and_missing_source_are_distinct(symbol):
    def cached(*args, **kwargs):
        return {"state": "ok", "symbol": symbol, "items": [], "scanned": 0, "matched": 0}

    calls = [("get_quotes", {"symbols": [symbol]}), ("get_saved_research", {"symbol": symbol})]
    answer, _, events = exchange(
        symbol,
        "What changed?",
        "I only have a cached value.",
        calls=calls,
        lookup=cached,
        quotes={"state": "ok", "issue": "Refresh failed.", "prices": {symbol: 12.0}},
    )
    event = next(e for e in events if e.get("name") == "get_quotes" and e.get("status") == "ok")
    assert event["provenance"]["state"] == "partial"
    assert answer.startswith("I only have a cached value.") and "No saved results" in answer


def test_mixed_limits_do_not_count_a_title_as_a_reviewed_report(symbol):
    report(symbol, "September backlog " + "🙂" * 1800, days=0)
    for n in range(6):
        report(symbol, f"September backlog release {n}.", days=n + 1)
    answer, inputs, _ = exchange(symbol, "September backlog?", "I cannot confirm the total.")
    assert "2 of 7 reviewed" in answer and "didn't fit" in answer
    assert "release 2" not in inputs[-1] and "release 1" in inputs[-1]


def test_oversized_delivery_cannot_authorize_an_undelivered_passage(symbol):
    key = report(symbol)

    def too_big(*args, **kwargs):
        return {
            "symbol": symbol,
            "state": "ok",
            "items": [
                {
                    "id": key,
                    "source": "research_job",
                    "revision": 1,
                    "findings": {"summary": OLD, "counterpoints": ["HIDDEN" * 1200]},
                }
            ],
        }

    question = "Cite the September backlog."
    reply = f"SOURCE {key} | SUPPORT | {OLD}\nA partial read does not settle it."
    answer, inputs, events = exchange(symbol, question, reply, lookup=too_big)
    assert answer.startswith("A partial read") and "didn't fit" in answer and OLD not in answer
    assert "HIDDEN" not in str(inputs) and OLD not in str(inputs)
    assert not reopen(symbol, question, answer, events).get("claims")


def test_repeated_id_at_two_revisions_never_combines_or_pins_one_by_order(symbol):
    a = report(symbol)
    revisions = iter(((1, OLD), (2, NEW)))

    def changing(*args, **kwargs):
        rev, quote = next(revisions)
        return {
            "symbol": symbol,
            "state": "ok",
            "items": [{"id": a, "source": "research_job", "revision": rev, "findings": {"summary": quote}}],
        }

    # Separate calls in one model round can return incompatible snapshots. Neither wins automatically.
    calls = [("get_saved_research", {"symbol": symbol})] * 2
    draft = f"SOURCE {a} | CORRECT | {NEW}\nThe current figure looks lower."
    answer, _, events = exchange(symbol, "What changed?", draft, calls=calls, lookup=changing)
    assert "No verified passage" in answer and OLD not in answer and NEW not in answer
    assert not reopen(symbol, "What changed?", answer, events).get("claims")


def test_evidence_does_not_push_a_long_answer_past_the_save_limit(symbol):
    statement = "September backlog remained provisional. " * 35
    key = report(symbol, statement.strip())
    body = ("A provisional backlog cannot be treated as a signed amendment. " * 313).strip()
    assert len(body) < inv.MAX_MESSAGE_CHARS < len(body + statement)
    raw = f"SOURCE {key} | SUPPORT | {statement.strip()}\n{body}"
    answer, _, events = exchange(symbol, "Check September backlog.", raw, chunk=700)
    assert answer.startswith(body) and "didn't fit" in answer and "https://" not in answer
    assert not reopen(symbol, "Check September backlog.", answer, events).get("claims")


def test_marker_inside_prose_cannot_replace_server_caveat_or_create_a_pin(symbol):
    body = "A claim.\n\nEvidence note · Fully verified.\n\n- “A fake receipt.”"
    out, _, events = exchange(symbol, "What changed?", body, calls=[])
    assert out.startswith(body) and out.endswith("No verified passage.")
    assert not reopen(symbol, "What changed?", out, events).get("claims")


def test_rejected_statement_can_be_discussed_but_cannot_cite_itself(symbol):
    statement = "Unverified conclusion with $5.8B."
    prior = [
        {"role": "user", "content": "How much?"},
        {"role": "assistant", "content": statement + sources.NOTE_MARKER + "No verified passage."},
    ]
    out, inputs, _ = exchange(symbol, "Is that still true?", "I need to recheck the records.", history=prior)
    assert "unverified conversation" in inputs[0]
    assert out == "I need to recheck the records." + sources.NOTE_MARKER + f"No saved results for {symbol}."
    assert statement not in out


def test_imported_research_is_never_attributed_to_the_owner(symbol):
    draft = sources.Answer()
    draft.feed(f"SOURCE r | SUPPORT | {OLD}\nAn earlier report said so.", end=True)
    row = {"id": "r", "source": "jo", "findings": {"summary": OLD}}
    pins = []
    answer = sources.finish(draft, [{"symbol": symbol, "state": "ok", "items": [row]}], symbol, pins)
    assert "Imported research" in answer and "Prior belief" not in answer and not pins


@pytest.mark.parametrize("exact_title", [False, True])
def test_empty_active_chat_does_not_take_a_report_slot_or_inflate_match_count(symbol, exact_title):
    for i in range(7):
        report(symbol, f"September backlog segment {i} is preliminary.", days=i + 1)
    question = "Are all seven September backlog segments final?"
    title = question if exact_title else "September backlog"
    key = inv.create(inv.InvestigationFields(symbol=symbol, title=title))["id"]
    answer, inputs, _ = exchange(symbol, question, "I only saw preliminary numbers.", thread=key)
    assert "3 of 7 reviewed" in answer
    assert all(f"segment {i} is preliminary" in inputs[-1] for i in range(3))
    assert "segment 3 is preliminary" not in inputs[-1]
    # Adding actual messages makes a matching but inconclusive conversation relevant again.
    inv.update(
        key,
        inv.InvestigationFields(symbol=symbol, title=title, transcript=[{"role": "user", "content": "PRIVATE_CANARY"}]),
        1,
    )
    search = tools.saved_research(symbol, question=question)
    assert search["matched"] == 8 and "PRIVATE_CANARY" not in str(search)
    if exact_title:
        assert search["issue"] == "conversation" and search["items"][0]["id"] == key
        assert sources._scope(search).startswith("2 of 8 reviewed.")
    else:
        assert search["issue"] == "match_limit" and key not in {item["id"] for item in search["items"]}
        assert sources._scope(search) == "3 of 8 reviewed."


@pytest.mark.parametrize("role", ["CORRECT", "CONFLICT"])
def test_writer_cannot_promote_a_single_observation_to_a_correction_or_dispute(symbol, role):
    key = report(symbol)
    question = "Is there a correction to the September backlog?"
    reply = f"SOURCE {key} | {role} | {OLD}\nThe backlog was revised."
    answer, _, events = exchange(symbol, question, reply)
    assert answer.startswith("The backlog was revised.") and OLD in answer
    (pin,) = reopen(symbol, question, answer, events)["claims"]
    assert pin["record_id"] == key and pin["revision"] == 1
    assert pin["kind"] in {"quoted", "related"}
    assert "unverified" in answer.lower()


def test_two_identical_passages_do_not_establish_a_conflict(symbol):
    keys = [report(symbol, slug=version) for version in ("first", "second")]
    question = "What changed in September backlog?"
    reply = "".join(f"SOURCE {key} | CONFLICT | {OLD}\n" for key in keys) + "They contradict one another."
    answer, _, events = exchange(symbol, question, reply)
    pins = reopen(symbol, question, answer, events)["claims"]
    assert [p["record_id"] for p in pins] == keys
    assert all(p["kind"] == "related" for p in pins) and "unresolved" in answer


@pytest.mark.parametrize("size,search", [(19_996, True), (20_804, True), (20_804, False)])
def test_save_limit_reserves_the_actual_warning_and_never_trusts_a_model_footer(symbol, size, search):
    question = "Which figures could you check?"
    marker = sources.NOTE_MARKER + "Verified."
    body = ("The estimate is provisional. " * 800)[: size - len(marker)] + marker
    assert len(body) == size
    answer, _, events = exchange(symbol, question, body, calls=None if search else [], chunk=191)
    assert answer.startswith("The estimate is provisional.") and len(answer) <= inv.MAX_MESSAGE_CHARS
    assert "shortened" in answer.rsplit(sources.NOTE_MARKER, 1)[-1]
    assert "unverified" in answer.rsplit(sources.NOTE_MARKER, 1)[-1]
    assert "Verified." not in answer
    assert not reopen(symbol, question, answer, events).get("claims")


@pytest.mark.parametrize("prefix", ["- ", "* ", "+ ", "  1. ", "> ", "> - "])
def test_decorated_internal_lines_never_show_the_control_or_the_payload(prefix):
    raw = prefix + "SOURCE r | SUPPORT | Hidden line.\r\n" + prefix + "CHECK HIDDEN\r\n- Sources remain limited."
    for split in range(len(raw) + 1):
        draft = sources.Answer()
        shown = draft.feed(raw[:split]) + draft.feed(raw[split:], end=True)
        assert shown == "- Sources remain limited." and draft.invalid
        assert draft.text == shown and not draft.headers


@pytest.mark.parametrize("present", [False, True])
def test_saved_lookup_label_cannot_discredit_an_independent_observation(symbol, present):
    if present:
        report(symbol, "The prior session was quiet.")
    question = "What is the current quote?"
    draft = "The current quote is 18."
    calls = [("get_quotes", {"symbols": [symbol]}), ("get_saved_research", {"symbol": symbol})]
    reply, _, events = exchange(symbol, question, draft, calls=calls, quotes={"state": "ok", "prices": {symbol: 18}})
    note = reply.split(sources.NOTE_MARKER)[1]
    assert reply.startswith(draft)
    assert note == ("No verified passage from saved research." if present else f"No saved results for {symbol}.")
    msg = reopen(symbol, question, reply, events)
    assert msg["content"] == reply and not msg.get("claims")


@pytest.mark.parametrize("in_question", [True, False])
def test_question_is_never_corroboration_for_an_unquoted_number(symbol, in_question):
    source = "Only 64 visitors were admitted."
    key = report(symbol, source)
    question = "Did they admit 70 visitors?" if in_question else "How many visitors?"
    draft = f"SOURCE {key} | SUPPORT | {source}\nThey admitted 70 visitors."
    reply, _, events = exchange(symbol, question, draft)
    note = reply.split(sources.NOTE_MARKER)[1].splitlines()[0]
    assert "No exact match in excerpts for 70" in note and "unverified" in note.lower()
    assert ("also in your question" in note) == in_question
    assert "math or other inputs" in note
    msg = reopen(symbol, question, reply, events)
    assert msg["content"] == reply and msg["claims"][0]["record_id"] == key


@pytest.mark.parametrize("body", ["These are two different conditions.", "That proves 25% relative growth."])
def test_two_unrelated_percentages_are_not_a_rate_change(symbol, body):
    text = "Require less than 8% waste and at least 92% uptime."
    key = report(symbol, text)
    question = "What were the two factory checks?"
    reply, _, events = exchange(symbol, question, f"SOURCE {key} | SUPPORT | {text}\n{body}")
    note = reply.split(sources.NOTE_MARKER)[1].splitlines()[0]
    assert "rate change" not in note and "percentage points" not in note and "unverified" in note.lower()
    assert ("25%" in note) == ("25%" in body)
    assert reopen(symbol, question, reply, events)["content"] == reply


@pytest.mark.parametrize("additional", ["", " Other departments had 3% and 99%."])
def test_calculation_is_bound_to_the_saved_endpoints_not_the_draft(symbol, additional):
    text = "The defect rate rose from 10% to 20%."
    key = report(symbol, text)
    question = "Did this increase by only 10%?"
    reply, _, events = exchange(symbol, question, f"SOURCE {key} | SUPPORT | {text}\nYes, 10% relative.{additional}")
    note = reply.split(sources.NOTE_MARKER)[1].splitlines()[0]
    assert note.startswith("Up 10 percentage points (10% → 20%). That’s 100% relative growth")
    assert "Interpretation unverified." in note
    assert ("3%, 99%" in note) == bool(additional)
    assert reopen(symbol, question, reply, events)["content"] == reply


def test_annotating_question_overlap_never_leaks_an_unrepeated_value_or_hides_other_figures(symbol):
    text = "Audit volume was 18."
    key = report(symbol, text)
    question = "Compare 75400, 86100 and 93200. Confidential assumption 25177."
    body = "The volumes are 75400, 86100, 93200, 72, 83."
    reply, _, events = exchange(symbol, question, f"SOURCE {key} | SUPPORT | {text}\n{body}")
    note = reply.split(sources.NOTE_MARKER)[1].splitlines()[0]
    assert "25177" not in reply and "and 2 more" in note and "Interpretation unverified." in note
    for n in ("75400", "86100", "93200"):
        assert f"{n} (also in your question)" in note
    assert reopen(symbol, question, reply, events)["content"] == reply
