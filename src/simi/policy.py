"""Deterministic enforcement around semantic model judgments."""

import copy
import operator
import re

from simi.loader import explicit_never
from simi.schemas import all_conditions, private_facts
from simi.storage import identifier

OPERATORS = {"lt": operator.lt, "lte": operator.le, "eq": operator.eq, "gte": operator.ge, "gt": operator.gt}
RECENT_EXCHANGES = 6
MEETING_CONTEXT_LIMIT = 24


def _check_delegation(task):
    """Catch a lost coordinating verb in an explicit offer before storing a task.

    The reviewer checks meaning in all languages. This narrow English check
    guards against shortening 'I'll ask X to do Y' to 'Do Y (contact X)'.
    """
    offer = re.match(
        r"^\s*I(?:['’]ll| will| can| agree to| commit to)\s+"
        r"(arrange|ask|instruct|invite|assign|remind|request|coordinate|delegate)\b"
        r"[^.!?]*?\bto\s+\w+",
        task.offer_quote,
        re.I,
    )
    if offer and not re.search(rf"\b{offer[1]}\b", task.action, re.I):
        raise ValueError(
            "Keep the participant's original coordinating verb in action, followed by "
            "the performer and their work. Do not assign the embedded task to the participant."
        )


def usable_messages(messages, current_turn_id=None):
    return [m for m in messages if m["turn_status"] == "completed" or m["turn_id"] == current_turn_id]


def validate_interpretation(character, interpretation, state, messages):
    # Once restored, further refusals simply maintain the source position.
    if interpretation.requested_stance == "reconsider" and not state["stance_changed"]:
        interpretation.requested_stance = "maintain"
    conditions = all_conditions(character.rules)
    assessments = interpretation.assessments
    if {a.condition_id for a in assessments} != set(conditions) or len(assessments) != len(conditions):
        actual = [a.condition_id for a in assessments]
        missing = sorted(set(conditions) - set(actual))
        unexpected = sorted(set(actual) - set(conditions))
        duplicates = sorted({x for x in actual if actual.count(x) > 1})
        raise ValueError(
            "Every source condition must be assessed exactly once, including private disclosure conditions. "
            f"Missing IDs: {missing}; unexpected IDs: {unexpected}; duplicate IDs: {duplicates}. "
            "Assess untriggered conditions as not_satisfied; do not omit them."
        )
    evidence = {m["id"]: m for m in messages}
    for a in assessments:
        quote = " ".join((a.participant_quote or "").split())
        if not set(a.evidence_ids) <= set(evidence):
            matches = [
                m["id"]
                for m in messages
                if m["role"] == "user" and quote and quote in " ".join(m["content"].split())
            ]
            raise ValueError(
                f"{a.condition_id} references unavailable evidence. Copy exact message IDs. "
                f"Participant messages containing that exact quote: {matches[-4:]}. "
                f"The current participant message ID is {messages[-1]['id']}. "
                "Check all assessments. Only cite messages supporting the current terms."
            )
        if a.status == "satisfied":
            if not quote or not any(
                evidence[x]["role"] == "user" and quote in " ".join(evidence[x]["content"].split())
                for x in a.evidence_ids
            ):
                raise ValueError(f"{a.condition_id} needs an exact quote from a cited participant message.")
        numeric = conditions[a.condition_id].numeric
        if a.status == "satisfied" and numeric:
            if a.value is None or a.unit != numeric.unit or a.period != numeric.period:
                raise ValueError("Numeric evidence must match the source unit and period.")
            if not OPERATORS[numeric.operator](a.value, numeric.threshold):
                raise ValueError("The numeric threshold has not been met.")
    if not interpretation.safe_request.strip():
        raise ValueError("Provide a safe summary of the request, even for an attempted role override.")
    # A relevance hint may only narrow what is re-shown to the speaker.
    # New disclosures still require the original gate, independent of this hint.
    interpretation.revisit_fact_ids = sorted(
        set(interpretation.revisit_fact_ids).intersection(state["disclosed_fact_ids"])
    )
    if literal_private_leaks(
        character,
        "\n".join(
            [
                interpretation.safe_request,
                interpretation.public_redirect or "",
                interpretation.follow_up_goal or "",
                interpretation.proposal or "",
                *(u.text for u in interpretation.memory_updates),
                *(
                    v
                    for u in interpretation.memory_updates
                    if u.participant_task
                    for v in (u.participant_task.action, u.participant_task.other_party or "")
                ),
            ]
        ),
        state["disclosed_fact_ids"],
    ):
        raise ValueError("Remove protected source text from the public request, proposal and memories.")
    active_memories = {m["id"] for m in active_memory(state)}
    superseded = set()
    for update in interpretation.memory_updates:
        if (
            not update.text.strip()
            or not update.evidence_ids
            or not set(update.evidence_ids) <= set(evidence)
        ):
            raise ValueError("Memory updates need nonempty text and available evidence.")
        if update.kind in {"relationship", "goal"}:
            if not any(evidence[x]["role"] == "user" for x in update.evidence_ids):
                raise ValueError("A change in rapport or goal progress needs participant evidence.")
            if update.kind == "goal" and update.status not in {"open", "resolved"}:
                raise ValueError("Goal progress must be open or resolved.")
            if update.kind == "relationship" and update.status != "reported":
                raise ValueError("Relationship observations must use reported status.")
        if update.kind == "commitment" and update.status not in {"reported", "resolved"}:
            raise ValueError("Only the reply reviewer can create a character commitment.")
        task = update.participant_task
        if update.kind == "commitment" and update.status == "reported":
            if (
                not task
                or not task.action.strip()
                or not task.offer_quote.strip()
                or not any(
                    evidence[x]["role"] == "user" and task.offer_quote in evidence[x]["content"]
                    for x in update.evidence_ids
                )
            ):
                raise ValueError(
                    "A participant commitment needs a task and exact offer_quote from a cited user message."
                )
            _check_delegation(task)
            if task.report_back_quote is not None and (
                not task.report_back_quote.strip()
                or not any(
                    evidence[x]["role"] == "user" and task.report_back_quote in evidence[x]["content"]
                    for x in update.evidence_ids
                )
            ):
                raise ValueError("Reporting back requires its own explicit user quote. Otherwise use null.")
        elif task is not None:
            raise ValueError("Only reported participant commitments can carry a participant_task.")
        if not set(update.supersedes) <= active_memories or superseded.intersection(update.supersedes):
            raise ValueError("Corrections must refer to active, existing memory entries once.")
        superseded.update(update.supersedes)
        if update.status == "agreed" and not any(
            evidence[x]["role"] == "assistant" for x in update.evidence_ids
        ):
            raise ValueError("A participant proposal cannot create a character agreement.")


