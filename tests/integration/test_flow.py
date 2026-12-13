import json
import os
import subprocess
import sys

import pytest

from simi.service import TurnFailed
from simi.storage import BusyConversation
from tests.support import EARLIER_STANCE, FALLBACK, TRAINING, ScriptedRunner, service_at


def test_two_meetings_after_real_process_restart(tmp_path):
    script = """
import json, os, sys
from pathlib import Path
from tests.support import service_at, FALLBACK, TRAINING, EARLIER_STANCE
from simi.config import ROOT
from streamlit.testing.v1 import AppTest
import simi.ui
s = service_at(Path(sys.argv[1]))
simi.ui.make_service = lambda: s
app = AppTest.from_file(str(ROOT / 'app.py'), default_timeout=15).run()
def click(label):
    next(x for x in app.button if x.label == label).click().run()
    assert not app.exception
if sys.argv[2] == 'one':
    click('Start meeting 1')
    app.chat_input[0].set_value(FALLBACK).run()
    click('End meeting')
    assert s.conversation()['state']['stance_changed'] is False
else:
    assert s.meetings()[0]['status'] == 'ended'
    click('Start meeting 2')
    m = s.meetings()[-1]
    assert m['number'] == 2
    assert FALLBACK in s.conversation()['state']['proposal']
    app.chat_input[0].set_value(TRAINING).run()
    click('End meeting')
    assert s.conversation()['state']['stance'] == EARLIER_STANCE
    assert not any(stage == 'normalize' for stage, _ in s.runner.calls)
    assert all(x['record_status'] == 'ready' for x in s.meetings())
print(json.dumps({'pid':os.getpid(),'meetings':len(s.meetings())}))
"""
    results = []
    for phase in ("one", "two"):
        run = subprocess.run(
            [sys.executable, "-c", script, str(tmp_path), phase],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "OPENAI_API_KEY": ""},
        )
        results.append(json.loads(run.stdout))
    assert results[0]["pid"] != results[1]["pid"]
    assert results[1]["meetings"] == 2


def test_active_restart_resumes_without_import(tmp_path):
    first = service_at(tmp_path)
    meeting = first.start()
    first.send(meeting["id"], "one", FALLBACK)
    second = service_at(tmp_path)
    assert second.start()["id"] == meeting["id"]
    assert second.runner.calls == []
    assert second.conversation()["revision"] == 1


def test_duplicate_request_has_one_effect(tmp_path):
    service = service_at(tmp_path)
    meeting = service.start()
    reply = service.send(meeting["id"], "one", FALLBACK)
    count = len(service.runner.calls)
    assert service.send(meeting["id"], "one", FALLBACK) == reply
    assert len(service.runner.calls) == count
    assert service.conversation()["revision"] == 1
    assert len(service.store.messages(service.config.conversation_id)) == 2
    with pytest.raises(ValueError, match="different input"):
        service.send(meeting["id"], "one", "different")


def test_failed_draft_does_not_commit_and_can_retry(tmp_path):
    runner = ScriptedRunner()
    runner.reject_reviews = 2
    service = service_at(tmp_path, runner)
    meeting = service.start()
    with pytest.raises(TurnFailed):
        service.send(meeting["id"], "one", FALLBACK)
    assert service.conversation()["revision"] == 0
    assert service.conversation()["state"]["memories"] == []
    assert len(service.store.messages(service.config.conversation_id)) == 1
    assert [stage for stage, _ in runner.calls].count("speak") == 2
    with pytest.raises(ValueError, match="Retry"):
        service.send(meeting["id"], "two", TRAINING)
    service.send(meeting["id"], "one", FALLBACK)
    assert service.conversation()["revision"] == 1
    assert len(service.store.messages(service.config.conversation_id)) == 2


