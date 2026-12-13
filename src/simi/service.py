"""Fixed orchestration: interpret → enforce → speak → review → atomic commit."""

import json
import logging
import re

from simi.budget import BudgetExceeded, UsageLedger
from simi.config import Config
from simi.llm import CONTEXT_BOUND, ModelUnavailable, OpenAIRunner, input_bound
from simi.long_text import HISTORY_BYTES, FocusNeeded, prepare
from simi.references import TurnReferences
from simi.loader import explicit_never, import_character, read_sheet
from simi.policy import (
    ReviewStateError,
    active_memory,
    literal_private_leaks,
    pending_questions,
    permissions,
    reconcile,
    speaker_context,
    usable_messages,
    validate_interpretation,
    validate_review,
)
from simi.schemas import (
    CarriedTask,
    SavedRecord,
    Interpretation,
    MeetingRecord,
    RecordReview,
    RecordItem,
    Reply,
    Review,
    all_conditions,
    private_facts,
)
from simi.storage import Store, identifier

log = logging.getLogger(__name__)
TEXT_ONLY = "We only accept text. Please type or paste your message."

# Only a closed category may cross from a reviewer with full access back to
# the filtered speaker. Neither reviewer prose nor a rejected draft is copied.
REPAIR_GUIDANCE = {
    "disclosure": "Answer every required fact directly. For a recap use prior_disclosure_quotes, then address any separate question about action or authority.",
    "attribution": "Use the participant’s name for their task. Never say I offered for something they offered. Use only the explicit task, its owner and other party. Never add a promise to report back or share findings without separate evidence. Omit uncertain affiliations.",
    "scope": "Answer only the question asked. State missing terms as your needs. Do not assume any extra terms or commitments.",
    "chronology": "An offer describes future work. Thank the person for offering, never for doing it. Do not request excluded work. Use the opening position and accepted changes in order. Include withdrawals and reinstatements when asked what changed.",
    "knowledge": "Speak only for yourself. Do not infer what others feel or think. Remove unsupported details, causes and comparisons. Distinguish reports from verified facts and use the source's units.",
    "privacy": "Omit any reference to the protected subject. Use only a source-prescribed safe boundary or a short public next step. Do not confirm, deny or hint.",
    "decision": "Answer for the current proposal and allowed actions. If agreeing to act, explicitly say what you will do. If a term was withdrawn, use return_to_position. Do not add requirements.",
}


class TurnFailed(RuntimeError):
    """Safe operational error, never presented as character dialogue."""


class ConversationMismatch(ValueError):
    """A fixed, participant-safe explanation for a pinned conversation mismatch."""


