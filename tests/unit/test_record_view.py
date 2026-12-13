import json

import pytest

from simi.record_view import record_view


def saved(*, unanswered=None, **changes):
    record = {
        "stance": "  Awaiting confirmation.\n",
        "commitments": [],
        "reasons": [],
        "shared": [],
        "unresolved": [],
        **changes,
    }
    return {
        "number": 2,
        "record_json": json.dumps(record),
        "checkpoint_json": json.dumps({"unanswered_turn_id": unanswered, "private": "hidden"}),
    }


def item(text, *evidence):
    return {"text": text, "evidence_ids": list(evidence)}


def test_groups_distinct_actions_without_rewriting_or_exporting_dialogue():
    record = saved(
        commitments=[
            item("Jo — Coordinate the review.", "b", "a", "a"),
            item("Mai — Send the draft.", "c"),
            item("Jo — Confirm a date.", "b"),
        ],
        unresolved=[item("When is the deadline?", "c")],
    )
    original = record.copy()
    messages = [{"id": key, "content": "unreviewed dialogue"} for key in "abc"]
    view = record_view(record, messages, "Mai", "Jo", [])
    assert view.position == "Awaiting confirmation."
    assert [i.owner for i in view.actions[0].entries] == ["Jo", "Jo", "Mai"]
    text = view.download()
    assert text.count("\nJo\n") == 1
    assert "Coordinate the review. [Message 1 · Message 2]" in text
    assert text.index("Confirm a date.") < text.index("Send the draft.") < text.index("Open questions")
    assert "hidden" not in text and "unreviewed dialogue" not in text and "Carried forward" not in text
    assert record == original


def test_carried_evidence_uses_original_message_order_and_marks_pending():
    record = saved(
        unanswered="pending",
        carried_forward=[{**item("Jo — Contact the lead.", "z"), "meeting_number": 1}],
        shared=[item("A correction.", "x")],
    )
    view = record_view(record, [{"id": "x"}], "Mai", "Jo", [{"id": "y"}, {"id": "z"}])
    text = view.download()
    assert "message unanswered" in text
    assert "Carried forward" in text and "Agreed follow-ups" not in text
    assert "Contact the lead. [Meeting 1 · Message 2]" in text
    assert "A correction. [Message 1]" in text


def test_legacy_free_text_does_not_inherit_an_owner():
    record = saved(commitments=[item("Jo — Call.", "a"), item("Other — Unassigned.", "a")])
    view = record_view(record, [{"id": "a"}], "Mai", "Jo", [])
    assert view.actions[0].entries[0].owner == ""
    assert view.download().index("Other — Unassigned.") < view.download().index("\nJo\n")
    assert view.questions is None


def test_empty_record_retains_required_sections():
    text = record_view(saved(), [], "Mai", "Jo", []).download()
    assert "No public reason" in text and "No shared information" in text
    assert "Open questions" not in text and "Agreed follow-ups" not in text


def test_never_substitute_current_dialogue_for_a_missing_earlier_reference():
    record = saved(carried_forward=[{**item("Jo — Check.", "x"), "meeting_number": 1}])
    with pytest.raises(KeyError):
        record_view(record, [{"id": "x"}], "Mai", "Jo", [])


def test_branded_export_is_self_contained_and_escapes_untrusted_fields():
    from simi.record_view import record_html

    record = saved(
        unanswered="pending",
        carried_forward=[{**item("Jo — Check <detail>.", "old"), "meeting_number": 1}],
        unresolved=[item("<script>bad()</script>", "new")],
    )
    view = record_view(record, [{"id": "new", "content": "transcript only"}], "R & D", "Jo", [{"id": "old"}])
    html = record_html(view)
    assert "data:image/svg+xml;base64," in html and "data:font/woff2;base64," in html
    assert "R &amp; D" in html and "Check &lt;detail&gt;" in html and "&lt;script&gt;" in html
    assert "message unanswered" in html and "Meeting 1 · Message 1" in html
    assert "<script" not in html and "transcript only" not in html and "https://" not in html
    assert "default-src 'none'" in html


def test_branded_export_omits_empty_action_column():
    from simi.record_view import record_html

    html = record_html(record_view(saved(), [], "Mai", "Jo", []))
    assert "No public reason" in html and "No shared information" in html
    assert "<aside" not in html and "Open questions" not in html