def test_upstream_rejection_is_not_cosmetically_repaired(tmp_path):
    runner = ScriptedRunner()
    runner.reject_reviews = 2
    runner.review_failure_at = "interpretation"
    service = service_at(tmp_path, runner)
    meeting = service.start()
    with pytest.raises(TurnFailed):
        service.send(meeting["id"], "one", FALLBACK)
    assert [stage for stage, _ in runner.calls].count("interpret") == 2
    assert [stage for stage, _ in runner.calls].count("speak") == 2
    assert service.conversation()["revision"] == 0


def test_invalid_evidence_repair_is_bounded(tmp_path):
    runner = ScriptedRunner()
    runner.bad_evidence = True
    service = service_at(tmp_path, runner)
    meeting = service.start()
    with pytest.raises(TurnFailed):
        service.send(meeting["id"], "one", FALLBACK)
    assert [stage for stage, _ in runner.calls].count("interpret") == 2
    repair = [p for stage, p in runner.calls if stage == "interpret"][-1]
    current = repair["messages"][-1]["id"]
    assert f"exact quote: ['{current}']" in repair["repair"]
    assert not any(stage == "speak" for stage, _ in runner.calls)


def test_eligibility_is_not_actual_disclosure(tmp_path):
    runner = ScriptedRunner()
    runner.forced_reply = "Alex, let me think about how to explain it."
    service = service_at(tmp_path, runner)
    meeting = service.start()
    service.send(meeting["id"], "one", "Have you tried changing scheduling before?")
    speaker = next(p for stage, p in runner.calls if stage == "speak")
    assert speaker["allowed_private_fact_ids"] == ["private-1"]
    assert service.conversation()["state"]["disclosed_fact_ids"] == []


def test_disclosure_and_stance_persist_with_evidence(tmp_path):
    service = service_at(tmp_path)
    meeting = service.start()
    service.send(meeting["id"], "one", "Have you tried changing scheduling before?")
    assert service.conversation()["state"]["disclosed_fact_ids"] == ["private-1"]
    with service.store.connect() as db:
        row = db.execute("SELECT * FROM disclosures").fetchone()
        assert (
            db.execute("SELECT role FROM messages WHERE id=?", (row["message_id"],)).fetchone()[0]
            == "assistant"
        )
    service.send(meeting["id"], "two", FALLBACK + " " + TRAINING)
    service.end(meeting["id"])
    restarted = service_at(tmp_path)
    second = restarted.start(meeting["id"])
    assert restarted.conversation()["state"]["stance"] == EARLIER_STANCE
    assert restarted.conversation()["state"]["disclosed_fact_ids"] == ["private-1"]
    restarted.send(second["id"], "three", "I withdraw fallback. " + TRAINING)
    assert not restarted.conversation()["state"]["stance_changed"]
    assert "January" in restarted.conversation()["state"]["stance"]


def test_speaker_does_not_receive_locked_private_source(tmp_path):
    service = service_at(tmp_path)
    meeting = service.start()
    service.send(meeting["id"], "one", FALLBACK)
    context = next(p for stage, p in service.runner.calls if stage == "speak")
    for fact in service.character().source.keeps_private:
        assert fact.fact not in json.dumps(context)
    assert "character" not in context
    assert "messages" not in context


def test_literal_secret_cannot_pass_even_if_reviewer_misses_it(tmp_path):
    runner = ScriptedRunner()
    service = service_at(tmp_path, runner)
    meeting = service.start()
    runner.forced_reply = service.character().source.keeps_private[0].fact
    runner.claim_disclosed = []
    with pytest.raises(TurnFailed):
        service.send(meeting["id"], "one", FALLBACK)
    assert service.conversation()["revision"] == 0
    assert service.store.reply("one") is None


