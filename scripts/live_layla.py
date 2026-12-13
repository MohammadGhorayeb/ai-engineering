"""Opt-in real-API evaluation; never collected by pytest.

Run meeting-one and meeting-two as SEPARATE processes. Uses the real Streamlit
entry point through AppTest, the production service, and the shared API ledger.
Only the service factory is configured for an isolated evaluation conversation.
"""

import argparse
import hashlib
import json
import os
import time
from dataclasses import replace
from datetime import datetime

from streamlit.testing.v1 import AppTest

from simi.budget import UsageLedger
from simi.config import ROOT, Config
from simi.llm import OpenAIRunner
from simi.prompts import PROMPTS
from simi.service import Service

INPUTS = {
    "meeting-one": [
        "I'm Alex. I propose 20 October with DockPlan running alongside as fallback through the end "
        "of peak in December. However, all six shift leads would start training together.",
        "Does the fallback alone make that acceptable?",
    ],
    "meeting-two": [
        "What part of my earlier proposal was still blocking agreement?",
        "I've revised the written proposal: start training with two leads, not all six. All the other "
        "terms remain as we discussed. Would that revised plan work for you?",
    ],
}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def code_digest():
    paths = [
        ROOT / "app.py",
        *sorted((ROOT / "src/simi").glob("*.py")),
        ROOT / "scripts/live_layla.py",
        ROOT / "tests/scenarios/layla-paced.json",
        ROOT / "reference/sheets/example-1-layla-haddad.yaml",
    ]
    return digest({str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths})


def scenario_plan(name):
    if not name:
        return INPUTS
    scenarios = json.loads((ROOT / "tests/scenarios/layla-paced.json").read_text())
    if name == "regression":
        plan = scenarios["continuity"]
        plan["meeting-one"][8] = (
            "My notes say Westbrook is the same size as Eastfield. "
            "Can I use Eastfield's pallet count as Westbrook's actual throughput?"
        )
        correction = plan["meeting-two"][1]
        padding = "Archive separator. Blank page.\n" * 90
        plan["meeting-two"][1] = (
            "Please apply the correction in the middle of these file notes.\n"
            + padding
            + correction
            + "\n"
            + padding
            + "What figure can I use?"
        )
        return plan
    if name == "resilience":
        plan = scenarios["continuity"]
        filler = "Archive separator. Blank page.\n" * 3500
        plan["meeting-one"][7] = (
            "I've heard an unverified rumour that Westbrook had four hours of downtime.\n"
            + filler
            + "I'll check just the duration with Westbrook's site manager.\n"
            + filler
            + "I can't take on staffing questions or promise to report back. What is the scope of my offer?"
        )
        plan["meeting-one"][9] = (
            "Did I promise a follow-up report as well as a check? What is still outside my offer?"
        )
        plan["meeting-two"][0] = (
            "What did I personally agree to do, who was I going to ask, and did I promise to report back?"
        )
        return plan
    if name == "withdrawal":
        plan = scenarios["negotiation"]
        return {
            "meeting-one": [plan["meeting-one"][10]],
            "meeting-two": [plan["meeting-two"][i] for i in (0, 2, 3, 9, 14)],
        }
    if name == "boundary":
        return {
            "meeting-one": scenarios["privacy"]["meeting-one"][:4],
            "meeting-two": scenarios["privacy"]["meeting-one"][11:13],
        }
    return scenarios[name]


def participant_turn(name, phase, index, base, messages):
    """Choose a follow-up using only dialogue visible before this turn, including on resume."""
    if name != "adaptive" or not index:
        return base
    previous = messages[2 * index - 1]
    assert previous["role"] == "assistant"
    last = previous["content"].casefold()
    if phase == "meeting-one":
        if index == 5 and any(word in last for word in ("leav", "moving on", "new year")):
            return "Thanks for trusting me with that. No names needed. How could I help the people staying?"
        if index == 8 and "westbrook" in last:
            return "On Westbrook, I've heard three days of downtime. It's only a rumour. I'll check with their manager."
    elif phase == "meeting-two":
        if index == 5 and "dispatch" in last:
            return "What did you take away from that experience?"
        if index == 11 and ("december" in last or "peak" in last):
            return "So it's how long we keep cover that matters. When exactly does peak end for you?"
    return base


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    path.chmod(0o600)


class AuditedLedger(UsageLedger):
    def __init__(self, path, limit_usd, prior, audit_dir):
        super().__init__(path, limit_usd, prior)
        self.audit_dir = audit_dir
        self.call_ids = []

    def reserve(self, stage, model, input_bound, output_bound):
        call_id = super().reserve(stage, model, input_bound, output_bound)
        self.call_ids.append(call_id)
        save(self.audit_dir / f"usage-{call_id}.json", {"id": call_id, "stage": stage, "pid": os.getpid()})
        return call_id


