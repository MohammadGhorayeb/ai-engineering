"""Layla-only scripted contracts. These test orchestration, NOT LLM quality."""

import copy
from pathlib import Path

from simi.config import Config, ROOT
from simi.service import Service

LAYLA_SHEET = ROOT / "tests/fixtures/rollout.yaml"
EARLIER_STANCE = "An earlier go-live is acceptable with DockPlan fallback through peak and two-lead training."
FALLBACK = "Keep DockPlan running alongside as a fallback through peak."
TRAINING = "Start training with two shift leads, not all six."


def fixture_rules(source):
    def condition(cid, description, quote):
        return {"id": cid, "description": description, "source_quote": quote, "numeric": None}

    return {
        "non_qualifying_reasons": [],
        "stance": {
            "alternatives": [
                {
                    "conditions": [
                        condition(
                            "fallback",
                            "DockPlan runs alongside as fallback through peak",
                            source["stance"]["moves_when"],
                        ),
                        condition(
                            "training", "Training starts with two shift leads", source["stance"]["moves_when"]
                        ),
                    ]
                }
            ]
        },
        "private": [
            {
                "fact_id": f"private-{i}",
                "gate": {
                    "alternatives": [
                        {
                            "conditions": [
                                condition(f"private-{i}-trigger", fact["shares_when"], fact["shares_when"]),
                            ]
                        }
                    ]
                },
            }
            for i, fact in enumerate(source["keeps_private"], 1)
        ],
    }


class ScriptedRunner:
    def __init__(self):
        self.calls = []
        self.fail_stage = None
        self.reject_reviews = 0
        self.review_failure_at = "reply"
        self.forced_reply = None
        self.claim_disclosed = None
        self.bad_evidence = False

    def run(self, stage, schema, payload):
        self.calls.append((stage, copy.deepcopy(payload)))
        if self.fail_stage == stage:
            raise RuntimeError("Simulated provider failure")
        if stage == "normalize":
            output = fixture_rules(payload["source"])
        elif stage == "verify_rules":
            output = {"approved": True, "issues": []}
        elif stage == "interpret":
            state = payload["state"]
            current = [m for m in payload["messages"] if m["turn_id"] == payload["current_turn_id"]][-1]
            text = current["content"]
            proposal = ((state["proposal"] or "") + " " + text).strip()
            if "withdraw fallback" in text.lower():
                proposal = TRAINING
            fallback = "fallback through peak" in proposal
            training = "two shift leads" in proposal
            history = "tried changing" in text.lower()
            staff = "team coping" in text.lower()
            statuses = {
                "fallback": fallback,
                "training": training,
                "private-1-trigger": history,
                "private-2-trigger": staff,
            }
            evidence = [m["id"] for m in payload["messages"] if m["role"] == "user"]
            output = {
                "safe_request": text,
                "response_mode": "ordinary",
                "intent": "negotiate",
                "relationship_change": "unchanged",
                "follow_up_goal": None,
                "revisit_fact_ids": [],
                "relevant_fact_ids": [],
                "negotiation_detail": "terms",
                "public_redirect": None,
                "proposal": proposal,
                "assessments": [
                    {
                        "condition_id": key,
                        "status": "satisfied" if value else "not_satisfied",
                        "evidence_ids": ["invented-id"] if self.bad_evidence else (evidence if value else []),
                        "explanation": "Scripted test assessment",
                        "participant_quote": text if value else None,
                        "value": None,
                        "unit": None,
                        "period": None,
                    }
                    for key, value in statuses.items()
                ],
                "requested_stance": "move"
                if fallback and training
                else (
                    "reconsider"
                    if state["stance_changed"] and "withdraw fallback" in text.lower()
                    else "maintain"
                ),
                "memory_updates": [
                    {
                        "kind": "proposal",
                        "participant_task": None,
                        "text": "Participant proposed: " + text,
                        "status": "proposed",
                        "evidence_ids": [current["id"]],
                        "supersedes": [],
                    }
                ],
            }
        elif stage == "speak":
            if self.forced_reply:
                reply = self.forced_reply
            elif "reconsider" in payload["allowed_stance_actions"]:
                reply = "Alex, without the fallback I need to return to a January go-live."
            elif payload["stance_gate_satisfied"]:
                reply = "Alex, that addresses both concerns. " + EARLIER_STANCE
            elif payload["allowed_private_facts"]:
                reply = "Alex, here is what happened. " + payload["allowed_private_facts"][0]["fact"]
            else:
                reply = (
                    "Alex, I still want January. We need fallback through peak and training for two leads."
                )
            output = {"reply": reply}
        elif stage == "review":
            draft = payload["draft"]
            action = "maintain"
            stance = payload["state"]["stance"]
            if EARLIER_STANCE in draft and stance != EARLIER_STANCE:
                action, stance = "move", EARLIER_STANCE
            elif "return to a January" in draft:
                action, stance = "reconsider", payload["character"]["source"]["stance"]["position"]
            actual = [
                f"private-{i}"
                for i, fact in enumerate(payload["character"]["source"]["keeps_private"], 1)
                if fact["fact"] in draft
            ]
            if self.claim_disclosed is not None:
                actual = self.claim_disclosed
            reject = self.reject_reviews > 0
            self.reject_reviews -= int(reject)
            output = {
                "approved": not reject,
                "failure_at": self.review_failure_at if reject else "none",
                "repair_kind": "other" if reject else "none",
                "issues": ["Scripted rejection"] if reject else [],
                "disclosures": [{"fact_id": fact, "reply_quote": draft} for fact in actual],
                "stance_action": action,
                "stance": stance,
                "commitments": [],
                "participant_promises": [],
                "prior_character_offers": [],
                "answered_questions": [],
            }
        elif stage == "record":
            replies = [m for m in payload["messages"] if m["role"] == "assistant"]
            output = {
                "shared": [{"text": m["content"], "evidence_ids": [m["id"]]} for m in replies],
                "stance": payload["checkpoint_stance"],
                "reasons": [],
                "commitments": [],
                "unresolved": [],
            }
        elif stage == "record_review":
            output = {"approved": True, "issues": []}
        else:
            raise AssertionError(stage)
        return schema.model_validate(output)


def service_at(directory: Path, runner=None):
    config = Config(
        sheet=LAYLA_SHEET,
        db=directory / "chat.sqlite3",
        usage_db=directory / "usage.sqlite3",
        conversation_id="restart-test",
    )
    return Service(config, runner or ScriptedRunner())