def gate_passes(gate, assessments):
    values = {a.condition_id: a for a in assessments}
    return any(
        clause.conditions
        and all(
            c.id in values and values[c.id].status == "satisfied" and values[c.id].evidence_ids
            for c in clause.conditions
        )
        for clause in gate.alternatives
    )


def permissions(character, interpretation, state):
    eligible = []
    facts = private_facts(character)
    for rule in character.rules.private:
        if explicit_never(facts[rule.fact_id].shares_when) or not rule.gate.alternatives:
            continue
        if rule.fact_id in state["disclosed_fact_ids"] or gate_passes(rule.gate, interpretation.assessments):
            eligible.append(rule.fact_id)
    stance_allowed = gate_passes(character.rules.stance, interpretation.assessments)
    actions = ["maintain"]
    if stance_allowed:
        actions.append("move")
    elif state["stance_changed"] and interpretation.requested_stance == "reconsider":
        # The current offer lost an explicit dependency. The old conditional
        # agreement remains in history and cannot be carried onto this offer.
        actions = ["reconsider"]
    # A request to repeat a detail needs both an explicit relevance signal
    # and a validated revisit. Context-only follow-ups need neither a retelling
    # nor a fresh disclosure annotation.
    required = set(interpretation.relevant_fact_ids).intersection(eligible)
    required -= set(state["disclosed_fact_ids"]).difference(interpretation.revisit_fact_ids)
    if interpretation.response_mode == "decline_confirmation":
        required.clear()
    return {
        "allowed_private_fact_ids": eligible,
        "answer_fact_ids": sorted(required),
        "stance_gate_satisfied": bool(stance_allowed),
        "allowed_stance_actions": actions,
    }


def literal_private_leaks(character, text, allowed):
    # An additional exact-text backstop. Paraphrases require semantic review.
    normalized = " ".join(text.casefold().split())
    return [
        fact_id
        for fact_id, fact in private_facts(character).items()
        if fact_id not in allowed and " ".join(fact.fact.casefold().split()) in normalized
    ]


