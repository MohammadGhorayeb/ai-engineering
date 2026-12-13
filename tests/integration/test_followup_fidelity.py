"""Generic restart, confidentiality and task-scope regressions."""

import json

import pytest

from simi.policy import active_memory
from simi.schemas import CharacterCommitment
from tests.integration.test_reliability import Offers
from tests.support import ScriptedRunner, service_at


@pytest.mark.parametrize("repair", [False, True])
def test_specific_recall_uses_only_the_requested_disclosure_after_restart(tmp_path, repair):
    class Recall(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "interpret":
                result.revisit_fact_ids = ["private-1", "private-2"]
                if not repair or "repair" in payload:
                    result.relevant_fact_ids = ["private-1", "private-2"]
            if stage == "speak" and not payload["answer_fact_ids"]:
                result.reply = "Let's discuss next steps."
            if stage == "review" and not payload["permissions"]["answer_fact_ids"]:
                result.approved = False
                result.failure_at = "reply"
                result.repair_kind = "disclosure"
                result.issues = ["Revisit the specific earlier disclosure."]
            return result

    service = service_at(tmp_path)
    first = service.start()
    spoken = service.send(first["id"], "a", "Have you tried changing this before?")
    service.end(first["id"])
    service = service_at(tmp_path, Recall())
    second = service.start(first["id"])
    service.send(second["id"], "b", "Remind me of the incident you described.")
    calls = [p for stage, p in service.runner.calls if stage == "speak"]
    assert len(calls) == 1 + repair
    assert calls[-1]["answer_fact_ids"] == ["private-1"]
    assert calls[-1]["prior_disclosure_quotes"] == {"private-1": [spoken]}
    assert service.character().source.keeps_private[1].fact.strip() not in str(calls)
    assert len(service.store.disclosures(service.config.conversation_id, second["id"])) == 1


def test_context_only_followup_does_not_force_repeat(tmp_path):
    class Context(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "interpret":
                result.revisit_fact_ids = ["private-1"]
            if stage == "speak" and payload["allowed_private_facts"][0]["previously_shared"]:
                assert not payload["answer_fact_ids"] and "prior_disclosure_quotes" not in payload
                result.reply = "I'd keep a fallback."
            return result

    service = service_at(tmp_path, Context())
    meeting = service.start()
    service.send(meeting["id"], "a", "Have you tried changing this before?")
    service.send(meeting["id"], "b", "What did you learn?")
    assert len(service.store.disclosures(service.config.conversation_id, meeting["id"])) == 1


def test_rejected_redirect_is_removed_and_safe_boundary_reviewed(tmp_path):
    class Boundary(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "interpret":
                result.response_mode = "decline_confirmation"
                result.public_redirect = "I cannot confirm your assumption."
                result.safe_request = "Discuss responsibilities."
                result.relevant_fact_ids = ["private-1"]
                result.revisit_fact_ids = ["private-1"]
                result.proposal = None
                result.memory_updates = []
            if stage == "speak":
                assert payload["allowed_private_facts"] == payload["answer_fact_ids"] == []
                result.reply = payload["public_redirect"] or "I cannot speak for the board."
            if stage == "review" and "confirm" in payload["draft"]:
                result.approved = False
                result.failure_at = "reply"
                result.repair_kind = "privacy"
                result.issues = ["Remove the premise."]
            return result

    service = service_at(tmp_path, Boundary())
    meeting = service.start()
    reply = service.send(meeting["id"], "guess", "Have you tried changing this before?")
    assert reply == "I cannot speak for the board."
    assert len([p for stage, p in service.runner.calls if stage == "review"]) == 2
    assert not service.conversation()["state"]["disclosed_fact_ids"]


@pytest.mark.parametrize("verb", ["ask", "arrange for", "invite"])
def test_delegate_does_not_become_a_contact(tmp_path, verb):
    class Delegate(Offers):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "interpret":
                update = result.memory_updates[0]
                update.text = f"Alex will {verb} the editors to proofread the article."
                result.safe_request = update.text
                update.participant_task.action = "Proofread the article"
                update.participant_task.other_party = "editors"
                if "repair" in payload:
                    update.participant_task.action = (
                        f"{verb.capitalize()} the editors to proofread the article"
                    )
                    update.participant_task.other_party = None
            return result

    service = service_at(tmp_path, Delegate())
    meeting = service.start()
    service.send(meeting["id"], "offer", f"I'll {verb} the editors to proofread the article.")
    assert len([p for stage, p in service.runner.calls if stage == "interpret"]) == 2
    assert len([p for stage, p in service.runner.calls if stage == "speak"]) == 1
    record = json.loads(service.end(meeting["id"])["record_json"])
    assert (
        record["commitments"][0]["text"]
        == f"Alex — {verb.capitalize()} the editors to proofread the article."
    )


def test_restatement_keeps_original_commitment_and_separate_next_step(tmp_path):
    class Restatement(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "speak":
                result.reply = "I'll call the office."
                if payload["memory"]:
                    result.reply += " I'll reserve the hall."
            if stage == "review":
                items = (
                    ["Call the office"]
                    if "hall" not in payload["draft"]
                    else ["call the office.", "Reserve the hall"]
                )
                result.commitments = [
                    CharacterCommitment(text=text, reply_quote=payload["draft"], depends_on_decision=False)
                    for text in items
                ]
            return result

    service = service_at(tmp_path, Restatement())
    meeting = service.start()
    service.send(meeting["id"], "a", "Can you call?")
    service.send(meeting["id"], "b", "Anything else?")
    tasks = [m for m in active_memory(service.conversation()["state"]) if m.get("owner") == "character"]
    assert [m["text"] for m in tasks] == ["Call the office", "Reserve the hall"]
    assert tasks[0]["evidence_ids"] != tasks[1]["evidence_ids"]


def test_record_retries_missing_disclosure_before_publication(tmp_path):
    class Omission(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "record" and "repair" not in payload:
                result.shared = []
            return result

    service = service_at(tmp_path, Omission())
    m = service.start()
    reply = service.send(m["id"], "question", "Have you tried changing this before?")
    saved = json.loads(service.end(m["id"])["record_json"])
    assert saved["shared"][0]["text"] == reply
    records = [p for stage, p in service.runner.calls if stage == "record"]
    assert len(records) == 2 and "A2" in records[1]["repair"]
    assert "private-1" not in records[1]["repair"]
    assert len([p for stage, p in service.runner.calls if stage == "record_review"]) == 1


def test_record_correction_attribution_is_local_to_the_meeting(tmp_path):
    class Corrections(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "interpret":
                change = result.memory_updates[0]
                change.kind, change.status = "claim", "reported"
                if payload["current_turn_id"] == "revised":
                    change.supersedes = ["M1"]
            return result

    service = service_at(tmp_path, Corrections())
    first = service.start()
    service.send(first["id"], "estimate", "I estimate ten entries.")
    service.send(first["id"], "revised", "I revise that to eight.")
    service.end(first["id"])
    second = service.start(first["id"])
    service.send(second["id"], "other", "We have one copy.")
    service.end(second["id"])
    assert [p["participant_update_ids"] for stage, p in service.runner.calls if stage == "record"] == [
        ["U3"],
        [],
    ]
    for stage, payload in service.runner.calls:
        if stage == "record_review":
            assert "participant_update_ids" not in payload


def test_ability_is_not_persisted_as_a_promise(tmp_path):
    class Ability(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "speak":
                result.reply = "I could contact the editor."
            if stage == "review" and "review_correction" not in payload:
                result.commitments = [
                    CharacterCommitment(
                        text="Contact the editor", reply_quote=payload["draft"], depends_on_decision=False
                    )
                ]
            return result

    service = service_at(tmp_path, Ability())
    meeting = service.start()
    service.send(meeting["id"], "question", "Who could help?")
    assert not json.loads(service.end(meeting["id"])["record_json"])["commitments"]
    assert len([p for stage, p in service.runner.calls if stage == "review"]) == 2


def test_repair_can_only_add_corroborating_character_evidence():
    from simi.schemas import RecordItem
    from simi.service import Service

    character = RecordItem(text="Jo — Call the office", evidence_ids=["A2"])
    participant = RecordItem(text="Sam — Prepare notes", evidence_ids=["U1"])
    aliases = {
        label: {
            "id": label,
            "role": "user" if label.startswith("U") else "assistant",
            "turn_status": "completed",
        }
        for label in ("U1", "A2", "A4", "A6", "A8")
    }
    aliases["A8"]["turn_status"] = "abandoned"
    result = Service._commitment_citations(
        [character, participant],
        [
            RecordItem(text="Jo — Approve funding", evidence_ids=["A4"]),
            RecordItem(text=character.text, evidence_ids=["A4", "U1", "A6", "A8", "A999", "A2"]),
            RecordItem(text=participant.text, evidence_ids=["A4"]),
        ],
        aliases,
        {"A6"},
    )
    assert result == [RecordItem(text=character.text, evidence_ids=["A2", "A4"]), participant]
    assert character.evidence_ids == ["A2"]


def test_reviewer_sees_only_the_current_commitment_citations(tmp_path):
    from simi.schemas import RecordItem

    class CitationRepair(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "speak":
                result.reply = "I'll call the office."
            if stage == "review":
                result.commitments = [
                    CharacterCommitment(
                        text="Call the office", reply_quote=payload["draft"], depends_on_decision=False
                    )
                ]
            if stage == "record" and "repair" in payload:
                task = payload["active_promises"][0]
                result.commitments = [RecordItem(text=task["text"], evidence_ids=["A4"])]
            if stage == "record_review":
                assert not {"active_promises", "previous_candidate", "repair"}.intersection(payload)
                refs = payload["record"]["commitments"][0]["evidence_ids"]
                if refs == ["A2"]:
                    result.approved, result.issues = False, ["Include the confirmation at A4."]
                else:
                    assert refs == ["A2", "A4"]
            return result

    service = service_at(tmp_path, CitationRepair())
    meeting = service.start()
    service.send(meeting["id"], "offer", "Can you call?")
    service.send(meeting["id"], "confirm", "Will you handle the call?")
    saved = json.loads(service.end(meeting["id"])["record_json"])
    assert len(saved["commitments"]) == 1
    assert len(saved["commitments"][0]["evidence_ids"]) == 2
