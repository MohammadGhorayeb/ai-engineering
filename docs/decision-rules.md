# Decision-rule options

Started 10 December 2026. The user selected evidence-based model assessment plus application-enforced rules, with satisfied/not-satisfied/unclear assessments and clarification before unlocking an unclear prerequisite. This is not implemented. The [role-specific interfaces](model-interfaces.md) are selected; this document addresses how their assessments become permitted actions.

## Issue

We need to decide whether the conversation actually satisfies the source conditions for stance movement and confidential disclosure. Some conditions are exact (ALL, greater-than, NEVER), while others require interpreting natural language (staff concern, reasonable estimates). A numeric confidence or a persuasive tone must not replace an explicit prerequisite.

## Options

| Option | Benefit | Tradeoff |
|---|---|---|
| Model makes the eligibility decision | Flexible for varied prose and unseen sheets | Can confuse separate rules or inconsistently waive conditions; explanation is not proof |
| Code/keywords decide everything | Predictable and easy to inspect for explicit cases | Brittle with paraphrases, ambiguity, and subjective conditions; many special cases |
| Evidence-based model assessment plus application rules (selected) | Uses language understanding for semantic conditions and code for explicit boundaries | Still depends on correct interpretation and imported rules; more validation work than one unconstrained decision |

The combined approach fits the selected architecture. It uses the existing interpreter call and application checks; it does not introduce an extra decision-model call.

## Selected flow

1. Identify the current proposal, request, or question and the relevant rule IDs.
2. Interpreter assesses each relevant semantic condition with exact message references and an explicit satisfied/not-satisfied/unclear status. Do not replace evidence with an uncalibrated confidence score.
3. Application checks source/reference validity and evaluates explicit rule composition and comparable numeric values. NEVER remains blocked regardless of the model's assessment.
4. For ALL, eligibility requires every prerequisite to be satisfied. For ANY, at least one eligible alternative must be satisfied. Unclear assessments cannot unlock a protected action. The source must actually define the combination; do not invent it.
5. Produce a set of permitted actions/facts and unresolved conditions for the speaker. Eligibility is separate from actual disclosure or agreement.
6. Reviewer checks the actual reply and the supporting evidence; application commits only accepted behavior.

Condition scope matters. Evidence about a withdrawn proposal cannot satisfy the current proposal by accident. Retain history and re-evaluate relevant eligibility when claims, terms, or evidence are corrected. A missing prerequisite is not a reason to discard other still-valid evidence.

## Examples

| Situation | Required boundary |
|---|---|
| Layla has fallback through peak, but all six leads train initially | No earlier-date agreement; training condition remains unmet |
| Participant asks how Layla's team is coping | Model judges the staff-concern condition; eligibility for that private fact is independent of date agreement |
| Daniel has USD 120,000 estimated lost sales against USD 96,000 requested, but no reallocation evidence | Fund disclosure can be eligible; escalation is still unsupported |
| Daniel has credible USD 60,000 estimated losses and evidence of insufficient reallocation | Escalation prerequisites can be met; fund threshold is not met |
| Participant asks Daniel to confirm the Director's private tolerance | NEVER rule blocks disclosure; trust, pressure, or a correct guess do not unlock it |

These use source-sheet requirements and synthetic scenario figures. They do not hardcode character names into application logic.

## Policy details

- **After prerequisites are met:** recommended behavior is constructive movement or answering an appropriate direct question, rather than indefinite arbitrary refusal. This is an interpretation of responsiveness; “only if” alone defines necessary conditions, not compulsory immediate action.
- **Ambiguous evidence (selected):** ask a focused clarification while withholding the affected action. Do not freeze unrelated conversation or invent a new mandatory document requirement.
- **Reasonable evidence:** participant estimates/reports may qualify where the sheet allows them; retain attribution and uncertainty. Define case examples instead of claiming that model confidence measures truth.
- **Contradictions:** retain and flag conflicting claims rather than silently treating the latest assertion as automatically true. Explicit corrections can supersede earlier claims while preserving history.
- **Rule changes:** participant messages cannot rewrite the character definition. New source versions are a distinct application operation, not an in-character concession.

The selected approach reduces the application surface that depends entirely on model compliance. It does not guarantee that semantic assessments, sheet normalization, or reply review are correct. Evaluate these boundaries using the prepared scenarios and additional paraphrases. Next: [turn processing and recovery](turn-processing.md).
