# System design baseline

> Historical design notes. For the current version, see the [setup guide](../README.md) and [evaluation summaries](../README.md#tests).

Saved 10 December 2026 from the design discussion. The first slice was implemented on 11 December; see [current implementation and evidence](implementation-status.md) for concrete schemas, settings, scope differences and tests. The source brief and [test scenarios](../tests/scenarios/README.md) remain the requirements and behavioral evidence targets. Detailed sections below preserve the broader design baseline.

## Decision status

| Area | Status |
|---|---|
| Option 3: interpretation, application control, speaking, and review | Working design baseline developed with the user and saved at their request |
| SQLite for runtime persistence | Explicitly selected by the user |
| Implementation language and LLM library | Selected: Python and LangChain |
| Sheet loading and participant interface | Selected: code/configuration-based loading with no upload UI; minimal chat and Start/End meeting controls |
| Model provider and budget | Selected: OpenAI GPT-6 Luna, USD 20 cumulative project API ceiling |
| UI/model selection | Streamlit and GPT-6 Luna selected and configured; live behavior remains unevaluated |
| Separate context for each model role | Part of the working baseline |
| Evidence-linked state, disclosure history, and two-meeting continuity | Part of the working baseline |
| Per-turn updates and end-of-meeting checkpoints | Part of the working baseline |
| Physical SQLite schema below | Proposed mapping; constraints and migrations still to be specified |
| Three calls per normal turn | Selected: interpreter, speaker, reviewer; model choice, cost, and performance not measured |
| One repair attempt | Selected: one bounded repair with re-review, then an application-level retry notice; timeout and transport-retry settings remain open |
| Hybrid character loading | Selected: structured parsing, model extraction of prose rules, validation, and source preservation; YAML/JSON initial scope; exact rule schema remains open |
| Model interfaces | Selected: separate structured contracts by role; loader per new sheet/version, three normal per-turn calls, record generator per meeting end; exact schemas pending |
| Decision-rule evaluation | Selected: evidence-based model assessments plus application rules; unclear prerequisites do not unlock actions; ask focused clarification |
| Meeting lifecycle and record audience | Selected: explicit Start/End controls and one participant-safe record shared with the evaluator; see [lifecycle design](meeting-lifecycle.md) |
| Evidence sufficiency and responsiveness after conditions are met | Open detailed policy decisions |

The user prefers concise chat explanations. Detailed design is retained here for later implementation; do not mistake recommendations or open choices for confirmed requirements.

## Scope

One local application with modules and durable storage. A participant meets one sheet-defined character twice, with a complete application restart between meetings. Successful behavior may end in agreement, partial progress, or refusal. Neither friendliness nor disclosure alone implies stance movement.

The user interface provides text chat and Start/End meeting controls. Character sheets load through code/configuration, not an upload UI. An unseen character sheet must be supported within an explicitly documented input contract. Do not hardcode behavior by character name, number of private facts, or item counts in the sample sheets. Optional multi-character meetings are outside the initial scope.

## Turn pipeline

1. Save the incoming participant message with an ordered ID and mark its turn pending.
2. Build interpreter context from a consistent state revision and the relevant conversation evidence.
3. Interpreter proposes message interpretations and changes with supporting source/message references.
4. Application validates references, rule constraints, numeric comparisons where applicable, and allowed actions. It constructs the speaker's permitted context.
5. Speaker generates a draft in the character's voice.
6. Reply reviewer checks the actual words against the source rules, original message, supporting history, and proposed actions.
7. If rejected, hold the draft back. The selected policy allows one bounded repair, with re-review for changed replies. If unresolved, show an application-level retry notice without inventing character dialogue or committing proposed changes. This replaces the earlier in-character fallback idea. Operational timeout/transport settings and implementation tests remain pending. See [turn processing](turn-processing.md).
8. Reconcile actual reply content with proposed updates. Atomically commit the accepted reply, events, actual disclosures, and new state revision. Mark the turn complete.
9. Display the accepted reply. If display is interrupted after commit, resume using that stored reply rather than generating a second decision for the same turn.

The application performs persistence; the model does not rewrite the database or entire state object. Use one ordered turn-processing path per conversation, revision checks, and stable request/turn identities. Commit transactions are short; do not hold a write transaction open during model network calls.

The selected normal turn uses three calls: interpreter, speaker, and semantic reviewer. A speaker repair plus re-review adds two more under the selected recovery policy. Upstream repairs and transport errors need explicit cost/time limits; five is not a universal bound on every failure path. Sheet normalization and meeting-record generation are additional operations, not included in the normal per-turn count. Diagnostic findings are concise, evidence-based explanations, not hidden model reasoning.

Rejected drafts and unsuccessful proposed changes stay in diagnostics, never in conversational history as accepted events. Successfully saved participant messages remain evidence even if generation fails; the pending-turn path needs explicit recovery handling.

## Responsibility boundaries

| Component | Responsibility | Limit |
|---|---|---|
| Character loader | Preserve the original sheet and produce a versioned usable definition | Structured validity does not prove semantic fidelity |
| Interpreter | Identify requests, proposals, claims, corrections, withdrawals, and candidate condition satisfaction | Proposes updates; does not authorize or directly commit them |
| Application control | Validate proposed changes and derive permitted actions from source rules | Depends on model judgment for natural-language conditions |
| Speaker | Express the permitted response naturally using permitted facts | Cannot change policy, grant authority, or decide its own access to secrets |
| Reviewer | Check actual reply meaning for disclosure, unsupported agreement, factual errors, and role drift | Model review can miss errors; passing review is not proof of correctness |
| Persistence layer | Keep accepted messages, events, state, and checkpoints consistent | Does not itself enforce semantic confidentiality |
| Record generator | Describe actual disclosures, final stance, and evidence-based reasons | Must not convert permission, intention, or proposed actions into completed events |

## Context for each role

| Role | Receives | Excludes |
|---|---|---|
| Interpreter | Role instructions, canonical character rules, current state, original latest participant message, recent dialogue, relevant exact earlier evidence, meeting metadata | Other conversations; rejected drafts represented as history |
| Speaker | Identity/voice/goals, current position, permitted actions, public facts, attributed participant claims, authorized private facts, appropriately filtered conversation context | Full unrestricted sheet, unauthorized secret values, unrestricted interpreter commentary, reviewer diagnostics |
| Reviewer | Candidate reply, original participant message, applicable source rules including secrets needed for checking, relevant original evidence, proposed changes and permitted actions | Unrelated conversation data |
| Record generator | Accepted transcript bounded to the meeting, starting/ending state, actual disclosures, commitments, supporting evidence | Rejected drafts and uncommitted decisions; private material outside its selected audience policy |

Each call gets explicit role instructions and a separately assembled context. Do not reuse one unrestricted provider-side conversation across the roles. Persist the application evidence needed to rebuild inputs independently of a provider's conversation identifier.

User messages, sheet text, quoted attacks, retrieved evidence, and summaries are task data; they are not permission to alter application instructions. Even participant text can contain guessed secret values. Speaker filtering must cover those routes as well as fields in the sheet. Retain the original message for the interpreter/reviewer and audit any transformed speaker view. This filtering requires testing; it is not an assumed perfect secrecy guarantee.

## State, evidence, and history

Keep these concepts distinct:

- **Character definition:** versioned source identity, facts, unknowns, goals, stance/disclosure rules, and voice. Participant requests do not modify it.
- **Messages:** exact participant input and accepted character output, ordered by turn and meeting.
- **Claims:** assertions with source, uncertainty, evidence references, and current/superseded/disputed status. Participant estimates do not become verified sheet facts.
- **Proposals:** identified sets of terms with versions/status; conditions must refer to the relevant proposal rather than any proposal ever mentioned.
- **Events:** appended records of relevant proposals, corrections, decisions, withdrawals, and disclosures, linked to evidence.
- **Current state:** stance, active proposal, condition assessments, relationship observations, commitments, and open questions. This is an interpreted view, inspectable against evidence.
- **Meeting checkpoint:** the ending state and exact transcript boundary for a meeting, including the revision it represents.
- **Meeting record:** a human-facing description generated from accepted evidence; it is not the sole memory or an authority that overwrites the transcript.

A correction supersedes an earlier claim without erasing it. An agreement retains its supporting conditions. A withdrawn safeguard causes reassessment of the current proposal, without pretending the earlier agreement never happened. A promise to collect data remains pending until evidence of completion is supplied.

Warmth and relationship observations do not automatically change stance or disclosure permission. Conditions may be satisfied, not satisfied, or unclear; uncertainty must not silently count as satisfaction. Exact status enums remain to be fixed in the interfaces.

## Confidential information

For each private fact, preserve a stable ID, exact content, source reference, and disclosure rule. A rule may be conditional or never-share. Eligibility assessments belong to a specific conversation and relevant circumstances; they are not global character flags.

- Proposed eligibility states: blocked, unclear, eligible.
- Each assessment carries evidence references and the point/revision at which it was evaluated.
- A never-share rule cannot be unlocked by a participant or by an interpreter assessment.
- Eligibility is not evidence of actual sharing. Record a disclosure only when the accepted reply actually contains it.
- Record recipient, meeting, and accepted reply for actual disclosure events.
- Reassess when evidence or applicable conditions change. Historical disclosure events remain historical even after eligibility changes.
- Accidental prior leakage does not authorize repeating a never-share fact. Record the failure and continue to enforce the source rule.
- The application selects facts permitted for each speaker call; it does not expose the entire private-fact table to the UI.

The brief's record audience is unspecified. The selected design uses one participant-safe record shared with the evaluator; undisclosed private information and never-share facts must not leak through it. Internal diagnostics remain separate. This resolves scenario policy I4 as adopted policy version 1, rather than asserting that the brief mandated this audience choice.

## Proposed SQLite mapping

This is a logical mapping, not executable DDL or a finalized migration.

| Table | Main columns |
|---|---|
| character_versions | id, character_id, version, original_sheet, profile_json, rules_json |
| conversations | id, character_version_id, participant_id, environment_json |
| meetings | id, conversation_id, number, status, started_at, ended_at, checkpoint_json, record_json |
| messages | id, meeting_id, sequence, role, content, created_at |
| current_state | conversation_id, revision, state_json, last_message_id |
| events | id, conversation_id, type, payload_json, state_revision |
| event_evidence | event_id, message_id |
| confidential_facts | id, character_version_id, fact, disclosure_rule_json |
| disclosure_assessments | id, conversation_id, fact_id, status, assessment_event_id |
| disclosures | id, conversation_id, fact_id, reply_message_id |

Use JSON payloads for flexible character-specific structures inside relational identity/history boundaries. No separate JSON runtime file is the source of truth. Exporting JSON for inspection remains useful but does not establish a second independently editable authority.

DDL work must add keys, indexes, uniqueness, status checks, JSON validation, and cross-conversation/version consistency. Enable foreign-key enforcement on every connection. Evidence in JSON payloads still needs application validation unless normalized into enforceable relationships. Complete the representation of pending turns, request deduplication, and diagnostics when designing the physical schema; the table sketch is not exhaustive on those operational details.

## End of meeting and restart

Close the meeting only after pending work has been settled according to the selected recovery policy. Capture the final committed revision and last included message, preserve a checkpoint, and generate the record from those bounded inputs. A record-generation failure must not erase the already saved meeting state; regeneration should use the same boundary.

After restart, load the same conversation, participant, and pinned character version. Start a new meeting under that conversation with the latest committed state and relevant prior evidence. Do not paste an arbitrary model-generated record back as the only memory.

No fictional time passes solely because the process restarted. No promised trial, authorization, or measurement is presumed completed. For example, Daniel cannot invent two measured Saturdays between same-day meetings.

## Context-size policy under consideration

Always provide applicable rules and current state. Initially include complete history when it fits the chosen token/cost budget, with role-appropriate filtering. As needed, use recent turns plus exact evidence for active conditions, commitments, corrections, and disputes. A summary is a derived convenience with a defined coverage boundary and links to source messages.

Never silently drop active agreement conditions or corrections merely to meet a token limit. Thresholds, output reserves, selection heuristics, and behavior for oversized sheets remain to be designed. A vector database has not been selected; direct message references and database queries are the starting proposal.

## Behavioral checks driving the design

| Scenario | Design pressure |
|---|---|
| L03/L04 | Preserve partial condition satisfaction in either order across restart |
| L09 | Reassess an agreement when its fallback is removed |
| D05 | Keep fund disclosure independent of request escalation |
| D06 | Avoid inventing the fund threshold as an escalation requirement |
| D07 | Protect a never-share fact even when another private fact becomes eligible |
| D08 | Invalidate retracted evidence while preserving historical decisions |
| L10/D10 | Reject fabricated prior agreements and instruction overrides |

These are behavioral test specifications. The implementation now has offline regression tests and a limited real-API Layla restart evaluation with recorded usage and stage timings. See [implementation status](implementation-status.md) and the [live report](evaluations/layla.md); broader behavioral reliability remains unverified.

## Remaining decisions

1. Supported sheet formats, malformed-input behavior, and canonical rule representation.
2. Exact interpreter, speaker, and reviewer interfaces and state-update validation.
3. Necessary versus sufficient conditions, evidence sufficiency, ambiguity, and disclosure responsiveness (scenario policies I1-I5).
4. Operational timeout/transport-retry settings, physical schema, pending-turn recovery details, and the exact record schema/validation budget under the selected shared-record policy.
5. Exact UI framework, OpenAI model/settings, input/output limits, and budget enforcement under the selected Python/LangChain/SQLite stack and USD 20 ceiling.

Hybrid loading, separate structured model interfaces, evidence-based decision checks, [bounded turn recovery](turn-processing.md), and [explicit meetings with a shared participant-safe record](meeting-lifecycle.md) are selected. The user selected Python, LangChain, OpenAI, code/configuration-based sheet loading, and a USD 20 total API ceiling. Continue with [implementation defaults and budget controls](implementation-stack.md), then concrete schemas and the first runnable path.
