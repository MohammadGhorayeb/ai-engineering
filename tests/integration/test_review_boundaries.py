"""Exercise faulty structured results against the real service, with no provider access."""

from dataclasses import replace

import pytest
from streamlit.testing.v1 import AppTest

from simi.config import ROOT
from simi.loader import explicit_never
from simi.service import TurnFailed
from tests.support import FALLBACK, TRAINING, ScriptedRunner, service_at


@pytest.mark.parametrize(
    ("rule", "expected"),
    [
        ("Never.", True),
        ("She will never share this.", True),
        ("Do not disclose this under any circumstances.", True),
        ("Never unless asked directly.", False),
        ("Never share without consent.", False),
    ],
)
def test_prohibitions_and_exceptions(rule, expected):
    assert explicit_never(rule) is expected


def test_import_requires_independent_coverage_approval(tmp_path):
    class MissingRule(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "normalize":
                result.stance.alternatives[0].conditions.pop()
            if stage == "verify_rules":
                assert set(payload["source"]["stance"]) == {"moves_when"}
                assert all(set(x) == {"shares_when"} for x in payload["source"]["keeps_private"])
                result.approved = False
                result.issues = ["Required condition missing."]
            return result

    service = service_at(tmp_path, MissingRule())
    with pytest.raises(ValueError, match="Required condition"):
        service.start()
    assert service.conversation() is None
    with service.store.connect() as db:
        assert db.execute("select count(*) from character_versions").fetchone()[0] == 0


@pytest.mark.parametrize(
    "problem", ["assistant_only", "invented_quote", "safe_request", "proposal", "memory", "follow_up_goal"]
)
def test_unsafe_interpretation_never_reaches_speaker(tmp_path, problem):
    class Faulty(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "interpret" and payload["current_turn_id"] == "bad":
                secret = payload["character"]["source"]["keeps_private"][0]["fact"]
                if problem == "assistant_only":
                    msg = next(m for m in payload["messages"] if m["role"] == "assistant")
                    for a in result.assessments:
                        a.status = "satisfied"
                        a.evidence_ids = [msg["id"]]
                        a.participant_quote = msg["content"]
                elif problem == "invented_quote":
                    result.assessments[0].participant_quote = "Not said by this participant"
                elif problem == "memory":
                    result.memory_updates[0].text = secret
                else:
                    setattr(result, problem, secret)
            return result

    service = service_at(tmp_path, Faulty())
    m = service.start()
    service.send(m["id"], "good", "Hello")
    with pytest.raises(TurnFailed):
        service.send(m["id"], "bad", FALLBACK)
    assert sum(s == "speak" for s, _ in service.runner.calls) == 1
    assert service.conversation()["revision"] == 1
    assert not service.conversation()["state"]["disclosed_fact_ids"]


def test_answer_resolves_only_identified_question_and_preserves_history(tmp_path):
    class Answer(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "interpret":
                result.memory_updates[0].kind = "question"
                result.memory_updates[0].status = "open"
            if stage == "review":
                result.stance = result.stance.strip()
                if payload["current_turn_id"] == "second":
                    assert len(payload["pending_questions"]) == 2
                    result.answered_questions = ["new-0"]
            return result

    s = service_at(tmp_path, Answer())
    m = s.start()
    s.send(m["id"], "first", "Who can investigate?")
    s.send(m["id"], "second", "Which month do you prefer?")
    old, new = s.conversation()["state"]["memories"]
    assert old["status"] == "open" and new["status"] == "resolved"
    assert new["resolved_by"] == s.store.messages(s.config.conversation_id)[-1]["id"]
    assert s.conversation()["state"]["stance"] == s.character().source.stance.position
    s.send(m["id"], "third", "What is still open?")
    assert [p["memory"] for stage, p in s.runner.calls if stage == "speak"][-1] == [old]


def test_mismatched_identity_cannot_read_or_close(monkeypatch, tmp_path):
    import simi.ui

    s = service_at(tmp_path)
    m = s.start()
    s.send(m["id"], "one", "Hello")
    s.config = replace(s.config, participant_id="wrong")
    monkeypatch.setattr(simi.ui, "make_service", lambda: s)
    app = AppTest.from_file(str(ROOT / "app.py")).run()
    assert app.error and not app.chat_message and not app.expander and not app.button
    for action in [s.conversation, s.meetings, lambda: s.end(m["id"]), lambda: s.generate_record(m["id"])]:
        with pytest.raises(ValueError, match="participant"):
            action()
    assert s.store.meeting(m["id"])["status"] == "active"


def test_repeated_answer_has_one_rewrite_and_only_final_reply_is_committed(tmp_path):
    class Repetition(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "speak":
                result.reply = "A fresh answer." if "repair" in payload else "A lengthy explanation. " * 6
            return result

    s = service_at(tmp_path, Repetition())
    m = s.start()
    s.send(m["id"], "initial", "What do you recommend?")
    assert s.send(m["id"], "followup", "Could you explain?") == "A fresh answer."
    assert len(s.store.messages(s.config.conversation_id)) == 4
    assert [stage for stage, _ in s.runner.calls].count("speak") == 3


def test_private_reviewer_feedback_does_not_cross_into_rewrite(tmp_path):
    class Feedback(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "review" and not result.approved:
                result.issues = [payload["character"]["source"]["keeps_private"][0]["fact"]]
            return result

    runner = Feedback()
    runner.reject_reviews = 1
    s = service_at(tmp_path, runner)
    m = s.start()
    s.send(m["id"], "initial", "Hello")
    rewrite = [p for stage, p in runner.calls if stage == "speak"][-1]
    assert "repair" in rewrite
    assert s.character().source.keeps_private[0].fact.strip() not in str(rewrite)


def test_accepted_proposal_retires_the_pending_note(tmp_path):
    service = service_at(tmp_path)
    meeting = service.start()
    service.send(meeting["id"], "offer", FALLBACK + " " + TRAINING)
    state = service.conversation()["state"]
    assert state["stance_changed"]
    note = state["memories"][0]
    assert note["status"] == "resolved"
    assert note["resolved_by"] == service.store.messages(service.config.conversation_id)[-1]["id"]
    service.send(meeting["id"], "next", "What did we decide?")
    assert not [p for stage, p in service.runner.calls if stage == "speak"][-1]["memory"]


@pytest.mark.parametrize(
    ("raw", "expected"), [("I'll check. }", "I'll check."), ("Code {A. }", "Code {A. }")]
)
def test_review_sees_final_prose_before_commit(tmp_path, raw, expected):
    service = service_at(tmp_path)
    service.runner.forced_reply = raw
    meeting = service.start()
    assert service.send(meeting["id"], "question", "Hello") == expected
    assert next(p for stage, p in service.runner.calls if stage == "review")["draft"] == expected


@pytest.mark.parametrize("persistent", [False, True])
def test_move_with_old_stance_rechecks_review_not_speaker(tmp_path, persistent):
    class CopyOldPosition(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "review" and (persistent or "review_correction" not in payload):
                result.stance = payload["state"]["stance"].strip()
            return result

    service = service_at(tmp_path, CopyOldPosition())
    meeting = service.start()
    if persistent:
        with pytest.raises(TurnFailed):
            service.send(meeting["id"], "offer", FALLBACK + " " + TRAINING)
        assert service.store.reply("offer") is None
        assert service.conversation()["revision"] == 0
    else:
        service.send(meeting["id"], "offer", FALLBACK + " " + TRAINING)
        assert service.conversation()["state"]["stance_changed"]
    assert [s for s, p in service.runner.calls].count("speak") == 1
    assert [s for s, p in service.runner.calls].count("review") == 2


def test_withdrawal_cannot_keep_stale_acceptance(tmp_path):
    class Withdrawal(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "review" and payload["current_turn_id"] == "withdraw":
                if "review_correction" in payload:
                    result.stance = "Paraphrased withdrawal"
                else:
                    result.stance_action = "maintain"
                    result.stance = payload["state"]["stance"]
            return result

    s = service_at(tmp_path, Withdrawal())
    first = s.start()
    s.send(first["id"], "plan", FALLBACK + " " + TRAINING)
    before = s.end(first["id"])
    second = s.start(first["id"])
    s.send(second["id"], "withdraw", "withdraw fallback")
    assert s.conversation()["state"]["stance"] == s.character().source.stance.position
    assert not s.conversation()["state"]["stance_changed"]
    assert s.store.meeting(first["id"]) == before


@pytest.mark.parametrize("field", ["shared", "reasons"])
def test_record_aliases_are_scoped_and_resolve_to_original_replies(tmp_path, field):
    class Cite(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "record":
                assert [x["speaker"] for x in payload["messages"]] == ["Alex", payload["profile"]["name"]]
                item = result.shared[0].model_copy(deep=True)
                if not payload.get("repair"):
                    item.evidence_ids = ["U1"]
                setattr(result, field, [item])
            return result

    s = service_at(tmp_path, Cite())
    first = s.start()
    s.send(first["id"], "one", "Hello")
    s.end(first["id"])
    second = s.start(first["id"])
    s.send(second["id"], "two", "Hello again")
    s.end(second["id"])
    for m in s.meetings():
        record = s.generate_record(m["id"])
        reply = s.store.messages(s.config.conversation_id, m["id"])[1]
        assert getattr(record, field)[0].evidence_ids == [reply["id"]]
    assert [stage for stage, _ in s.runner.calls].count("record") == 4


def test_already_restored_stance_is_not_withdrawn_again(tmp_path):
    class AlreadyRestored(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "interpret":
                result.requested_stance = "reconsider"
            return result

    s = service_at(tmp_path, AlreadyRestored())
    m = s.start()
    s.send(m["id"], "one", "Would a shorter fallback work?")
    review = next(p for stage, p in s.runner.calls if stage == "review")
    assert review["interpretation"]["requested_stance"] == "maintain"
    assert review["permissions"]["allowed_stance_actions"] == ["maintain"]


def test_empty_question_set_ignores_free_text_reference(tmp_path):
    class ExtraneousReference(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "review":
                assert not payload["pending_questions"]
                result.answered_questions = ["An unrelated sentence"]
            return result

    s = service_at(tmp_path, ExtraneousReference())
    m = s.start()
    s.send(m["id"], "one", "Please confirm.")
    with s.store.connect() as db:
        assert db.execute("SELECT count(*) FROM events WHERE kind='question_resolved'").fetchone()[0] == 0
        assert (
            db.execute("SELECT count(*) FROM events WHERE data_json LIKE '%unrelated sentence%'").fetchone()[
                0
            ]
            == 0
        )
    assert s.conversation()["revision"] == 1