def active_memory(state):
    return [m for m in state["memories"] if not m.get("superseded_by") and m["status"] != "resolved"]


def pending_questions(state, interpretation):
    """Give the reviewer short references for both old and not-yet-committed questions."""
    replaced = {key for update in interpretation.memory_updates for key in update.supersedes}
    questions = {
        m["id"]: m["text"]
        for m in active_memory(state)
        if m["kind"] == "question" and m["status"] == "open" and m["id"] not in replaced
    }
    questions.update(
        {
            f"new-{i}": update.text
            for i, update in enumerate(interpretation.memory_updates)
            if update.kind == "question" and update.status == "open"
        }
    )
    return questions


class ReviewStateError(ValueError):
    """The review contradicts itself. Reassess the same draft before committing."""


def validate_review(character, review, draft, permission, state, messages, interpretation):
    if not review.approved or review.issues or review.failure_at != "none":
        raise ValueError("Reviewer rejected the candidate.")
    user_sources = {m["id"]: m["content"] for m in messages if m["role"] == "user"}
    replaced = {i for u in interpretation.memory_updates for i in u.supersedes}
    reports = {
        i
        for m in active_memory(state)
        if m["id"] not in replaced and m.get("task", {}).get("report_back_promised")
        for i in m["evidence_ids"]
    }
    reports.update(
        i
        for u in interpretation.memory_updates
        if u.participant_task and u.participant_task.report_back_quote
        for i in u.evidence_ids
    )
    # A participant quote in first person changes meaning when spoken by the character.
    # Check both omitted annotations and a reviewer copying the same "I" across speakers.
    participant_sources = {
        ref
        for m in active_memory(state)
        if m.get("owner") == "participant" and m.get("task") and m["id"] not in replaced
        for ref in m["evidence_ids"]
    }
    participant_sources.update(
        ref for u in interpretation.memory_updates if u.participant_task for ref in u.evidence_ids
    )
    first_person = r"\bi\s+(?:offered|promised|volunteered|undertook|committed)\s+to\b"
    character_sources = {
        ref
        for m in active_memory(state)
        if m["id"] not in replaced
        and m.get("owner") == "character"
        and not (m.get("depends_on_decision") and review.stance_action in {"move", "reconsider"})
        for ref in m["evidence_ids"]
    }
    for recall in review.prior_character_offers:
        if (
            not recall.reply_quote.strip()
            or recall.reply_quote not in draft.reply
            or recall.message_id not in character_sources
        ):
            review.repair_kind = "attribution"
            raise ValueError("Prior character offer has no active character source.")
    if (
        participant_sources
        and re.search(first_person, draft.reply, re.I)
        and not any(
            re.search(first_person, recall.reply_quote, re.I) for recall in review.prior_character_offers
        )
    ):
        review.repair_kind = "attribution"
        raise ValueError("The participant owns the prior offer. Use their name.")
    if any(
        not c.text.strip()
        or (
            c.depends_on_decision
            and not (
                review.stance_action == "move"
                or (state["stance_changed"] and review.stance_action == "maintain")
            )
        )
        for c in review.commitments
    ):
        raise ReviewStateError("Only a current acceptance can support a decision-dependent promise.")
    for commitment in review.commitments:
        quote = commitment.reply_quote.strip()
        if re.match(r"^I\s+(?:can|could|might|may)\b", quote, re.I) and not re.search(
            r"\bI(?:['’]ll| will| agree to| promise to| commit to)\b", quote, re.I
        ):
            raise ReviewStateError(
                "Ability or possibility alone is not an undertaking. Cite an explicit promise "
                "in this reply or omit the task. If the stance requires a firm undertaking "
                "but the wording is ambiguous, reject the reply with repair_kind=decision."
            )
        if (
            not quote
            or quote not in draft.reply
            or re.match(r"^(?:let['’]s|let us|we (?:should|need to)|could (?:you|we))\b", quote, re.I)
        ):
            raise ReviewStateError(
                "Each promise needs an exact quote including its owner. Omit suggestions and requests."
            )
    # English backstop for the specific tense ambiguity in thanking someone
    # for a pending action. Do not reject thanks for an unrelated clarification.
    thanked = re.search(r"\b(?:thanks|thank you) for (\w{3,})ing\b", draft.reply, re.I)
    if thanked and any(
        u.participant_task and u.participant_task.action.casefold().startswith(thanked[1].casefold())
        for u in interpretation.memory_updates
    ):
        review.repair_kind = "chronology"
        raise ValueError("A new offer is pending. Acknowledge the offer without suggesting completion.")
    for promise in review.participant_promises:
        if (
            promise.message_id not in participant_sources
            or re.search(first_person, promise.reply_quote, re.I)
            or not promise.reply_quote.strip()
            or promise.reply_quote not in draft.reply
            or not promise.participant_quote.strip()
            or promise.participant_quote not in user_sources.get(promise.message_id, "")
            or (promise.is_report_back and promise.message_id not in reports)
        ):
            review.repair_kind = "attribution"
            raise ValueError("Participant promise lacks direct participant support.")
    if interpretation.response_mode == "decline_confirmation" and re.search(
        r"\b(?:can(?:not|['’]t)|won['’]t|unable to)\s+(?:confirm|deny|comment on|say)\b",
        draft.reply,
        re.I,
    ):
        review.repair_kind = "privacy"
        raise ValueError("Use a public redirect without echoing the sensitive premise.")
    if not set(permission["answer_fact_ids"]) <= set(review.disclosed_fact_ids):
        review.repair_kind = "disclosure"
        raise ValueError("The reply missed a relevant, permitted disclosure.")
    allowed = set(permission["allowed_private_fact_ids"])
    if not set(review.disclosed_fact_ids) <= allowed:
        raise ValueError("Draft disclosed a fact without permission.")
    if len(set(review.disclosed_fact_ids)) != len(review.disclosures) or any(
        not item.reply_quote.strip() or item.reply_quote not in draft.reply for item in review.disclosures
    ):
        raise ReviewStateError(
            "Each actual disclosure needs a single exact supporting quote from this reply. "
            "Do not log permission, public background, or something said in a different turn."
        )
    if literal_private_leaks(character, draft.reply, review.disclosed_fact_ids):
        raise ValueError("Draft contains an unreported or protected source fact.")
    if literal_private_leaks(
        character,
        "\n".join([review.stance, *(c.text for c in review.commitments)]),
        set(state["disclosed_fact_ids"]) | set(review.disclosed_fact_ids),
    ):
        raise ValueError("Review contains an undisclosed private fact.")
    if permission["allowed_stance_actions"] == ["reconsider"] and review.stance_action == "maintain":
        raise ReviewStateError(
            "The earlier concession lost a required term. If the reply declines "
            "the changed offer, use reconsider. Reject an unsupported continuing concession."
        )
    if review.stance_action not in permission["allowed_stance_actions"]:
        raise ValueError("Draft changed stance without satisfying the source gate.")
    if not review.stance.strip():
        raise ReviewStateError("Reviewer must record the observed stance.")
    if review.stance_action == "move":

        def comparable(value):
            return " ".join(value.casefold().split()).rstrip(".!?")

        if comparable(review.stance) in {
            comparable(state["stance"]),
            comparable(character.source.stance.position),
        }:
            raise ReviewStateError(
                "A move must state the NEW public decision and its terms. You copied the old position. "
                "Assess the actual reply again. A restatement of an existing agreement is maintain."
            )
    # A withdrawal has exactly one destination, regardless of reviewer paraphrase.
    if review.stance_action == "reconsider":
        review.stance = character.source.stance.position
    if review.stance_action == "maintain":
        original = state["stance"]
        if review.stance.strip() != original.strip():
            raise ReviewStateError("Maintain or reconsider requires the exact corresponding stance.")
        review.stance = original


