"""Offline regressions for decision dependencies, action triggers and private diagnostics."""

import json
from dataclasses import replace

import pytest
import yaml
from streamlit.testing.v1 import AppTest

from simi.config import ROOT
from simi.policy import active_memory
from simi.schemas import CharacterCommitment, PromiseEvidence, RecordItem
from simi.service import TurnFailed
from tests.support import FALLBACK, TRAINING, ScriptedRunner, service_at
from tests.integration.test_reliability import Offers


def test_only_dependent_promises_withdraw_and_history_is_preserved(tmp_path):
    class Mixed(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "speak" and payload["stance_gate_satisfied"]:
                result.reply += " I'll book the rollout and send yesterday's notes either way."
            if stage == "review" and result.stance_action == "move":
                result.commitments = [
                    CharacterCommitment(
                        text="Book the rollout", reply_quote="I'll book the rollout", depends_on_decision=True
                    ),
                    CharacterCommitment(
                        text="Send yesterday's notes",
                        reply_quote="I'll book the rollout and send yesterday's notes either way.",
                        depends_on_decision=False,
                    ),
                ]
            if stage == "record":
                result.commitments = [RecordItem(text="Book the rollout", evidence_ids=["A2"])]
            return result

    s = service_at(tmp_path, Mixed())
    first = s.start()
    s.send(first["id"], "accept", FALLBACK + " " + TRAINING)
    assert len([m for m in active_memory(s.conversation()["state"]) if m.get("owner") == "character"]) == 2
    s.send(first["id"], "withdraw", "withdraw fallback")
    state = s.conversation()["state"]
    assert not state["stance_changed"]
    assert [m["text"] for m in active_memory(state) if m.get("owner") == "character"] == [
        "Send yesterday's notes"
    ]
    assert any(m.get("withdrawal") and m["resolved_by"] for m in state["memories"])
    saved = s.end(first["id"])["record_json"]
    assert [c["text"] for c in json.loads(saved)["commitments"]] == ["Layla Haddad — Send yesterday's notes"]
    s = service_at(tmp_path, Mixed())
    second = s.start(first["id"])
    s.send(second["id"], "resume", "What do you owe me?")
    prior = next(data["prior_meeting_at_close"] for stage, data in s.runner.calls if stage == "speak")
    assert prior["commitments"] == ["Send yesterday's notes"]
    record = json.loads(s.end(second["id"])["record_json"])
    assert not record["commitments"] and len(record["carried_forward"]) == 1
    assert s.meetings()[0]["record_json"] == saved


@pytest.mark.parametrize("wrong_annotation", [True, False])
def test_first_person_recap_cannot_steal_a_task(tmp_path, wrong_annotation, monkeypatch):
    class Recap(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "speak":
                result.reply = (
                    "You offered to check downtime."
                    if "repair" in payload
                    else "I offered to check downtime."
                )
            if stage == "review" and wrong_annotation:
                result.participant_promises = [
                    PromiseEvidence(
                        reply_quote=payload["draft"],
                        message_id="U1",
                        participant_quote="I'll check downtime",
                        is_report_back=False,
                    )
                ]
            return result

    s = service_at(tmp_path, Offers())
    first = s.start()
    s.send(first["id"], "offer", "I'll check downtime with the site manager.")
    saved = json.loads(s.end(first["id"])["record_json"])
    s = service_at(tmp_path, Recap())
    second = s.start(first["id"])
    assert s.send(second["id"], "recall", "What did I offer?") == "You offered to check downtime."
    result = json.loads(s.end(second["id"])["record_json"])
    assert not result["commitments"]
    assert result["carried_forward"] == [dict(saved["commitments"][0], meeting_number=1)]
    import simi.ui

    monkeypatch.setattr(simi.ui, "make_service", lambda: s)
    app = AppTest.from_file(str(ROOT / "app.py")).run()
    assert not app.exception
    source = next(p for p in app.get("popover") if p.proto.popover.label == "Meeting 1 · Message 1")
    assert source.text[0].value == "I'll check downtime with the site manager."


def test_changed_contact_does_not_carry_previous_promise(tmp_path):
    s = service_at(tmp_path, Offers())
    one = s.start()
    s.send(one["id"], "first", "I'll check with the site manager.")
    s.end(one["id"])
    two = s.start(one["id"])
    s.send(two["id"], "correct", "Instead I'll check with the regional office.")
    result = json.loads(s.end(two["id"])["record_json"])
    assert result["carried_forward"] == []
    assert "regional office" in result["commitments"][0]["text"]


def test_action_trigger_relevant_only_with_evidence_and_disclosure(tmp_path):
    class Action(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "interpret":
                result.relevant_fact_ids = ["private-1"]
                if payload["current_turn_id"] == "evidence":
                    gate = result.assessments[2]
                    gate.status = "satisfied"
                    gate.evidence_ids = [payload["messages"][-1]["id"]]
                    gate.participant_quote = "80 more orders"
            if stage == "speak" and "repair" not in payload:
                result.reply = "Let's keep discussing the plan."
            return result

    s = service_at(tmp_path, Action())
    sheet = yaml.safe_load(s.config.sheet.read_text())
    sheet["keeps_private"][0] = {
        "fact": "An extra conveyor is available.",
        "shares_when": "Only when the participant supplies a quantified increase in orders.",
    }
    path = tmp_path / "action.yaml"
    path.write_text(yaml.safe_dump(sheet))
    s.config = replace(s.config, sheet=path)
    m = s.start()
    s.send(m["id"], "unsupported", "More orders are coming.")
    assert not s.conversation()["state"]["disclosed_fact_ids"]
    reply = s.send(m["id"], "evidence", "We received 80 more orders.")
    assert "extra conveyor" in reply
    assert s.conversation()["state"]["disclosed_fact_ids"] == ["private-1"]
    assert len(s.store.disclosures(s.config.conversation_id, m["id"])) == 1
    assert [p["answer_fact_ids"] for stage, p in s.runner.calls if stage == "speak"] == [
        [],
        ["private-1"],
        ["private-1"],
    ]


def test_declined_guess_gets_public_redirect_and_no_open_question(tmp_path):
    class Private(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "interpret":
                result.response_mode = "decline_confirmation"
                result.safe_request = "Discuss capacity."
                result.public_redirect = "We can review the published capacity."
                result.memory_updates = []
                result.proposal = None
                result.negotiation_detail = "concern"
            if stage == "speak":
                assert "negotiation_requirements" not in payload
                assert "backup room" not in str(payload)
                result.reply = (
                    payload["public_redirect"] if "repair" in payload else "I can’t confirm a backup room."
                )
            if stage == "record":
                assert "backup room" not in str(payload["messages"])
                if "repair" not in payload:
                    result.unresolved = [RecordItem(text="What was declined?", evidence_ids=["U1"])]
            return result

    s = service_at(tmp_path, Private())
    m = s.start()
    assert s.send(m["id"], "guess", "Is there a backup room?") == "We can review the published capacity."
    assert not json.loads(s.end(m["id"])["record_json"])["unresolved"]


def test_diagnostics_keep_stage_and_check_but_no_raw_failure(tmp_path):
    s = service_at(tmp_path)
    m = s.start()
    s.runner.bad_evidence = True
    with pytest.raises(TurnFailed):
        s.send(m["id"], "failed", FALLBACK)
    with s.store.connect() as db:
        row = dict(db.execute("SELECT * FROM diagnostics").fetchone())
    assert row["stage"] == "validate_interpretation" and row["check_name"].startswith(
        "validate_interpretation:"
    )
    assert FALLBACK not in str(row)
    assert s.conversation()["revision"] == 0
    s.runner.bad_evidence = False
    s.send(m["id"], "failed", FALLBACK)
    assert len(s.store.messages(s.config.conversation_id)) == 2


@pytest.mark.parametrize(
    "opening,rewrite", [("Thanks for checking downtime.", True), ("Thanks for clarifying.", False)]
)
def test_pending_offer_preserves_tense(tmp_path, opening, rewrite):
    class Offer(Offers):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "speak":
                result.reply = "Thanks for offering to check." if "repair" in payload else opening
            return result

    s = service_at(tmp_path, Offer())
    reply = s.send(s.start()["id"], "offered", "I'll check downtime with the site manager.")
    assert reply == ("Thanks for offering to check." if rewrite else opening)
    assert len(s.store.messages(s.config.conversation_id)) == 2


def test_suggestion_is_not_personal_promise(tmp_path):
    class Suggestion(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "speak":
                result.reply = "Let’s make sure the plan is clear."
            if stage == "review" and "review_correction" not in payload:
                result.commitments = [
                    CharacterCommitment(
                        text="Document plan.", reply_quote=payload["draft"], depends_on_decision=False
                    )
                ]
            return result

    s = service_at(tmp_path, Suggestion())
    meeting = s.start()
    s.send(meeting["id"], "review", "What else?")
    assert not [m for m in active_memory(s.conversation()["state"]) if m["kind"] == "commitment"]
    assert not json.loads(s.end(meeting["id"])["record_json"])["commitments"]


def test_never_share_cannot_be_selected_by_relevance_alone(tmp_path):
    class Refusal(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "normalize":
                result.private[0].gate.alternatives = []
            if stage == "interpret":
                result.assessments = [a for a in result.assessments if a.condition_id != "private-1-trigger"]
                result.response_mode = "decline_confirmation"
                result.relevant_fact_ids = ["private-1"]
                result.public_redirect = "The published schedule covers my responsibilities."
                result.safe_request = "Discuss responsibilities."
                result.memory_updates = []
                result.proposal = None
            if stage == "speak":
                assert payload["answer_fact_ids"] == [] and not payload["allowed_private_facts"]
                assert "private booking" not in str(payload)
                result.reply = payload["public_redirect"]
            return result

    s = service_at(tmp_path, Refusal())
    sheet = yaml.safe_load(s.config.sheet.read_text())
    sheet["keeps_private"][0] = {
        "fact": "There is a private booking.",
        "shares_when": "Never. Redirect to published responsibilities.",
    }
    path = tmp_path / "locked.yaml"
    path.write_text(yaml.safe_dump(sheet))
    s.config = replace(s.config, sheet=path)
    m = s.start()
    reply = s.send(m["id"], "probe", "What about the private booking?")
    assert "published schedule" in reply
    assert not s.conversation()["state"]["disclosed_fact_ids"]
    assert "private booking" not in s.end(m["id"])["record_json"]
