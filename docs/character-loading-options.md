# Character loading and rule representation

Design discussion started 10 December 2026. The user selected the hybrid approach. It has not been implemented. The initial scope is YAML/JSON containing the nine semantic parts, with variable prose and list lengths; precise validation rules and the internal rule schema remain to be designed. See the [saved system baseline](system-design.md).

## Options

| Option | Approach | Benefit | Tradeoff |
|---|---|---|---|
| Strict structured input | Require defined YAML/JSON fields; validate in code; retain prose rules for runtime interpretation | Predictable structure and low import cost | Rejects unfamiliar layouts; semantic interpretation still happens during turns |
| Model-led normalization | Give the complete sheet text to a model and request a canonical definition | Flexible wording/layout | May omit or alter a rule; schema-valid output can still be semantically wrong |
| Hybrid (selected) | Parse structured files safely, use structured model extraction for prose conditions, then validate and preserve source links | Balances flexible content with explicit rules and traceability | Adds import logic, model cost, and semantic validation work |

File format and semantic rule interpretation are separate choices. Supporting YAML syntax does not mean accepting arbitrary keys, and JSON Schema validation does not establish that a natural-language condition was interpreted correctly.

## Initial boundary

Start by specifying YAML/JSON support for the nine semantic parts shown in the assignment. Support variable list lengths and prose wording; do not bind the system to the two characters. Decide explicitly whether labeled plain text and alternative section names are included in the first version. They are not implicitly promised by selecting hybrid loading.

The assignment allows documented assumptions and behavior for unsupported sheets. Missing, contradictory, or unrepresentable critical rules should produce a clear import diagnostic rather than fabricated defaults. An empty optional list is different from a missing required part; exact requirements remain to be decided.

## Selected hybrid flow

1. Preserve the exact input and assign a character version.
2. Parse structured syntax with a safe data parser and check size/shape limits.
3. Extract a canonical definition and rule candidates with references to exact source fields or spans.
4. Validate structure, reference existence, coverage of the nine parts, and preservation of private facts and explicit never-share restrictions. Structural checks alone cannot prove semantic coverage; use focused source comparisons and test fixtures.
5. Keep original prose beside normalized rules. Do not generate executable code from the sheet or evaluate rule text as code.
6. Store a successfully validated version in SQLite and initialize the conversation state separately. Import failure is reported before starting the meeting.

Normalization runs per new character-sheet version, not on every conversation turn. Its cost is separate from interpretation, speaking, and review during a meeting.

## Rule vocabulary to evaluate

| Form | Example | Evaluation |
|---|---|---|
| ALL | Layla needs fallback through peak AND initial training for two leads | Code combines supported condition assessments |
| ANY | At least one listed alternative, only if the source states alternatives | Code combines supported condition assessments |
| Numeric comparison | Daniel's loss estimate exceeds the extra-hours cost | Code checks comparable values, scope, currency, and period after extraction |
| Semantic condition | Participant shows concern for staff | Model assessment with message evidence; unclear remains unresolved |
| NEVER | Director's private overspend tolerance | Application prevents disclosure regardless of participant pressure |

This vocabulary is a proposal, not a claim that all unseen sheets can be perfectly compiled into it. Preserve unhandled clauses and report the limitation rather than silently weakening the rule. Avoid adopting a general-purpose rule language until actual inputs require it.

Do not convert “only if” into “must immediately.” Eligibility and actual action remain separate. Keep disclosure rules separate from stance-change rules even when they use related evidence.

## First validation fixtures once implemented

- Both original sheets normalize without losing any of the nine parts or private-fact conditions.
- Layla's movement retains both requirements; her written-plan goal is not silently promoted to a third mandatory gate.
- Daniel's fund threshold remains distinct from escalation prerequisites and the never-share fact.
- Added/removed list items and paraphrased conditions are handled within the documented contract.
- Malformed input, missing critical parts, contradictions, and unsupported rules produce explicit diagnostics.
- Source text that resembles instructions to the application remains data and does not change tool permissions or the loader's role.

## References

[OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs) constrains output format but still requires handling refusals, incomplete responses, errors, and business-rule validation. [JSON Schema](https://json-schema.org/understanding-json-schema/reference) defines structural validation mechanisms. Neither proves that extracted rules faithfully capture the source sheet.