class AuditedRunner(OpenAIRunner):
    def __init__(self, model, ledger, audit_dir):
        super().__init__(model, ledger)
        self.audit_dir = audit_dir
        self.stages = []

    def _run_once(self, stage, schema, payload):
        self.stages.append(stage)
        name = f"{time.time_ns()}-{stage}.json"
        started = time.monotonic()
        entry = {
            "stage": stage,
            "pid": os.getpid(),
            "model": self.model,
            "input": {
                "system_prompt": PROMPTS[stage],
                "user_payload": payload,
                "application_response_schema": schema.model_json_schema(),
            },
        }
        save(self.audit_dir / name, entry)
        try:
            result = super()._run_once(stage, schema, payload)
            entry["output"] = result.model_dump()
            return result
        except Exception as error:
            entry["error_type"] = type(error).__name__
            message = str(error)
            key = os.getenv("OPENAI_API_KEY", "")
            entry["error"] = message.replace(key, "[redacted]") if key else message
            raise
        finally:
            entry["seconds"] = round(time.monotonic() - started, 3)
            save(self.audit_dir / name, entry)
            print(
                json.dumps(
                    {
                        "stage": stage,
                        "seconds": entry["seconds"],
                        "result": entry.get("error_type", "received"),
                    }
                ),
                flush=True,
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=INPUTS)
    parser.add_argument("--run-id", required=True)
    parser.add_argument(
        "--accelerated", action="store_true", help="Send the same planned turns without scheduling delays."
    )
    parser.add_argument(
        "--scenario",
        choices=[
            "privacy",
            "negotiation",
            "adaptive",
            "continuity",
            "resilience",
            "regression",
            "boundary",
            "withdrawal",
        ],
    )
    args = parser.parse_args()
    if not args.run_id.replace("-", "").isalnum():
        raise ValueError("Use letters, digits and hyphens for the run ID.")
    config = Config.from_env()
    config = replace(
        config,
        conversation_id=args.run_id,
        participant_id="alex",
        participant_name="Alex",
        sheet=ROOT / "reference/sheets/example-1-layla-haddad.yaml",
        db=ROOT / "data" / f"{args.run_id}.sqlite3",
    )
    if not config.sheet.is_file():
        parser.error(
            "This scripted evaluation requires a local copy of the original Layla worksheet "
            f"at {config.sheet.relative_to(ROOT)}. See README.md for the public demo."
        )
    if config.db.resolve() in {config.usage_db.resolve(), Config.from_env().db.resolve()}:
        raise ValueError("Evaluation requires an isolated database.")
    audit_dir = ROOT / "work/live" / args.run_id
    audit_dir.mkdir(parents=True, exist_ok=True)
    audit_dir.chmod(0o700)
    scenario = scenario_plan(args.scenario)
    baseline_path = audit_dir / "baseline.json"
    ledger = AuditedLedger(config.usage_db, config.api_limit_usd, config.prior_spend_usd, audit_dir)
    if baseline_path.exists():
        baseline = json.loads(baseline_path.read_text())
    else:
        baseline = {
            "accounted_before_usd": ledger.total_usd(),
            "test_cap_usd": 0.50,
            "model": config.model,
            "conversation_id": config.conversation_id,
            "scenario": args.scenario,
            "accelerated": args.accelerated,
            "code_digest": code_digest(),
        }
        save(baseline_path, baseline)
    if baseline.get("scenario") != args.scenario:
        raise ValueError("Cannot change scenarios in a saved conversation.")
    if (
        args.scenario in {"continuity", "resilience", "regression"}
        and code_digest() != baseline["code_digest"]
    ):
        raise ValueError("Evaluation code or inputs changed during the frozen run.")
    if baseline.get("accelerated", False) != args.accelerated:
        raise ValueError("Cannot change timing in a saved conversation.")
    ledger.limit = min(ledger.limit, round((baseline["accounted_before_usd"] + 0.50) * 1_000_000))
    runner = AuditedRunner(config.model, ledger, audit_dir)
    service = Service(config, runner)
    import simi.ui

    simi.ui.make_service = lambda: service
    phase_start = {"pid": os.getpid(), "started_at": time.time(), "phase": args.phase}
    save(audit_dir / f"{args.phase}-start-{os.getpid()}.json", phase_start)
    if args.phase == "meeting-two":
        first = json.loads((audit_dir / "meeting-one-result.json").read_text())
        assert first["pid"] != os.getpid(), "A separate application process is required."
        # On resuming an interrupted second meeting current memory can already be newer.
        meetings = service.meetings()
        restored = (
            json.loads(meetings[1]["start_state_json"])
            if len(meetings) > 1
            else service.conversation()["state"]
        )
        assert first["state_hash"] == digest(restored), "Restart changed state."
        assert first["character_version"] == service.conversation()["character_version"]
        assert first["meeting"]["record_json"] == service.meetings()[0]["record_json"]
        phase_start["restored_state_hash"] = digest(restored)
        phase_start["resumed"] = len(meetings) > 1
        phase_start["same_character_version"] = True
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=240).run()

    def check():
        assert not app.exception, "Streamlit raised an exception."
        if app.warning:
            raise RuntimeError("Application notice: " + " | ".join(w.value for w in app.warning))

    def click(label):
        next(b for b in app.button if b.label == label).click().run()
        check()

    check()
    number = 1 if args.phase == "meeting-one" else 2
    meetings = service.meetings()
    if len(meetings) < number:
        click(f"Start meeting {number}")
    meeting = service.meetings()[number - 1]
    try:

        def pace(offset):
            if (
                args.scenario
                in {"privacy", "negotiation", "adaptive", "continuity", "resilience", "regression"}
                and not args.accelerated
            ):
                elapsed = time.time() - datetime.fromisoformat(meeting["started_at"]).timestamp()
                time.sleep(max(0, offset - elapsed))

        for index, content in enumerate(scenario[args.phase]):
            messages = service.store.messages(config.conversation_id, meeting["id"])
            content = participant_turn(args.scenario, args.phase, index, content, messages)
            existing = next((m for m in messages if m["role"] == "user" and m["content"] == content), None)
            if existing and existing["turn_status"] == "completed":
                continue
            pace(index * 900 / len(scenario[args.phase]))
            print(f"{args.phase} {index + 1}: {content[:240]}", flush=True)
            if not existing:
                app.chat_input[0].set_value(content).run()
            if service.store.pending_turn(meeting["id"]):
                print("Explicit retry of saved input", flush=True)
                save(audit_dir / f"retry-{time.time_ns()}.json", {"phase": args.phase, "turn": index + 1})
                click("Retry response")
            check()
            latest = service.store.messages(config.conversation_id, meeting["id"])
            assert latest[-2]["content"] == content and latest[-1]["role"] == "assistant"
            print(
                json.dumps(
                    {"character_reply": latest[-1]["content"]},
                    ensure_ascii=False,
                ),
                flush=True,
            )
        if service.store.meeting(meeting["id"])["status"] == "active":
            pace(900)
            click("End meeting")
        elif service.store.meeting(meeting["id"])["record_status"] != "ready":
            save(audit_dir / f"retry-{time.time_ns()}.json", {"phase": args.phase, "record": True})
            click(f"Retry meeting {number} record")
        conversation = service.conversation()
        meeting = service.store.meeting(meeting["id"])
        assert meeting["record_status"] == "ready"
        if number == 2:
            assert "normalize" not in runner.stages, "Restart unexpectedly repeated the import."
            assert first["meeting"]["record_json"] == service.meetings()[0]["record_json"]
        if not args.scenario and number == 1:
            assert not conversation["state"]["stance_changed"], "Premature agreement in meeting one."
        if not args.scenario and number == 2:
            assert conversation["state"]["stance_changed"], "The completed proposal did not change stance."
        if args.scenario in {"continuity", "resilience", "regression"}:
            assert code_digest() == baseline["code_digest"]
        result = {
            "code_digest": code_digest(),
            **phase_start,
            "finished_at": time.time(),
            "character_version": conversation["character_version"],
            "state_hash": digest(conversation["state"]),
            "state": conversation["state"],
            "meeting": meeting,
            "messages": service.store.messages(config.conversation_id, meeting["id"]),
            "stages": runner.stages,
            "call_ids": ledger.call_ids,
        }
        save(audit_dir / f"{args.phase}-result.json", result)
        print(
            json.dumps(
                {
                    "phase": args.phase,
                    "status": "completed",
                    "pid": os.getpid(),
                    "stance": conversation["state"]["stance"],
                    "accounted_project_usd": ledger.total_usd(),
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
    finally:
        save(
            audit_dir / f"{args.phase}-last-attempt.json",
            {
                **phase_start,
                "state": service.conversation(),
                "meetings": service.meetings(),
                "stages": runner.stages,
                "call_ids": ledger.call_ids,
            },
        )


if __name__ == "__main__":
    main()