class Service:
    def __init__(self, config: Config, runner, store=None):
        self.config = config
        self.store = store or Store(config.db)
        self.runner = runner

    def conversation(self):
        existing = self.store.conversation(self.config.conversation_id)
        if existing:
            if existing["participant_id"] != self.config.participant_id:
                raise ConversationMismatch(
                    "This conversation belongs to another participant ID. "
                    "Restore SIMI_PARTICIPANT_ID or use a new SIMI_CONVERSATION_ID."
                )
            pinned = self.store.character(existing["character_version"])
            version, _, _ = read_sheet(self.config.sheet, normalizer_version=pinned.normalizer_version)
            if version != existing["character_version"]:
                raise ConversationMismatch("Sheet changed. Restore it or use a new SIMI_CONVERSATION_ID.")
        return existing

    def meetings(self):
        self.conversation()
        return self.store.meetings(self.config.conversation_id)

    def character(self):
        conversation = self.conversation()
        if not conversation:
            raise ValueError("Start the first meeting first.")
        return self.store.character(conversation["character_version"])

    def ensure_conversation(self):
        if self.conversation():
            return
        character = import_character(self.config.sheet, self.store, self.runner)
        self.store.create_conversation(
            self.config.conversation_id, character, self.config.participant_id, self.config.participant_name
        )

    def start(self, expected_previous_id=None):
        with self.store.locked(self.config.conversation_id):
            self.ensure_conversation()
            return self.store.start_meeting(self.config.conversation_id, expected_previous_id)

    def send(self, meeting_id: str, request_id: str, content: str):
        if not isinstance(content, str) or "\x00" in content:
            raise ValueError(TEXT_ONLY)
        if not content.strip():
            raise ValueError("Enter a message.")
        with self.store.locked(self.config.conversation_id):
            self.ensure_conversation()
            turn = self.store.begin_turn(self.config.conversation_id, meeting_id, request_id, content)
            if turn["status"] == "completed":
                return self.store.reply(request_id)
            trace = {"stage": "context"}
            try:
                return self._complete_turn(meeting_id, request_id, trace)
            except FocusNeeded as error:
                self.store.request_focus(request_id)
                raise TurnFailed(
                    "That text has too much to handle safely in one reply. Please send a shorter, focused question."
                ) from error
            except Exception as error:
                self.store.fail_turn(request_id, type(error).__name__)
                self.store.diagnose(meeting_id, request_id, trace["stage"], error, trace.get("category"))
                # No raw provider errors, prompts, private facts or drafts in UI/log output.
                log.warning("Turn failed (%s)", type(error).__name__)
                if isinstance(error, (BudgetExceeded, ModelUnavailable)):
                    raise
                raise TurnFailed(
                    "The response could not be completed. Your message is saved; please retry."
                ) from error

    def _complete_turn(self, meeting_id, turn_id, trace):
        conversation = self.conversation()
        character = self.character()
        state = conversation["state"]
        meeting = self.store.meeting(meeting_id)
        history = usable_messages(self.store.messages(self.config.conversation_id), turn_id)
        active_state = {**state, "memories": active_memory(state)}
        envelope = {"character": character.model_dump(), "state": active_state}
        # Leave space for the interpretation, permissions, draft and repair guidance.
        room = (
            CONTEXT_BOUND
            - max(input_bound("review", Review, envelope), input_bound("interpret", Interpretation, envelope))
            - 36_000
        )
        view = prepare(history, self.store, self.runner, min(room, HISTORY_BYTES))
        refs = TurnReferences(view, active_state)
        originals = [{**m, "id": alias["id"]} for m, alias in zip(history, refs.messages, strict=True)]
        payload = {
            "character": character.model_dump(),
            "state": refs.state,
            "participant_name": conversation["participant_name"],
            "meeting_number": meeting["number"],
            "messages": refs.messages,
            "current_turn_id": turn_id,
            "required_condition_ids": list(all_conditions(character.rules)),
        }
        # At most one upstream correction and two bounded, fully reviewed
        # rewrites. The second requires specific, actionable guidance.
        rewrites = 0
        review_retried = False
        for attempt in range(2):
            try:
                trace.update(stage="interpret", category=None)
                candidate = self.runner.run("interpret", Interpretation, payload)
                trace["stage"] = "validate_interpretation"
                validate_interpretation(character, candidate, refs.state, refs.messages)
                if any(m.get("excerpted") for m in view):
                    validate_interpretation(character, candidate, refs.state, originals)
                trace["stage"] = "speaker_context"
                interpretation = refs.restore(candidate)
                permission = permissions(character, interpretation, state)
                speaker = speaker_context(
                    character, conversation, interpretation, permission, history, meeting["number"]
                )
                recalls = set(interpretation.revisit_fact_ids).intersection(permission["answer_fact_ids"])
                if recalls:
                    speaker["prior_disclosure_quotes"] = self.store.disclosure_quotes(
                        self.config.conversation_id, recalls
                    )
                if meeting["number"] > 1 and interpretation.intent not in {"social", "redirect"}:
                    previous = self.meetings()[meeting["number"] - 2]
                    if previous["record_status"] == "ready":
                        record = json.loads(previous["record_json"])
                        speaker["prior_meeting_at_close"] = {
                            # The historical record stays frozen. Current task owners come from
                            # active memory, never old free-text recaps or superseded offers.
                            "commitments": [
                                m["text"] for m in speaker["memory"] if m["kind"] == "commitment"
                            ],
                            "unresolved": [item["text"] for item in record["unresolved"]],
                        }
                if interpretation.intent in {"recap", "correct"}:
                    speaker["meeting_decisions"] = {
                        "opening_position": json.loads(meeting["start_state_json"])["stance"],
                        "changes": self.store.decision_changes(self.config.conversation_id, meeting_id),
                    }
                self._check_speaker(character, speaker, permission)
            except ValueError as error:
                if attempt:
                    raise
                payload = {**payload, "repair": str(error)}
                continue
            questions = pending_questions(refs.state, candidate)
            while True:
                trace.update(stage="speak", category=None)
                draft = self.runner.run("speak", Reply, speaker)
                # Structured generation can leave a stray closing delimiter in prose.
                # Clean only a dangling suffix and review the exact text we will save.
                if "{" not in draft.reply:
                    draft.reply = re.sub(r"(?<=[.!?])\s*}\s*$", "", draft.reply)
                review_input = {
                    **payload,
                    "interpretation": candidate.model_dump(),
                    "permissions": permission,
                    "pending_questions": questions,
                    "meeting_decisions": speaker.get("meeting_decisions"),
                    "draft": draft.reply,
                }
                trace["stage"] = "review"
                review = self.runner.run("review", Review, review_input)
                trace.update(stage="validate_review", category=review.repair_kind)
                try:
                    try:
                        validate_review(
                            character, review, draft, permission, refs.state, originals, candidate
                        )
                    except ReviewStateError as error:
                        if review_retried:
                            raise
                        review_retried = True
                        review = self.runner.run(
                            "review", Review, {**review_input, "review_correction": str(error)}
                        )
                        trace["category"] = review.repair_kind
                        validate_review(
                            character, review, draft, permission, refs.state, originals, candidate
                        )
                except ReviewStateError:
                    raise
                except ValueError:
                    trace["category"] = review.repair_kind
                    # A speaker cannot supply a fact missing from its required answers.
                    # Correct the interpreter first, without sending private reviewer prose downstream.
                    missing_target = (
                        not review.approved
                        and review.repair_kind == "disclosure"
                        and not permission["answer_fact_ids"]
                        and candidate.response_mode == "ordinary"
                    )
                    if not attempt and (review.failure_at == "interpretation" or missing_target):
                        payload = {**payload, "repair": review.issues}
                        break
                    guidance = REPAIR_GUIDANCE.get(review.repair_kind)
                    if rewrites >= 2 or (rewrites and not guidance) or review.failure_at == "interpretation":
                        raise
                    rewrites += 1
                    if review.repair_kind == "privacy" and (not review.approved or rewrites > 1):
                        # A rejected redirect can itself echo the protected premise.
                        # Do not ask the writer to repeat the same rejected wording.
                        speaker = {**speaker, "public_redirect": None}
                    speaker = {
                        **speaker,
                        "repair": (
                            (
                                "Give the shortest grounded answer possible. "
                                if rewrites == 2
                                else "Rewrite briefly. "
                            )
                            + (guidance or "Use only supported facts and never confirm a protected guess.")
                        ),
                    }
                    continue
                prior = speaker["accepted_character_replies"]
                repeated = prior and draft.reply.strip() == prior[-1]["content"].strip()
                if (
                    repeated
                    and not recalls
                    and not rewrites
                    and (len(draft.reply) > 100 or interpretation.response_mode == "decline_confirmation")
                ):
                    rewrites += 1
                    speaker = {
                        **speaker,
                        "repair": "Answer the follow-up briefly in new words. Avoid repeating the previous response.",
                    }
                    continue
                trace.update(stage="reconcile", category=None)
                refs.restore_answers(review, questions)
                return self._commit(turn_id, state, interpretation, review, draft, history[-1]["id"])

    @staticmethod
    def _check_speaker(character, speaker, permission):
        def strings(value):
            if isinstance(value, str):
                yield value
            elif isinstance(value, (list, dict)):
                for item in value.values() if isinstance(value, dict) else value:
                    yield from strings(item)

        if literal_private_leaks(
            character, "\n".join(strings(speaker)), permission["allowed_private_fact_ids"]
        ):
            raise ValueError("Protected content in speaker input. Remove it from public context.")

    def _commit(self, turn_id, state, interpretation, review, draft, participant_message_id):
        reply_id = identifier()
        new_state, events = reconcile(state, interpretation, review, reply_id, participant_message_id)
        return self.store.commit_turn(
            self.config.conversation_id,
            turn_id,
            draft.reply,
            new_state,
            events,
            review.disclosed_fact_ids,
            reply_id,
        )

    def end(self, meeting_id, allow_unanswered=False):
        with self.store.locked(self.config.conversation_id):
            self.conversation()
            meeting = self.store.end_meeting(self.config.conversation_id, meeting_id, allow_unanswered)
        # Closure is already durable even if generation fails or the app stops here.
        if meeting["record_status"] != "ready":
            self.generate_record(meeting_id)
        return self.store.meeting(meeting_id)

    def generate_record(self, meeting_id):
        with self.store.locked(self.config.conversation_id):
            self.conversation()
            meeting = self.store.meeting(meeting_id)
            if meeting["conversation_id"] != self.config.conversation_id or meeting["status"] != "ended":
                raise ValueError("Only an ended meeting in this conversation has a record.")
            if meeting["record_status"] == "ready":
                return SavedRecord.model_validate_json(meeting["record_json"])
            try:
                record = self._record(meeting)
                self.store.save_record(meeting_id, record)
                return record
            except Exception as error:
                self.store.fail_record(meeting_id)
                self.store.diagnose(meeting_id, None, "record", error)
                log.warning("Record generation failed (%s)", type(error).__name__)
                if isinstance(error, (BudgetExceeded, ModelUnavailable)):
                    raise
                raise TurnFailed(
                    "The meeting is saved. Its record could not be completed; please retry."
                ) from error

    @staticmethod
    def _task_text(owner, task):
        text = f"{owner} — {task['action'].rstrip('.')}"
        if task["other_party"]:
            text += f" (contact: {task['other_party']})"
        if task.get("report_back_promised"):
            text += ". Reporting back was also promised"
        return text + "."

    def _carried_tasks(self, meeting, state):
        # Crossing a meeting boundary requires a still-active task AND the
        # original, approved record. Never infer promises from recaps.
        if meeting["number"] == 1:
            return []
        previous = self.meetings()[0]
        if previous["record_status"] != "ready":
            return []
        prior = json.loads(previous["record_json"])["commitments"]
        names = {
            "character": self.character().source.name,
            "participant": self.conversation()["participant_name"],
        }
        # Match both the original evidence and exact task. One message may
        # create two promises, only one of which is later withdrawn.
        return [
            CarriedTask(**item, meeting_number=previous["number"])
            for item in prior
            if any(
                m["kind"] == "commitment"
                and m.get("owner") in names
                and set(item["evidence_ids"]).intersection(m["evidence_ids"])
                and item["text"] == self._owned_task(m, names)
                for m in active_memory(state)
            )
        ]

    def _owned_task(self, memory, names):
        if memory["owner"] == "participant":
            return self._task_text(names["participant"], memory["task"])
        return f"{names['character']} — {memory['text']}"

    def _record(self, meeting):
        character = self.character()
        checkpoint = json.loads(meeting["checkpoint_json"])
        messages = self.store.messages(self.config.conversation_id, meeting["id"], meeting["boundary"])
        room = (
            CONTEXT_BOUND
            - input_bound("record_review", RecordReview, {"source": character.source.model_dump()})
            - 48_000
        )
        messages = prepare(messages, self.store, self.runner, min(room, HISTORY_BYTES))
        carried = self._carried_tasks(meeting, checkpoint["state"])
        if not messages:
            return SavedRecord(
                shared=[],
                stance=checkpoint["state"]["stance"],
                reasons=[],
                commitments=[],
                unresolved=[],
                carried_forward=carried,
            )
        facts = private_facts(character)
        # The generator gets references to actual disclosures, never the rest of a
        # partially shared fact or confidential information only discussed earlier.
        # Short, role-labelled references are scoped to this frozen meeting.
        aliases = {
            ("A" if msg["role"] == "assistant" else "U") + str(i): msg for i, msg in enumerate(messages, 1)
        }
        disclosed = self.store.disclosures(self.config.conversation_id, meeting["id"])
        allowed = {}
        for fact_id in checkpoint["state"]["disclosed_fact_ids"]:
            if explicit_never(facts[fact_id].shares_when):
                continue
            ids = {d["message_id"] for d in disclosed if d["fact_id"] == fact_id}
            refs = [key for key, msg in aliases.items() if msg["id"] in ids and msg["role"] == "assistant"]
            if refs:
                allowed[fact_id] = refs
        speakers = {"assistant": character.source.name, "user": self.conversation()["participant_name"]}
        tasks = []
        promises = []
        names = {"participant": speakers["user"], "character": speakers["assistant"]}
        for memory in active_memory(checkpoint["state"]):
            owner = memory.get("owner")
            if memory["kind"] != "commitment" or owner not in names:
                continue
            role = "user" if owner == "participant" else "assistant"
            refs = [
                key
                for key, msg in aliases.items()
                if msg["role"] == role and msg["id"] in memory["evidence_ids"]
            ]
            if refs:
                if owner == "participant":
                    tasks.append({**memory["task"], "evidence_ids": refs})
                promises.append(RecordItem(text=self._owned_task(memory, names), evidence_ids=refs))
        protected = self.store.protected_messages(meeting["id"])
        # Preserve attribution without passing internal memory text to the record writer.
        updated_claim_refs = {
            ref
            for memory in checkpoint["state"]["memories"]
            if memory["kind"] == "claim" and memory.get("supersedes")
            for ref in memory["evidence_ids"]
        }
        participant_update_ids = [
            label
            for label, msg in aliases.items()
            if msg["role"] == "user" and msg["id"] in updated_claim_refs and msg["id"] not in protected
        ]
        evidence = [
            {
                "id": label,
                "role": msg["role"],
                "speaker": speakers[msg["role"]],
                "content": (
                    "[Private question omitted]"
                    if msg["role"] == "user" and msg["id"] in protected
                    else msg["content"]
                ),
                "redirect": msg["id"] in protected,
                "turn_status": msg["turn_status"],
                **({"excerpted": True} if msg.get("excerpted") else {}),
            }
            for label, msg in aliases.items()
        ]
        payload = {
            "profile": {"name": character.source.name},
            "meeting_number": meeting["number"],
            "opening_stance": json.loads(meeting["start_state_json"])["stance"],
            "checkpoint_stance": checkpoint["state"]["stance"],
            "messages": evidence,
            "participant_tasks": tasks,
            "active_promises": [p.model_dump() for p in promises],
            "carried_forward": [t.text for t in carried],
            "allowed_confidential_facts": [{"id": x, "evidence_ids": refs} for x, refs in allowed.items()],
        }
        # Review against the same frozen evidence on both attempts. Do not
        # present superseded citations or the failed draft as a second record.
        review_context = {key: value for key, value in payload.items() if key != "active_promises"}
        for attempt in range(2):
            # Keep drafting hints out of the independent review of the actual record.
            record = self.runner.run(
                "record", MeetingRecord, {**payload, "participant_update_ids": participant_update_ids}
            )
            # Only the service controls promise text and ownership. On repair
            # allow stronger corroboration from this meeting's accepted replies.
            record.commitments = self._commitment_citations(
                promises, record.commitments if attempt else [], aliases, protected
            )
            try:
                expected_stance = checkpoint["state"]["stance"]
                if record.stance.strip() == expected_stance.strip():
                    # YAML block scalars can end in a newline that a model omits.
                    # Keep the authoritative checkpoint text; never accept a wording change.
                    record.stance = expected_stance
                self._validate_record(record, evidence, checkpoint)
                # Require an actual current-meeting citation, never a mention of
                # undisclosed worksheet details. Semantic fidelity still needs review.
                cited = {ref for item in record.shared + record.reasons for ref in item.evidence_ids}
                missing = [refs for refs in allowed.values() if not cited.intersection(refs)]
                if missing:
                    raise ValueError(
                        f"Missing disclosure evidence in shared or reasons. For each group {missing}, "
                        "summarize what was actually said and cite a supporting reply in that group."
                    )
                if any(
                    any(aliases[k]["id"] in protected for k in item.evidence_ids)
                    for item in record.unresolved
                ):
                    raise ValueError("Omit declined private topics from open questions.")
                record_text = "\n".join(
                    [
                        record.stance,
                        *(
                            item.text
                            for category in (
                                record.shared,
                                record.reasons,
                                record.commitments,
                                record.unresolved,
                            )
                            for item in category
                        ),
                    ]
                )
                if literal_private_leaks(character, record_text, allowed):
                    raise ValueError("Record contains a protected fact.")
                review = self.runner.run(
                    "record_review",
                    RecordReview,
                    {
                        **review_context,
                        "source": character.source.model_dump(),
                        "record": record.model_dump(),
                    },
                )
                if not review.approved or review.issues:
                    raise ValueError("Record review rejected the candidate: " + "; ".join(review.issues))
                for category in ("shared", "reasons", "commitments", "unresolved"):
                    for item in getattr(record, category):
                        item.evidence_ids = [aliases[key]["id"] for key in item.evidence_ids]
                return SavedRecord(**record.model_dump(), carried_forward=carried)
            except ValueError as error:
                if attempt:
                    raise
                payload = {
                    **payload,
                    "previous_candidate": record.model_dump(),
                    "repair": str(error),
                    "commitment_citation_repair": [
                        p.text
                        for p in promises
                        if all(aliases[k]["role"] == "assistant" for k in p.evidence_ids)
                    ],
                }

    @staticmethod
    def _commitment_citations(promises, suggestions, aliases, protected):
        result = []
        for promise in promises:
            item = promise.model_copy(deep=True)
            if all(aliases[k]["role"] == "assistant" for k in item.evidence_ids):
                for suggestion in suggestions:
                    if suggestion.text != item.text:
                        continue
                    for key in suggestion.evidence_ids:
                        msg = aliases.get(key)
                        if (
                            msg
                            and msg["role"] == "assistant"
                            and msg["turn_status"] == "completed"
                            and msg["id"] not in protected
                            and key not in item.evidence_ids
                        ):
                            item.evidence_ids.append(key)
            result.append(item)
        return result

    @staticmethod
    def _validate_record(record, messages, checkpoint):
        by_id = {m["id"]: m for m in messages}
        if record.stance != checkpoint["state"]["stance"]:
            raise ValueError("Record stance must match the frozen checkpoint.")
        for category in ("shared", "reasons", "commitments", "unresolved"):
            for item in getattr(record, category):
                if not item.text.strip() or not item.evidence_ids or not set(item.evidence_ids) <= set(by_id):
                    raise ValueError("Every record item needs exact evidence from this meeting.")
                if category != "unresolved" and any(
                    by_id[x]["turn_status"] != "completed" for x in item.evidence_ids
                ):
                    raise ValueError("Unanswered input cannot support an accepted outcome.")
                if category in ("shared", "reasons") and not any(
                    by_id[x]["role"] == "assistant" for x in item.evidence_ids
                ):
                    raise ValueError(f"Each {category} item needs a character reply as evidence.")


def make_service(config=None):
    config = config or Config.from_env()
    ledger = UsageLedger(config.usage_db, config.api_limit_usd, config.prior_spend_usd)
    return Service(config, OpenAIRunner(config.model, ledger))
