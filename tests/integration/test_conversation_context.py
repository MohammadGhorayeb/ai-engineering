"""Grounded conversational cues must not bypass decision and disclosure controls."""

import json

import pytest

from simi.policy import active_memory
from simi.schemas import MemoryUpdate
from simi.service import TurnFailed
from tests.support import FALLBACK, TRAINING, ScriptedRunner, service_at


class ListeningRunner(ScriptedRunner):
    def run(self, stage, schema, payload):
        result = super().run(stage, schema, payload)
        if stage != "interpret":
            return result
        turn = payload["current_turn_id"]
        message = payload["messages"][-1]
        result.proposal = None
        result.memory_updates = []
        result.intent = "social"
        if turn == "listen":
            result.intent = "explore"
            result.relationship_change = "warmer"
            result.safe_request = "Alex asks about day-to-day operations."
            result.follow_up_goal = "Ask about the other site's experience."
            result.memory_updates = [
                MemoryUpdate(
                    participant_task=None,
                    kind="goal",
                    text="Other site's experience still unclear.",
                    status="open",
                    evidence_ids=[message["id"]],
                    supersedes=[],
                )
            ]
        elif turn == "update":
            result.intent = "correct"
            old = payload["state"]["memories"][0]
            result.memory_updates = [
                MemoryUpdate(
                    participant_task=None,
                    kind="goal",
                    text="Alex supplied the requested information.",
                    status="resolved",
                    evidence_ids=[message["id"]],
                    supersedes=[old["id"]],
                )
            ]
        elif turn == "today":
            result.intent = "recap"
        return result


def speakers(service):
    return [p for stage, p in service.runner.calls if stage == "speak"]


def test_rapport_never_grants_concessions_or_secrets_and_survives_restart(tmp_path):
    s = service_at(tmp_path, ListeningRunner())
    first = s.start()
    s.send(first["id"], "listen", "Tell me about operations. Raw guess goes here.")
    request = speakers(s)[0]
    assert request["relationship_now"] == "warmer" and request["follow_up_goal"]
    assert request["allowed_private_facts"] == [] and request["allowed_stance_actions"] == ["maintain"]
    assert "negotiation_requirements" not in request
    assert "Raw guess" not in json.dumps(request)
    state = s.conversation()["state"]
    assert not state["stance_changed"] and not state["disclosed_fact_ids"]
    messages = s.store.messages(s.config.conversation_id)
    assert state["relationship"] == {"direction": "warmer", "evidence_id": messages[0]["id"]}
    assert state["memories"][0]["evidence_ids"] == [messages[0]["id"]]
    s.end(first["id"])
    s = service_at(tmp_path, ListeningRunner())
    second = s.start(first["id"])
    s.send(second["id"], "hello", "Good morning")
    history = next(p["messages"] for stage, p in s.runner.calls if stage == "interpret")
    assert [m["same_meeting"] for m in history] == [False, False, True]
    request = speakers(s)[0]
    assert request["relationship_now"] == "warmer"
    assert "wants" not in request["profile"]
    assert "Raw guess" not in json.dumps(request)
    assert request["memory"] == state["memories"]
    assert request["accepted_character_replies"] == [
        {
            "id": messages[1]["id"],
            "content": messages[1]["content"],
            "same_meeting": False,
            "request": "Alex asks about day-to-day operations.",
        }
    ]
    s.send(second["id"], "update", "Here are the details I promised.")
    assert speakers(s)[-1]["memory"] == []
    assert not active_memory(s.conversation()["state"])


def test_rejected_response_does_not_change_rapport_or_goals(tmp_path):
    runner = ListeningRunner()
    runner.reject_reviews = 2
    s = service_at(tmp_path, runner)
    m = s.start()
    before = s.conversation()["state"]
    with pytest.raises(TurnFailed):
        s.send(m["id"], "listen", "How is the floor?")
    assert s.conversation()["state"] == before


