"""The saved source receipt must survive the real bounded desk projection."""
from datetime import datetime

import pytest

from app.ai.copilot_tools import _saved_item
from app.engine.copilot_quotes import _changed_reference, fingerprint


def test_dated_receipt_agrees_on_save_but_detects_a_subsequent_time_edit():
    record = dict(id="reference", source="research_job", title="Intake", status="open",
                  created_at="2027-06-02T08:15:00Z", updated_at="2027-06-02T10:00:00Z",
                  conclusion=None, revision=2, message_count=0, findings={
                      "summary": "The primary count is outstanding.", "evidence_at": "2027-06-02T07:50:00Z",
                      "citations": [{"url": "https://example.org/intake", "published_at": "2027-06-02T08:12:00Z"}]})
    compact = _saved_item(record, desk=True)
    assert compact["evidence_at"] == record["findings"]["evidence_at"]
    assert fingerprint(compact) == fingerprint(record)
    record["findings"]["evidence_at"] = "2027-06-02T07:51:00Z"
    assert fingerprint(compact) != fingerprint(record)


OLD = "- “K-21 received 17 devices.” https://example.org/r1"
NEW = "K-21 received 14 devices."
CITE = dict(url="https://example.org/r2", publisher="Lab", published_at="2027-06-25T08:12:00Z")


@pytest.mark.parametrize("text,override,code", [
    (NEW, {}, "K-21"),
    ("K-21 received 17 devices.", {}, None),
    ("Updated K-21 received 17 devices. Release R-24.", {}, None),
    ("K-12 received 14 devices.", {}, None),
    ("K-21 received 17 devices. B-45 received 14 devices.", {}, None),
    ("K-21 received 17 devices in 3 shipments.", {}, None),
    ("K-21 received 14 packages.", {}, None),
    ("K-21 received 17 devices. Published 14 hours ago.", {}, None),
    (NEW, {"publisher": None}, None),
    (NEW, {"published_at": "2027-06-25"}, None),
    (NEW, {"published_at": "2027-06-26T14:50:00Z"}, None),
    (NEW, {"url": "https://user@example.org/a"}, None),
    (NEW, {"url": "javascript:untrusted"}, None),
])
def test_simulated_signal_requires_a_changed_cited_figure(text, override, code):
    value = {"findings": {"summary": text, "citations": [{**CITE, **override}]}}
    assert _changed_reference(OLD, value, datetime(2027, 6, 25, 10, 0)) == code


def test_first_inquiry_teaches_the_desk_to_confirm_or_challenge():
    from app.ai import copilot_prompt
    desk = copilot_prompt.PROMPTS[copilot_prompt.DESK]
    assert "primary record" in desk and "reprint" in desk and "explicit corrections" in desk
    assert "when the premise holds" in desk and "name the missing check" in desk
    assert any(t["name"] == "get_saved_research" for t in copilot_prompt.TOOLS[copilot_prompt.DESK])


def test_a_dated_first_count_and_signed_revision_are_distinct_developments():
    def change(old, new):
        value = {"findings": {"summary": new, "citations": [CITE]}}
        return _changed_reference("- “" + old + "” https://example.org/r1", value, datetime(2027, 6, 25, 10, 0))
    assignment = "Lab handles K-21. The June 23 signed register is outstanding."
    first = "K-21 had 23 acceptances out of 24 units by 09:00."
    amended = "Correction to K-21. At 09:00 the final count was 19 acceptances out of 24. Four went to K-12."
    assert change(assignment, first) == "K-21"
    assert change(first, amended) == "K-21"
    assert change(first, amended.replace("of 24", "of 36")) is None
    assert change(first, "K-21. N-11 had 9 acceptances of 24.") is None
    assert change(first, first + " K-21 repeated a later count of 22 acceptances out of 24.") is None


@pytest.mark.parametrize("text,flag", [
    ("K-21 received 14 devices out of 20.", "K-21"),
    ("K-21 rejected 14 devices out of 20.", None),
    ("K-21 may receive 14 devices out of 20.", None),
    ("K-21 received 14 devices out of 20 in Q2.", None),
    ("In Q2, K-21 received 14 devices out of 20.", None),
    ("K-21 received 14 devices out of 20, provisionally.", None),
    ("K-21 received 14 devices out of 20. The result is provisional.", None),
    ("K-21 received 14 devices out of 21.", None),
    ("K-21 received 14 devices out of 20 cases.", None),
])
def test_simulated_denominator_does_not_hide_changed_scope_or_predicate(text, flag):
    value = {"findings": {"summary": text, "citations": [CITE]}}
    base = "- “K-21 received 17 devices out of 20.” https://example.org/r1"
    assert _changed_reference(base, value, datetime(2027, 6, 25, 10, 0)) == flag