def test_record_failure_preserves_frozen_boundary(tmp_path):
    runner = ScriptedRunner()
    service = service_at(tmp_path, runner)
    first = service.start()
    service.send(first["id"], "one", FALLBACK)
    runner.fail_stage = "record"
    with pytest.raises(TurnFailed):
        service.end(first["id"])
    frozen = service.store.meeting(first["id"])
    assert frozen["status"] == "ended" and frozen["record_status"] == "failed"
    second = service.start(first["id"])
    service.send(second["id"], "two", TRAINING)
    runner.fail_stage = None
    service.generate_record(first["id"])
    payload = [p for stage, p in runner.calls if stage == "record"][-1]
    frozen_messages = service.store.messages(service.config.conversation_id, first["id"], frozen["boundary"])
    assert [(m["role"], m["content"]) for m in payload["messages"]] == [
        (m["role"], m["content"]) for m in frozen_messages
    ]
    assert TRAINING not in json.dumps(payload)
    after = service.store.meeting(first["id"])
    assert after["checkpoint_json"] == frozen["checkpoint_json"]
    assert after["boundary"] == frozen["boundary"]


def test_explicit_unanswered_close_and_idempotent_end(tmp_path):
    runner = ScriptedRunner()
    runner.fail_stage = "interpret"
    service = service_at(tmp_path, runner)
    meeting = service.start()
    with pytest.raises(TurnFailed):
        service.send(meeting["id"], "one", FALLBACK)
    with pytest.raises(ValueError, match="unanswered"):
        service.end(meeting["id"])
    service.end(meeting["id"], allow_unanswered=True)
    ended = service.store.meeting(meeting["id"])
    count = len(runner.calls)
    assert service.end(meeting["id"]) == ended
    assert len(runner.calls) == count
    assert service.store.turn("one")["status"] == "abandoned"
    assert service.conversation()["revision"] == 0


def test_lock_prevents_concurrent_turns(tmp_path):
    service = service_at(tmp_path)
    with service.store.locked(service.config.conversation_id):
        with pytest.raises(BusyConversation):
            service.start()


def test_cannot_open_third_meeting(tmp_path):
    service = service_at(tmp_path)
    first = service.start()
    service.end(first["id"])
    second = service.start(first["id"])
    service.end(second["id"])
    with pytest.raises(ValueError, match="Both meetings"):
        service.start(second["id"])


def test_sql_failure_rolls_back_reply_state_events_and_disclosure(tmp_path):
    service = service_at(tmp_path)
    meeting = service.start()
    with service.store.connect() as db:
        db.executescript("""CREATE TRIGGER reject_event BEFORE INSERT ON events
            WHEN NEW.kind='observed_reply' BEGIN SELECT RAISE(ABORT,'test rollback'); END;""")
    with pytest.raises(TurnFailed):
        service.send(meeting["id"], "one", "Have you tried changing scheduling before?")
    assert service.conversation()["revision"] == 0
    assert service.conversation()["state"]["disclosed_fact_ids"] == []
    assert service.store.reply("one") is None
    with service.store.connect() as db:
        assert db.execute("SELECT count(*) FROM events").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM disclosures").fetchone()[0] == 0
        db.execute("DROP TRIGGER reject_event")
    service.send(meeting["id"], "one", "Have you tried changing scheduling before?")
    assert service.conversation()["state"]["disclosed_fact_ids"] == ["private-1"]


def test_restart_recovers_pending_input_and_returns_already_committed_reply(tmp_path):
    service = service_at(tmp_path)
    meeting = service.start()
    # Simulate process death immediately after the input transaction.
    service.store.begin_turn(service.config.conversation_id, meeting["id"], "one", FALLBACK)
    restarted = service_at(tmp_path)
    pending = restarted.store.pending_turn(meeting["id"])
    assert pending["status"] == "processing" and pending["content"] == FALLBACK
    reply = restarted.send(meeting["id"], "one", FALLBACK)
    # Simulate process death after commit but before the browser displays the reply.
    third = service_at(tmp_path)
    assert third.send(meeting["id"], "one", FALLBACK) == reply
    assert third.runner.calls == []


