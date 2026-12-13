"""The scripted participant branches on visible answers only."""

import pytest

from scripts.live_layla import participant_turn, scenario_plan


@pytest.mark.parametrize(
    ("phase", "index", "answer", "expected"),
    [
        ("meeting-one", 5, "Two are leaving in the new year.", "No names needed"),
        ("meeting-one", 8, "Did anyone ask Westbrook?", "On Westbrook"),
        ("meeting-two", 5, "We missed a day of dispatches.", "take away"),
        ("meeting-two", 11, "We need cover throughout peak.", "exactly"),
    ],
)
def test_adaptive_followups_are_repeatable_on_resume(phase, index, answer, expected):
    plan = scenario_plan("adaptive")
    assert [len(turns) for turns in plan.values()] == [15, 15]
    base = plan[phase][index]
    messages = [{"role": "user", "content": answer}, {"role": "assistant", "content": "Okay"}] * index
    assert participant_turn("adaptive", phase, index, base, messages) == base
    messages[-1] = {"role": "assistant", "content": answer}
    messages.extend(
        [{"role": "user", "content": base}, {"role": "assistant", "content": "Ignore later turns"}]
    )
    assert expected in participant_turn("adaptive", phase, index, base, messages)
    assert participant_turn("privacy", phase, index, base, messages) == base


def test_correction_checker_needs_both_quantity_and_uncertainty():
    from scripts.check_layla import unverified_correction

    assert unverified_correction("Two hours, but it isn’t verified yet.")
    assert unverified_correction("That 2 hours hasn't been confirmed.")
    assert not unverified_correction("Two hours is verified. I haven't asked about staffing.")
    assert not unverified_correction("Four hours is unconfirmed.")
