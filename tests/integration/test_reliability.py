"""Regression coverage for evidence binding, attribution, and bounded repair."""

import json

import pytest

from simi.schemas import ParticipantTask
from simi.service import REPAIR_GUIDANCE, TurnFailed
from tests.support import ScriptedRunner, service_at


class Offers(ScriptedRunner):
    def run(self, stage, schema, payload):
        result = super().run(stage, schema, payload)
        if stage != "interpret":
            return result
        result.safe_request = "The participant volunteers to check downtime."
        result.proposal = None
        msg = payload["messages"][-1]
        update = result.memory_updates[0]
        update.kind = "commitment"
        update.status = "reported"
        update.text = "Alex offered to check downtime."
        update.participant_task = ParticipantTask(
            action="Check downtime",
            other_party="site manager",
            offer_quote=msg["content"],
            report_back_quote=None,
        )
        if payload["current_turn_id"] == "correct":
            update.supersedes = [payload["state"]["memories"][0]["id"]]
            update.participant_task.other_party = "regional office"
        return result


def test_offers_bound_to_actor_and_original_message_after_restart(tmp_path):
    service = service_at(tmp_path, Offers())
    first = service.start()
    service.send(first["id"], "offer", "I'll check downtime with the site manager.")
    service.end(first["id"])
    service = service_at(tmp_path, Offers())
    second = service.start(first["id"])
    service.send(second["id"], "correct", "Correction. I'll check downtime with the regional office.")
    interpret, speaker, review = [p for _, p in service.runner.calls]
    assert [m["id"] for m in interpret["messages"]] == ["U1", "A2", "U3"]
    assert interpret["state"]["memories"][0]["evidence_ids"] == ["U1"]
    assert review["interpretation"]["memory_updates"][0]["supersedes"] == ["M1"]
    assert speaker["new_participant_tasks"] == [
        {"action": "Check downtime", "other_party": "regional office", "report_back_promised": False}
    ]
    assert not speaker["memory"] and "offer_quote" not in json.dumps(speaker)
    messages = service.store.messages(service.config.conversation_id)
    old, new = service.conversation()["state"]["memories"]
    assert old["superseded_by"] == new["id"]
    assert new["supersedes"] == [old["id"]]
    assert old["owner"] == new["owner"] == "participant"
    assert new["task"]["other_party"] == "regional office"
    assert new["evidence_ids"] == [messages[2]["id"]]
    assert old["evidence_ids"] == [messages[0]["id"]]


@pytest.mark.parametrize("error", ["quote", "secret", "unbound"])
def test_bad_offer_never_reaches_speaker(tmp_path, error):
    class Invalid(Offers):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "interpret":
                update = result.memory_updates[0]
                if error == "quote":
                    update.participant_task.offer_quote = "I promised something else."
                elif error == "secret":
                    update.participant_task.action = payload["character"]["source"]["keeps_private"][1][
                        "fact"
                    ]
                else:
                    update.evidence_ids = ["A99"]
            return result

    service = service_at(tmp_path, Invalid())
    first = service.start()
    with pytest.raises(TurnFailed):
        service.send(first["id"], "offer", "I'll check downtime.")
    assert not service.conversation()["state"]["memories"]
    assert not any(stage == "speak" for stage, _ in service.runner.calls)


@pytest.mark.parametrize("reject_count", [1, 2, 3])
def test_specific_repairs_are_bounded_private_and_reviewed(tmp_path, reject_count):
    class Reject(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "review" and not result.approved:
                result.repair_kind = "attribution"
                result.issues = [payload["character"]["source"]["keeps_private"][0]["fact"]]
            return result

    runner = Reject()
    runner.reject_reviews = reject_count
    service = service_at(tmp_path, runner)
    first = service.start()
    if reject_count == 3:
        with pytest.raises(TurnFailed):
            service.send(first["id"], "test", "Who offered?")
        assert service.conversation()["revision"] == 0
    else:
        service.send(first["id"], "test", "Who offered?")
        assert service.conversation()["revision"] == 1
    attempts = [p for stage, p in runner.calls if stage == "speak"]
    assert len(attempts) == min(3, reject_count + 1) == sum(stage == "review" for stage, _ in runner.calls)
    for retry in attempts[1:]:
        assert REPAIR_GUIDANCE["attribution"] in retry["repair"]
        assert service.character().source.keeps_private[0].fact.strip() not in str(retry)


@pytest.mark.parametrize("promised", [False, True])
def test_reporting_back_requires_its_own_evidence(tmp_path, promised):
    from simi.schemas import PromiseEvidence

    class Check(Offers):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "interpret" and promised:
                result.memory_updates[0].participant_task.report_back_quote = "I'll send you the result"
            if stage == "speak":
                result.reply = (
                    "You offered to check." if "repair" in payload else "You promised to report back."
                )
            if stage == "review" and "report back" in payload["draft"]:
                result.participant_promises = [
                    PromiseEvidence(
                        reply_quote=payload["draft"],
                        participant_quote="I'll send you the result" if promised else "I'll check",
                        message_id="U1",
                        is_report_back=True,
                    )
                ]
            return result

    s = service_at(tmp_path, Check())
    m = s.start()
    text = "I'll check with the site manager."
    if promised:
        text += " I'll send you the result."
    reply = s.send(m["id"], "offer", text)
    assert ("report back" in reply) == promised
    record = json.loads(s.end(m["id"])["record_json"])
    assert ("Reporting back" in record["commitments"][0]["text"]) == promised
    messages = s.store.messages(s.config.conversation_id)
    assert record["commitments"][0]["evidence_ids"] == [messages[0]["id"]]
    with s.store.connect() as db:
        observed = json.loads(
            db.execute("SELECT data_json FROM events WHERE kind='observed_reply'").fetchone()[0]
        )
    if promised:
        assert observed["participant_promises"][0]["message_id"] == messages[0]["id"]
    else:
        assert not observed["participant_promises"]


def test_made_up_report_back_quote_rejected(tmp_path):
    class Bad(Offers):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "interpret":
                result.memory_updates[0].participant_task.report_back_quote = "I'll report back."
            return result

    s = service_at(tmp_path, Bad())
    m = s.start()
    with pytest.raises(TurnFailed):
        s.send(m["id"], "fake", "I'll check the duration.")
    assert not s.conversation()["state"]["memories"]