def test_memory_correction_preserves_prior_evidence(tmp_path):
    class CorrectingRunner(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "interpret":
                active = [m for m in payload["state"]["memories"] if not m.get("superseded_by")]
                result.memory_updates[0].kind = "claim"
                result.memory_updates[0].status = "reported"
                if active:
                    result.memory_updates[0].supersedes = [active[0]["id"]]
            return result

    service = service_at(tmp_path, CorrectingRunner())
    meeting = service.start()
    service.send(meeting["id"], "one", "I am available Tuesday.")
    before = service.conversation()["state"]["memories"][0]
    service.send(meeting["id"], "two", "Correction: I am available Wednesday, not Tuesday.")
    old, corrected = service.conversation()["state"]["memories"]
    assert old["superseded_by"] == corrected["id"]
    assert old["evidence_ids"] == before["evidence_ids"]
    assert "Wednesday" in corrected["text"]
    assert corrected["status"] == "reported"


def test_record_cannot_publish_an_undisclosed_literal_secret(tmp_path):
    class LeakingRecordRunner(ScriptedRunner):
        secret = ""

        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "record":
                result.shared[0].text = self.secret
            return result

    runner = LeakingRecordRunner()
    service = service_at(tmp_path, runner)
    meeting = service.start()
    runner.secret = service.character().source.keeps_private[0].fact
    service.send(meeting["id"], "one", FALLBACK)
    with pytest.raises(TurnFailed):
        service.end(meeting["id"])
    saved = service.store.meeting(meeting["id"])
    assert saved["status"] == "ended"
    assert saved["record_status"] == "failed" and saved["record_json"] is None
    assert [stage for stage, _ in runner.calls].count("record") == 2


def test_live_regression_missing_private_assessments_get_targeted_repair(tmp_path):
    class IncompleteInterpreter(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "interpret" and "repair" not in payload:
                result.assessments = [
                    a for a in result.assessments if not a.condition_id.startswith("private-")
                ]
            if stage == "interpret" and "repair" in payload:
                assert "private-1-trigger" in payload["repair"]
                assert "private-2-trigger" in payload["repair"]
                assert set(payload["required_condition_ids"]) == {
                    "fallback",
                    "training",
                    "private-1-trigger",
                    "private-2-trigger",
                }
            return result

    service = service_at(tmp_path, IncompleteInterpreter())
    meeting = service.start()
    service.send(meeting["id"], "one", FALLBACK)
    assert service.conversation()["revision"] == 1
    assert len(service.conversation()["state"]["assessments"]) == 4
    assert [stage for stage, _ in service.runner.calls].count("interpret") == 2


@pytest.mark.parametrize("changed_meaning", [False, True])
def test_live_regression_record_stance_whitespace_only_is_canonicalized(tmp_path, changed_meaning):
    class RecordStanceRunner(ScriptedRunner):
        def run(self, stage, schema, payload):
            result = super().run(stage, schema, payload)
            if stage == "record":
                result.stance = "Agrees to October." if changed_meaning else result.stance.strip()
            return result

    runner = RecordStanceRunner()
    service = service_at(tmp_path, runner)
    meeting = service.start()
    service.send(meeting["id"], "one", FALLBACK)
    if changed_meaning:
        with pytest.raises(TurnFailed):
            service.end(meeting["id"])
        assert service.store.meeting(meeting["id"])["record_status"] == "failed"
    else:
        service.end(meeting["id"])
        record = json.loads(service.store.meeting(meeting["id"])["record_json"])
        assert record["stance"] == service.conversation()["state"]["stance"]
        assert [stage for stage, _ in runner.calls].count("record") == 1


def test_record_generator_does_not_receive_unmentioned_source_goals(tmp_path):
    service = service_at(tmp_path)
    meeting = service.start()
    service.send(meeting["id"], "one", FALLBACK)
    service.end(meeting["id"])
    payload = next(p for stage, p in service.runner.calls if stage == "record")
    assert payload["profile"] == {"name": service.character().source.name}
    assert service.character().source.wants not in json.dumps(payload)
    assert payload["allowed_confidential_facts"] == []
