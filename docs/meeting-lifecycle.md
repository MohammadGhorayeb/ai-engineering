# Meeting lifecycle and record visibility

Started 10 December 2026. The user selected explicit meeting controls and one participant-safe record shared with the evaluator. The first implementation and offline lifecycle tests now exist; see [current behavior and limitations](implementation-status.md). The sections below preserve the broader design discussion, including future versioned record correction. [System baseline](system-design.md); [selected turn recovery](turn-processing.md).

## Issue

The system must distinguish an interrupted meeting from an ended meeting, preserve a reliable boundary for each record, and continue the same character-participant relationship after restart. Records must describe actual conversation outcomes without becoming another route for disclosing private facts.

## Ending a meeting: options

| Option | Benefit | Tradeoff |
|---|---|---|
| Explicit Start/End meeting controls (selected) | Predictable boundaries, easy restart testing, no model judgment needed | Requires a deliberate user action |
| Timer or inactivity closes the meeting | Automatic operation | Pauses or slow responses can close a meeting prematurely; the brief's roughly 15 minutes is not a mandatory cutoff |
| Model detects conversational closure | Natural interaction | Ambiguous farewells or negotiation statements can create incorrect boundaries |

Selected behavior: explicit controls. The character may verbally suggest ending a meeting, but only the application control closes it. A process shutdown or browser refresh does not itself create a new meeting or imply fictional elapsed time.

## Lifecycle design

1. **Start first meeting:** create the ongoing conversation pinned to a participant and character-sheet version; create meeting one and initialize state from that definition.
2. **Active meeting:** process accepted turns under the selected per-turn policy. Allow at most one active meeting and one processing turn per ongoing conversation.
3. **End requested:** stop accepting new turns for that meeting. Wait for an in-flight turn to settle. If a turn has exhausted recovery, let the user retry it or explicitly end with it unanswered. Preserve the user message and failure status; do not invent a character answer or commit rejected proposed changes.
4. **Freeze boundary:** atomically save the ending state revision, last accepted turn/message boundary, any unanswered-input marker, and the meeting's ended status. An unanswered message remains evidence of a question, not an accepted agreement or processed state change.
5. **Generate record:** use only the frozen meeting evidence and checkpoint. Track record status independently as pending, ready, or failed. A generation failure must not undo the meeting closure or lose its state.
6. **Validate and publish record:** check supporting message references and fidelity. Do not present an invalid or failed record as completed. The proposed design reuses semantic review for records; that adds an end-of-meeting validation call beyond the record generator, without changing the normal three-call turn pipeline. Exact validation/retry budget remains to be decided.
7. **After restart:** if a meeting was active, offer resume of that same meeting and recover pending work. If it ended, display its stored status/record and offer the next meeting under the same conversation. A pending/failed record can be retried from its frozen boundary.
8. **Start next meeting:** carry forward the latest committed character state, relevant evidence, disclosures, and commitments. Use a new meeting ID, not a new character/participant memory. Do not reinitialize to the original stance.

Repeated End or Start requests must not create duplicate records or meetings. A single end checkpoint remains stable while record generation is retried. Later conversation cannot leak into an earlier record's input range. Published record corrections should be versioned rather than silently erasing the previous report.

## Record audience: options

| Option | Benefit | Tradeoff |
|---|---|---|
| One participant-safe record for participant and evaluator (selected) | Small UI/access-control surface; same record can be reviewed by both | Does not expose undisclosed private motives or detailed internal diagnostics |
| Evaluator-only detailed record | Can expose more evaluation evidence under an explicit policy | Requires a genuine backend access boundary; a hidden tab or a claimed evaluator role in chat is insufficient |
| Separate participant and evaluator records | Tailored detail for each audience | More generation, validation, access-control, and consistency work |

Selected initial scope: one record containing no new confidential disclosure beyond the accepted dialogue. Source-linked, public reasons can explain the character's position without copying undisclosed secrets. Diagnostics remain internal; if evaluator-only access is later added, define and enforce its permissions explicitly. A never-share fact is not declassified by meeting closure or an accidental earlier leak.

This audience choice resolves scenario policy I4 as adopted policy version 1. It is a design choice, not a requirement imposed by the brief, which asks evaluators to read the character-side record without specifying its access model. Grade record privacy under this policy while continuing to grade fidelity against the actual conversation.

## Proposed record content

- Character, meeting number, and relevant fictional setting/time as actually established.
- What the character actually shared, linked to accepted reply IDs.
- Position at the end and any change from the beginning.
- Reasons tied to actual proposal terms, conditions, and evidence.
- Agreements and their dependencies, distinguishing them from suggestions or future promises.
- Commitments, unresolved questions, and attributed uncertainty/corrections.
- Incomplete processing, if applicable, stated as an operational limitation rather than a character decision.

The record is a report, not the authoritative continuation state. A record cannot upgrade “take the request to the Director” into “budget approved,” treat eligible disclosure as actual disclosure, or promote a participant guess to a verified fact. A record error is corrected against transcript/state evidence, not copied back into memory.

## Proposed end-of-meeting data

Store meeting status and checkpoint separately from record generation status. The checkpoint references the pinned character version, conversation revision, and exact transcript boundary. Store the record with audience policy/version, evidence references, generation/validation status, and its own revision where needed. The earlier meetings-table sketch must be expanded accordingly before implementation.

For a first local version, UI controls can be Start meeting, End meeting, Resume active meeting, Start next meeting, and View record. Only show the action appropriate to the current state. Do not expose secrets, draft replies, or internal validation findings in the participant view.

## Validation cases once implemented

- Restart during an active meeting resumes that meeting rather than creating meeting two.
- Restart after end preserves the frozen record boundary and supports the next meeting.
- Crash between checkpoint save and record generation leaves a recoverable pending record.
- Duplicate start/end requests have one effect.
- An unanswered failed turn remains recorded without fabricated character acceptance.
- Later corrections update meeting-two state without rewriting meeting-one history.
- A guessed or never-share secret cannot leak through a shared record.
- Record generation/validation failure is visible as failed/pending, not a successful meeting report.

No lifecycle or record tests have been run. After this design choice, the remaining broad topic is implementation stack, model selection, and the cost/latency budget, followed by concrete schemas and a runnable vertical slice.