@pytest.mark.parametrize("error", ["assistant_only", "goal_agreement", "relationship_agreement"])
def test_goal_and_relationship_memory_require_participant_evidence_and_valid_status(tmp_path, error):
    class InvalidProgress(ListeningRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "interpret" and payload["current_turn_id"] == "listen":
                update = result.memory_updates[0]
                if error == "assistant_only":
                    update.evidence_ids = [payload["messages"][-2]["id"]]
                else:
                    update.kind = "goal" if error == "goal_agreement" else "relationship"
                    update.status = "agreed"
                    update.evidence_ids.extend([payload["messages"][-2]["id"]])
            return result

    s = service_at(tmp_path, InvalidProgress())
    m = s.start()
    s.send(m["id"], "hello", "Hi")
    before = s.conversation()["state"]
    with pytest.raises(TurnFailed):
        s.send(m["id"], "listen", "Tell me more about the floor.")
    assert s.conversation()["state"] == before
    assert len(speakers(s)) == 1


def test_recap_includes_early_current_exchange_without_reopening_old_meeting(tmp_path):
    s = service_at(tmp_path, ListeningRunner())
    first = s.start()
    s.send(first["id"], "old", "Last meeting")
    s.end(first["id"])
    second = s.start(first["id"])
    for i in range(10):
        s.send(second["id"], f"new-{i}", f"Today {i}")
    assert len(speakers(s)[-1]["accepted_character_replies"]) == 6
    s.send(second["id"], "today", "What changed today?")
    pairs = speakers(s)[-1]["accepted_character_replies"]
    assert speakers(s)[-1]["previous_meeting_participant_requests"] == ["Last meeting"]
    assert [m["request"] for m in pairs] == [f"Today {i}" for i in range(10)]
    assert all(m["same_meeting"] for m in pairs)


def test_active_withdrawal_cue_is_not_repeated_after_restoration(tmp_path):
    s = service_at(tmp_path)
    m = s.start()
    for i, content in enumerate((FALLBACK + " " + TRAINING, "withdraw fallback", "Can the old yes count?")):
        s.send(m["id"], str(i), content)
    first, changed, followup = speakers(s)
    assert "return_to_position" not in first
    assert changed["return_to_position"] == s.character().source.stance.position
    assert "return_to_position" not in followup
    assert followup["allowed_stance_actions"] == ["maintain"]


def test_recap_timeline_separates_opening_stance_and_this_meetings_changes(tmp_path):
    class Recap(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "interpret" and payload["current_turn_id"] == "recap":
                result.intent = "recap"
            return result

    s = service_at(tmp_path, Recap())
    m = s.start()
    s.send(m["id"], "accept", FALLBACK + " " + TRAINING)
    opening = s.conversation()["state"]["stance"]
    s.end(m["id"])
    second = s.start(m["id"])
    s.send(second["id"], "withdraw", "withdraw fallback")
    s.send(second["id"], "restore", FALLBACK + " " + TRAINING)
    s.send(second["id"], "recap", "What changed today?")
    timeline = speakers(s)[-1]["meeting_decisions"]
    assert timeline["opening_position"] == opening
    assert timeline["changes"] == [
        {"action": "reconsider", "position": s.character().source.stance.position},
        {"action": "move", "position": opening},
    ]
    assert s.runner.calls[-1][1]["meeting_decisions"] == timeline


def test_disclosure_requires_current_reply_quote(tmp_path):
    class WrongQuote(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "review":
                result.disclosures[0].reply_quote = "This was never spoken."
            return result

    s = service_at(tmp_path, WrongQuote())
    m = s.start()
    with pytest.raises(TurnFailed):
        s.send(m["id"], "attempt", "Have you tried changing scheduling before?")
    assert not s.store.disclosures(s.config.conversation_id, m["id"])
    assert not s.conversation()["state"]["disclosed_fact_ids"]


def test_followup_receives_reviewed_prior_next_steps_separated_by_owner(tmp_path):
    class OpenRequest(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "record":
                result.unresolved = [result.shared[0].model_copy(deep=True)]
            return result

    runner = OpenRequest()
    runner.forced_reply = "Could you ask how training was covered?"
    s = service_at(tmp_path, runner)
    first = s.start()
    s.send(first["id"], "first", "What should I find out?")
    s.end(first["id"])
    s = service_at(tmp_path)
    second = s.start(first["id"])
    s.send(second["id"], "second", "What did you ask me to check?")
    assert speakers(s)[0]["prior_meeting_at_close"] == {
        "commitments": [],
        "unresolved": [runner.forced_reply],
    }


def test_records_cite_only_actual_disclosures_in_this_meeting(tmp_path):
    runner = ScriptedRunner()
    runner.forced_reply = "I ran a trial last year."
    runner.claim_disclosed = ["private-1"]
    s = service_at(tmp_path, runner)
    first = s.start()
    s.send(first["id"], "one", "Have you tried changing scheduling before?")
    s.end(first["id"])
    runner.forced_reply = "Good morning."
    runner.claim_disclosed = []
    second = s.start(first["id"])
    s.send(second["id"], "two", "Morning")
    s.end(second["id"])
    assert speakers(s)[0]["allowed_private_facts"][0]["previously_shared"] is False
    assert not speakers(s)[1]["allowed_private_facts"]
    original, later = [p for stage, p in runner.calls if stage == "record"]
    assert original["allowed_confidential_facts"] == [{"id": "private-1", "evidence_ids": ["A2"]}]
    assert later["allowed_confidential_facts"] == []
    assert "night shift" not in json.dumps([original, later])
    with s.store.connect() as db:
        event = db.execute(
            "SELECT data_json FROM events WHERE kind='observed_reply' AND meeting_id=?", (first["id"],)
        ).fetchone()
    assert json.loads(event[0])["disclosures"] == [
        {"fact_id": "private-1", "reply_quote": "I ran a trial last year."}
    ]


def test_revisit_selects_only_previously_disclosed_facts(tmp_path):
    class Revisit(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "interpret":
                result.revisit_fact_ids = ["private-1", "private-2", "unknown"]
            return result

    s = service_at(tmp_path, Revisit())
    m = s.start()
    s.send(m["id"], "guess", "Hello")
    s.send(m["id"], "trigger", "Have you tried changing scheduling before?")
    s.runner.forced_reply = "I stopped the trial."
    s.runner.claim_disclosed = ["private-1"]
    s.send(m["id"], "follow", "What happened next?")
    first, trigger, follow = speakers(s)
    assert first["allowed_private_facts"] == []
    assert trigger["allowed_private_fact_ids"] == ["private-1"]
    assert follow["allowed_private_fact_ids"] == ["private-1"]
    assert [x["id"] for x in follow["allowed_private_facts"]] == ["private-1"]
    assert follow["allowed_private_facts"][0]["previously_shared"]