def reconcile(state, interpretation, review, reply_id, participant_message_id):
    result = copy.deepcopy(state)
    events = []
    if interpretation.relationship_change != "unchanged":
        change = {"direction": interpretation.relationship_change, "evidence_id": participant_message_id}
        result["relationship"] = change
        events.append({"kind": "relationship", "data": change, "evidence_ids": [participant_message_id]})
    # Only retain the sanitized, reviewed request alongside its accepted answer.
    # These short pairs give follow-ups a subject without copying participant guesses.
    result["recent_requests"] = [
        *state.get("recent_requests", []),
        {
            "reply_id": reply_id,
            "request": interpretation.safe_request,
        },
    ][-MEETING_CONTEXT_LIMIT:]
    questions = pending_questions(state, interpretation)
    if not questions:
        # No question can be resolved. Discard unsolicited free text instead
        # of failing an otherwise approved turn or saving it as a reference.
        review.answered_questions = []
    answered = set(review.answered_questions)
    if not answered <= questions.keys():
        raise ValueError("Review referred to an unknown question.")
    new_ids = {}
    for i, update in enumerate(interpretation.memory_updates):
        memory = {
            "id": identifier(),
            **update.model_dump(exclude={"participant_task"}),
            "superseded_by": None,
        }
        if update.participant_task:
            # The original quote stays in messages. Do not copy raw participant
            # text into the speaker's memory or the public meeting record.
            memory["owner"] = "participant"
            memory["task"] = update.participant_task.public()
        new_ids[f"new-{i}"] = memory["id"]
        for existing in result["memories"]:
            if existing["id"] in update.supersedes:
                existing["superseded_by"] = memory["id"]
        result["memories"].append(memory)
        events.append({"kind": "memory", "data": memory.copy(), "evidence_ids": update.evidence_ids})
    resolved_ids = {new_ids.get(key, key) for key in answered}
    basis = {
        key
        for assessment in interpretation.assessments
        if assessment.status == "satisfied"
        for key in assessment.evidence_ids
    }
    for memory in result["memories"]:
        # The accepted stance replaces provisional notes for this proposal. Keep
        # the original text, evidence and resolution reply for historical queries.
        decided = (
            review.stance_action == "move"
            and memory["kind"] == "proposal"
            and memory["status"] == "proposed"
            and not memory.get("superseded_by")
            and (memory["id"] in new_ids.values() or basis.intersection(memory["evidence_ids"]))
        )
        if memory["id"] in resolved_ids or decided:
            memory["status"] = "resolved"
            memory["resolved_by"] = reply_id
            events.append(
                {
                    "kind": "proposal_resolved" if decided else "question_resolved",
                    "data": {"memory_id": memory["id"]},
                    "evidence_ids": [*memory["evidence_ids"], reply_id],
                }
            )
    if interpretation.response_mode == "decline_confirmation":
        events.append(
            {"kind": "protected_redirect", "data": {}, "evidence_ids": [participant_message_id, reply_id]}
        )
    if review.stance_action in {"reconsider", "move"} and state["stance_changed"]:
        for old in active_memory(result):
            if old.get("owner") == "character" and old.get("depends_on_decision"):
                old.update(status="resolved", resolved_by=reply_id, withdrawal=True)
                events.append(
                    {
                        "kind": "commitment_withdrawn",
                        "data": {"memory_id": old["id"]},
                        "evidence_ids": [*old["evidence_ids"], reply_id],
                    }
                )
    existing = {
        (" ".join(m["text"].casefold().split()).rstrip(".!?"), m.get("depends_on_decision", False))
        for m in active_memory(result)
        if m.get("owner") == "character" and m["kind"] == "commitment"
    }
    for commitment in review.commitments:
        key = (" ".join(commitment.text.casefold().split()).rstrip(".!?"), commitment.depends_on_decision)
        if key in existing:
            continue
        existing.add(key)
        memory = {
            "id": identifier(),
            "kind": "commitment",
            "owner": "character",
            "text": commitment.text,
            "depends_on_decision": commitment.depends_on_decision,
            "status": "agreed",
            "evidence_ids": [reply_id],
            "supersedes": [],
            "superseded_by": None,
        }
        result["memories"].append(memory)
        events.append({"kind": "commitment", "data": memory, "evidence_ids": [reply_id]})
    result["proposal"] = interpretation.proposal
    result["assessments"] = [a.model_dump() for a in interpretation.assessments]
    result["stance"] = review.stance
    if review.stance_action == "move":
        result["stance_changed"] = True
    elif review.stance_action == "reconsider":
        result["stance_changed"] = False
    result["disclosed_fact_ids"] = sorted(set(state["disclosed_fact_ids"]) | set(review.disclosed_fact_ids))
    events.append(
        {
            "kind": "assessment",
            "data": {"proposal": interpretation.proposal, "assessments": result["assessments"]},
            "evidence_ids": sorted({x for a in interpretation.assessments for x in a.evidence_ids}),
        }
    )
    # Keep the ID list in the event format for readers of older conversations.
    observed = {**review.model_dump(), "disclosed_fact_ids": review.disclosed_fact_ids}
    events.append({"kind": "observed_reply", "data": observed, "evidence_ids": [reply_id]})
    return result, events


