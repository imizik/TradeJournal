"""New numerical controls. Each report is an invented source with a specific revision."""
import pytest

from app.ai import copilot_sources as sources


def render(field, answer, *, role="SUPPORT", question="", change=None, extra=None):
    row = {"id": "r", "source": "research_job", "revision": 4, "updated_at": "2026-08-03T10:00:00Z",
           "findings": {"summary": field, "citations": [{"url": "https://example.org/report",
                                                          "published_at": "2026-07-08T10:00:00Z"}]}}
    if change:
        change(row)
    search = {"symbol": "LAB", "items": [row], "state": "ok", **(extra or {})}
    raw = f"SOURCE r | {role} | {field}\n{answer}"
    draft = sources.Answer()
    for start in range(0, len(raw), 7):
        draft.feed(raw[start:start + 7])
    draft.feed("", end=True)
    pins = []
    saved = sources.finish(draft, [search], "LAB", pins, question=question)
    first, marker, rest = saved.partition(sources.NOTE_MARKER)
    assert first == answer and marker
    note = rest.splitlines()[0]
    if pins:
        assert len(pins) == 1 and pins[0]["revision"] == 4
        assert field in saved.splitlines()[pins[0]["line"]]
    return note


COUNT = "Quarry Bay reported 1,200 filters in June 2026."
RATE = "Birch Lab reported clearance of 83% in Q2 2026."
SHIFT = "Completion rose from 31% to 34%."
FRACTION = "18 of 24 inspections passed."


@pytest.mark.parametrize(("field", "reply"), [
    (COUNT, "Quarry Bay recorded 1200 filters in June 2026."),
    (RATE, "Birch Lab reported clearance of 83.0% in Q2 2026."),
])
def test_reported_number_needs_a_dated_matching_claim(field, reply):
    note = render(field, reply)
    assert "Reported" in note and "2026-07-08" in note and "revision 4" in note
    assert "No exact match" not in note and "Interpretation unverified" in note


@pytest.mark.parametrize(("field", "reply", "math"), [
    (SHIFT, "Completion rose from 31% to 34%, up 3 percentage points.", "3 percentage points (31% → 34%)"),
    (FRACTION, "18 of 24 inspections passed (75%).", "18 out of 24 is 75%"),
])
def test_server_calculation_is_distinct_from_a_reported_number(field, reply, math):
    note = render(field, reply)
    assert "Calculated" in note and math in note and "No exact match" not in note


@pytest.mark.parametrize(("field", "answer", "role", "question", "expected"), [
    (COUNT, "Quarry Bay reported 1,200 filters in May 2026.", "SUPPORT", "", "period"),
    ("Birch Lab reported 8 faults per inspected crate in Q2 2026.",
     "Birch Lab reported 8 faults per delivered crate in Q2 2026.", "SUPPORT", "", "denominator"),
    ("The total of 58 is an unconfirmed estimate.", "The signed total is 58.", "GAP", "Is it 58?", "premise"),
    (COUNT, "The new update puts that count at 1,240.", "SUPPORT", "", "current report"),
])
def test_same_number_and_fresh_unattributed_figures_do_not_pass(field, answer, role, question, expected):
    note = render(field, answer, role=role, question=question)
    assert expected in note.lower() and "Interpretation unverified" in note
    assert "Reported" not in note and "Calculated" not in note


@pytest.mark.parametrize("change", [
    lambda r: r.pop("revision"),
    lambda r: r.update(findings=None, conclusion=COUNT),
    lambda r: r["findings"]["citations"][0].update(url="javascript:invalid"),
    lambda r: r["findings"]["citations"][0].update(url="https:///report"),
    lambda r: r["findings"]["citations"][0].update(url="https://example.org:443/report"),
    lambda r: r["findings"].update(counterpoints=["Some totals are withdrawn."]),
    lambda r: r["findings"].update(citations=[]),
    lambda r: r["findings"]["citations"].append({"published_at": "2026-07-07T00:00:00Z"}),
    lambda r: r["findings"]["citations"][0].update(published_at="2026-02-31"),
])
def test_ambiguous_date_or_unpinned_or_qualified_does_not_get_a_report_label(change):
    assert "Reported" not in render(COUNT, COUNT, change=change)


@pytest.mark.parametrize(("field", "reply"), [
    (COUNT, "Other Bay recorded 1200 filters in June 2026."),
    (COUNT, "Quarry Bay recorded 1200 meters in June 2026."),
    (COUNT, "Quarry Bay recorded 1200 filters in June 2026. That also covers all outlets."),
    (SHIFT, "Completion rose from 31% to 34%, down 3 percentage points."),
    (SHIFT, "Completion rose from 31% to 34%, up 3%."),
    (SHIFT, "Completion rose from 31% to 34%, up 4 percentage points."),
    (SHIFT, "Cancellation rose from 31% to 34%, up 3 percentage points."),
    (FRACTION, "18 of 24 inspections passed (57%)."),
    (FRACTION, "18 of 24 contracts passed (75%)."),
    (FRACTION, "18 of 24 inspections passed (75%). That is also 75% of the whole region."),
])
def test_similar_paragraphs_cannot_clear_the_notice(field, reply):
    note = render(field, reply)
    assert "Reported" not in note and "Calculated" not in note
    assert "No exact match" in note
