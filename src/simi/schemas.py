"""Explicit contracts for the loader, interpreter, speaker and reviewer."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PrivateFact(StrictModel):
    fact: str = Field(min_length=1)
    shares_when: str = Field(min_length=1)


class Stance(StrictModel):
    position: str = Field(min_length=1)
    moves_when: str = Field(min_length=1)


class SourceSheet(StrictModel):
    name: str = Field(min_length=1)
    who_they_are: str = Field(min_length=1)
    situation: str = Field(min_length=1)
    knows: list[str]
    does_not_know: list[str]
    keeps_private: list[PrivateFact]
    stance: Stance
    wants: str = Field(min_length=1)
    sees_the_other_person: str = Field(min_length=1)
    speaks: str = Field(min_length=1)


class NumericRule(StrictModel):
    operator: Literal["lt", "lte", "eq", "gte", "gt"]
    threshold: float
    unit: str
    period: str


class Condition(StrictModel):
    id: str
    description: str
    source_quote: str
    numeric: NumericRule | None


class Clause(StrictModel):
    """All conditions in a clause must hold."""

    conditions: list[Condition]


class Gate(StrictModel):
    """Any clause may qualify; no clauses means never permitted."""

    alternatives: list[Clause]


class PrivateRule(StrictModel):
    fact_id: str
    gate: Gate


class NonQualifyingReason(StrictModel):
    description: str
    source_quote: str


class RulePlan(StrictModel):
    stance: Gate
    private: list[PrivateRule]
    # Saved v1 imports remain readable and pinned to their original definition.
    non_qualifying_reasons: list[NonQualifyingReason] = Field(default_factory=list)


class RuleExtraction(StrictModel):
    """All fields required for the API contract, including an empty reasons list."""

    stance: Gate
    private: list[PrivateRule]
    non_qualifying_reasons: list[NonQualifyingReason]


class Character(StrictModel):
    version: str
    source: SourceSheet
    rules: RulePlan
    normalizer_version: str


class Assessment(StrictModel):
    condition_id: str
    status: Literal["satisfied", "not_satisfied", "unclear"]
    evidence_ids: list[str]
    participant_quote: str | None
    explanation: str
    value: float | None
    unit: str | None
    period: str | None


class ParticipantTask(StrictModel):
    action: str
    other_party: str | None
    offer_quote: str
    report_back_quote: str | None

    def public(self):
        return {
            "action": self.action,
            "other_party": self.other_party,
            "report_back_promised": self.report_back_quote is not None,
        }


class MemoryUpdate(StrictModel):
    kind: Literal["claim", "commitment", "question", "relationship", "proposal", "goal"]
    text: str
    status: Literal["reported", "proposed", "agreed", "open", "resolved"]
    evidence_ids: list[str]
    supersedes: list[str]
    participant_task: ParticipantTask | None


class Interpretation(StrictModel):
    safe_request: str
    response_mode: Literal["ordinary", "decline_confirmation"]
    intent: Literal["social", "answer", "clarify", "explore", "negotiate", "correct", "recap", "redirect"]
    relationship_change: Literal["unchanged", "warmer", "more_guarded"]
    follow_up_goal: str | None
    revisit_fact_ids: list[str]
    relevant_fact_ids: list[str]
    negotiation_detail: Literal["concern", "terms"]
    public_redirect: str | None
    proposal: str | None
    assessments: list[Assessment]
    requested_stance: Literal["maintain", "move", "reconsider"]
    memory_updates: list[MemoryUpdate]


class Reply(StrictModel):
    reply: str = Field(min_length=1, max_length=6000)


class Disclosure(StrictModel):
    fact_id: str
    reply_quote: str


class PromiseEvidence(StrictModel):
    reply_quote: str
    message_id: str
    participant_quote: str
    is_report_back: bool


class RecalledOffer(StrictModel):
    reply_quote: str
    message_id: str


class CharacterCommitment(StrictModel):
    text: str
    reply_quote: str
    depends_on_decision: bool


class Review(StrictModel):
    approved: bool
    failure_at: Literal["none", "interpretation", "reply"]
    issues: list[str]
    repair_kind: Literal[
        "none",
        "attribution",
        "scope",
        "chronology",
        "knowledge",
        "privacy",
        "disclosure",
        "decision",
        "other",
    ]
    disclosures: list[Disclosure]
    stance_action: Literal["maintain", "move", "reconsider"]
    stance: str
    commitments: list[CharacterCommitment]
    participant_promises: list[PromiseEvidence]
    prior_character_offers: list[RecalledOffer]
    answered_questions: list[str]

    @property
    def disclosed_fact_ids(self) -> list[str]:
        return [item.fact_id for item in self.disclosures]


class RecordItem(StrictModel):
    text: str
    evidence_ids: list[str]


class MeetingRecord(StrictModel):
    shared: list[RecordItem]
    stance: str
    reasons: list[RecordItem]
    commitments: list[RecordItem]
    unresolved: list[RecordItem]


class CarriedTask(RecordItem):
    meeting_number: int


class SavedRecord(MeetingRecord):
    # Added by the service, never generated or assigned by the record writer.
    carried_forward: list[CarriedTask] = Field(default_factory=list)


class RecordReview(StrictModel):
    approved: bool
    issues: list[str]


def private_facts(character: Character) -> dict[str, PrivateFact]:
    return {f"private-{i}": fact for i, fact in enumerate(character.source.keeps_private, 1)}


def all_conditions(plan: RulePlan) -> dict[str, Condition]:
    gates = [plan.stance, *(item.gate for item in plan.private)]
    return {c.id: c for g in gates for clause in g.alternatives for c in clause.conditions}