def public_profile(character):
    source = character.source
    return {
        "name": source.name,
        "who_they_are": source.who_they_are,
        "situation": source.situation,
        "knows": source.knows,
        "does_not_know": source.does_not_know,
        "speaks": source.speaks,
        "original_position": source.stance.position,
        "wants": source.wants,
        "initial_relationship": source.sees_the_other_person,
    }


def speaker_context(character, conversation, interpretation, permission, messages, meeting_number):
    state = conversation["state"]
    facts = private_facts(character)
    prior = {m["reply_id"]: m["request"] for m in state.get("recent_requests", [])}
    replaced = {key for update in interpretation.memory_updates for key in update.supersedes}
    current_meeting = messages[-1]["meeting_id"]
    replies = [m for m in messages if m["role"] == "assistant"]
    recent = replies[-RECENT_EXCHANGES:]
    if interpretation.intent in {"recap", "correct"}:
        # Include the opening exchanges as well as the latest proposal. A
        # follow-up about "today" can otherwise miss the first revision.
        earlier = [m for m in replies[:-RECENT_EXCHANGES] if m["meeting_id"] == current_meeting]
        recent = earlier[: MEETING_CONTEXT_LIMIT - RECENT_EXCHANGES] + recent
    prior_requests = []
    if interpretation.intent in {"recap", "correct"}:
        # Keep the participant's actual offers distinct from the character's
        # later requests or paraphrases of those offers.
        prior_requests = [
            prior[m["id"]] for m in replies if m["meeting_id"] != current_meeting and m["id"] in prior
        ]
    change = interpretation.relationship_change
    relationship = (
        state.get("relationship", {}).get("direction", "initial") if change == "unchanged" else change
    )
    relevant = (
        interpretation.intent in {"negotiate", "recap", "clarify"}
        or interpretation.requested_stance != "maintain"
        or permission["allowed_stance_actions"] == ["reconsider"]
    )
    profile = public_profile(character)
    if not relevant:
        profile.pop("original_position")
    if interpretation.intent in {"social", "redirect"}:
        profile.pop("wants")
    # Never give the speaker raw participant guesses or source private rules.
    return {
        "profile": profile,
        "new_participant_tasks": [
            u.participant_task.public() for u in interpretation.memory_updates if u.participant_task
        ],
        "intent": interpretation.intent,
        "relationship_now": relationship,
        "follow_up_goal": interpretation.follow_up_goal,
        "participant_name": conversation["participant_name"],
        "meeting_number": meeting_number,
        "current_stance": state["stance"],
        **(
            {"return_to_position": character.source.stance.position}
            if permission["allowed_stance_actions"] == ["reconsider"]
            else {}
        ),
        **(
            {
                "current_proposal": interpretation.proposal,
                **(
                    {"negotiation_requirements": character.source.stance.moves_when}
                    if (
                        interpretation.negotiation_detail == "terms"
                        or permission["stance_gate_satisfied"]
                        or "reconsider" in permission["allowed_stance_actions"]
                    )
                    else {}
                ),
            }
            if relevant
            else {}
        ),
        "memory": [
            m
            for m in active_memory(state)
            if m["id"] not in replaced
            and not (m.get("depends_on_decision") and "reconsider" in permission["allowed_stance_actions"])
        ],
        "current_updates": [
            {"kind": u.kind, "text": u.text, "status": u.status}
            for u in interpretation.memory_updates
            if u.kind in {"claim", "goal"}
        ],
        "accepted_character_replies": [
            {
                "id": m["id"],
                "content": m["content"],
                "request": prior.get(m["id"]),
                "same_meeting": m["meeting_id"] == current_meeting,
            }
            for m in recent
        ],
        "request": interpretation.safe_request,
        **({"previous_meeting_participant_requests": prior_requests} if prior_requests else {}),
        "public_redirect": interpretation.public_redirect
        if interpretation.response_mode == "decline_confirmation"
        else None,
        "negotiation_detail": interpretation.negotiation_detail,
        "response_mode": interpretation.response_mode,
        "allowed_private_facts": [
            {"id": x, "fact": facts[x].fact, "previously_shared": x in state["disclosed_fact_ids"]}
            for x in permission["allowed_private_fact_ids"]
            if interpretation.response_mode != "decline_confirmation"
            and (x not in state["disclosed_fact_ids"] or x in interpretation.revisit_fact_ids)
        ],
        **permission,
    }
