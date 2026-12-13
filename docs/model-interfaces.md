# Model interface options

Started 10 December 2026. The user selected separate structured contracts per model role and the call lifecycle described below. Implementation and exact request/response schemas remain pending. [System baseline](system-design.md); [selected hybrid loader](character-loading-options.md).

## Issue

The interpreter, speaker, and reviewer need clear boundaries. The application must understand their outputs, validate evidence and permissions, and commit only accepted outcomes. A plausible reply or valid JSON alone does not establish that an agreement or disclosure is justified.

The interface should remain usable for unseen characters without adding a new field for every private fact or stance condition. Character-specific content belongs in data with stable IDs and source references.

## Options and tradeoffs

| Option | Approach | Benefit | Cost or risk |
|---|---|---|---|
| Free-text handoffs | Each stage writes prose for the next stage/application to interpret | Fast prototype; expressive | Hard to validate, automate, and distinguish a proposed action from an actual outcome |
| Shared JSON object | Each stage returns the same broad state/result structure | Uniform handling; easy initial schema sharing | Unused fields, broader update surface, and accidental overwrites; requires careful role-specific filtering and write restrictions |
| Role-specific typed contracts (selected) | Separate structured outputs for interpretation, dialogue, and review; application applies narrowly permitted changes | Clear ownership, validation, and debugging; supports exact evidence references | More schemas and versioning; overly rigid schemas can omit valid cases unless uncertainty and unsupported inputs are represented |

No option permits the model to directly execute SQL or edit character rules. Structured output versus function-call arguments is a later transport choice; either still requires application authorization and validation. Ordinary structured responses are the simpler starting proposal for stages that do not need to call external tools.

## Selected boundaries

| Stage | Input | Output |
|---|---|---|
| Character loader (new sheet/version) | Parsed source sheet, normalization instructions, output schema | Structured character definition and source-linked rules; code validates before storage |
| Interpreter | Role instructions, character rules, current state revision, original user message, relevant evidence | Claims/proposals/corrections, condition assessments, and proposed updates with source IDs; explicit uncertainty |
| Application control | Proposed updates plus source rules and evidence | Validated state proposal and permitted actions/facts for the speaker; no model call required for exact checks |
| Speaker | Filtered character/context view, current stance, permitted actions, allowed facts | Candidate reply text in a small structured envelope; no direct state writes |
| Reviewer | Draft reply, original user message, source rules, evidence, and permitted actions | Pass/revise result, specific violations with references, and observations of actual decisions/disclosures expressed in the draft |
| Application commit | Accepted reply and validated, reconciled changes | One atomic update of reply, events, disclosures, and current state |
| Meeting-record generator (meeting end) | Accepted meeting evidence, boundary/checkpoint, audience-appropriate state | Actual disclosures, ending stance, and supported reasons |

Normal participant turns use three model calls: interpreter, speaker, reviewer. Application decision checks and database writes use code. Sheet normalization runs once per new sheet/version; a meeting record is generated at each meeting's end. The same underlying model may serve all roles. Repairs/retries may add calls; their exact policy remains open.

The reviewer does not accept the interpreter's conclusions as proof. Its observations must also be validated. Speaker declarations about what it disclosed are not authoritative; the actual reply must be checked.

Use a shared application-owned envelope for request/turn ID, character version, state revision, and contract version. Keep the business payload different per role. These IDs should not depend on a model inventing them. Exact field schemas are pending detailed design.

## Validation requirements

- Structural: expected fields, types, enums, and supported contract version.
- References: cited messages/rules/facts exist and belong to the correct conversation and character version.
- Authority: changes only touch fields permitted for that stage; never-share facts cannot be unlocked.
- Evidence: interpretation is supported by the cited content; a valid reference alone does not prove the claim.
- Consistency: current proposal, assessed conditions, allowed action, and actual response agree.
- Revision: proposals based on a stale state cannot overwrite newer state.
- Completeness: provider errors, refusals, and truncated responses are distinct from a valid empty/no-change result.

Allow uncertain or unsupported assessments instead of forcing false certainty. Prefer bounded typed operations such as record_claim, revise_proposal, or assess_condition over arbitrary JSON paths. These names illustrate the approach; they are not finalized API enums.

Keep arrays of rule/fact IDs and evidence objects generic so the contracts accommodate different characters. Do not create fixed fields such as layla_fallback_ok or daniel_fund_unlocked.

## Cost and limitations

Schema validation itself does not require another model call. Structured payloads add tokens; invalid or semantically incorrect outputs can require bounded retries. This interface choice does not add calls beyond the selected interpreter/speaker/reviewer sequence by itself.

Strict schema adherence prevents many format errors but does not prove correct interpretation, confidentiality, or factual accuracy. Preserve the semantic review and scenario evaluation described in the system baseline. See [Structured Outputs documentation](https://developers.openai.com/api/docs/guides/structured-outputs).

## Next design work

Compare [decision-rule designs](decision-rules.md), then specify concrete request/response schemas consistent with the chosen policy. Use one worked turn: Layla receives the missing training safeguard after restart. Show proposed updates, application permissions, candidate reply, review result, and final database changes. Then exercise a blocked disclosure case to verify the same interfaces handle refusal without inventing progress.
