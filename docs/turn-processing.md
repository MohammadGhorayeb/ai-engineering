# Turn processing and recovery options

Started 10 December 2026. The user selected one bounded repair followed by re-review, then an application-level retry notice if unresolved. The first implementation and offline tests now exist; see [current behavior](implementation-status.md). It uses a 45-second timeout per request and zero automatic transport retries. The sections below preserve the original design discussion.

## Issue

Model outputs can fail validation, a reviewer can reject a draft, and API/database operations can fail. We need bounded recovery without exposing rejected text, inventing character decisions, losing input, or committing a reply twice.

## Options

| Option | Advantage | Tradeoff |
|---|---|---|
| Stop at the first failed validation | Low extra cost; simple behavior | More interruptions for recoverable output errors |
| Several bounded repair attempts | More chances to recover automatically | Higher cost and latency; extra attempts do not guarantee correctness |
| One repair, then a retry notice (selected) | Allows recovery while keeping work bounded | Some turns require explicit retry rather than continuing seamlessly |

Do not expose an unchecked draft while hoping a later reviewer will fix it. A reviewer rejection is different from the character legitimately refusing a proposal; an in-character refusal can be a successful turn.

## Selected normal path

1. Assign a stable request/turn ID, save the participant message, and mark the turn pending. Duplicate delivery of that ID must not create a second turn.
2. Process one turn at a time per conversation against a known state revision. Do not hold a SQLite write transaction open across model calls.
3. Interpret, validate permitted updates/actions, generate the draft, and review it.
4. On acceptance, reconcile proposed state with what the reply actually says. In a short transaction, save the accepted reply, corresponding events/disclosures, and new state revision, then mark the turn complete.
5. Display the saved reply. If the process stops after commit but before display, return that same reply on recovery.

The incoming user message is evidence and remains saved even if response generation fails. Uncommitted changes do not silently become current state. A turn still awaiting a valid response must be handled before subsequent turns are allowed to rely on its uncommitted interpretations.

## Recovery behavior

| Failure | Handling |
|---|---|
| Interpreter returns invalid structure or references | One targeted repair at the interpreter stage before running dependent stages; if unresolved, stop this turn with retry status |
| Reviewer rejects the speaker's wording | One speaker repair using the specific issues, then review the new draft |
| Reviewer rejects the underlying interpretation or permitted action | Do not merely rephrase the same bad decision; either repair upstream within the bounded recovery budget or stop for retry |
| Repair remains invalid | Show an application-level retry notice outside the character dialogue; retain input and diagnostics, but no invented character reply/agreement/disclosure |
| Model/API transient error | Apply a separate bounded transport-retry policy; honor rate-limit information where applicable; do not turn an error into an in-character refusal |
| SQLite commit fails | Do not display the candidate as an accepted reply; roll back the transaction and retain recoverable turn status |
| Request is repeated after successful commit | Return the stored accepted reply without applying events again |

The intended application-level notice can be brief, such as “The response could not be completed. Please retry.” Detailed provider/validation diagnostics belong outside the ordinary participant flow. A clarification about ambiguous participant evidence is normal character dialogue and still follows the normal checks; it is not a substitute explanation for an infrastructure failure.

A speaker repair plus re-review makes the three-call normal path five calls. This is not a universal bound on every failure path: transport retries and upstream repairs must share explicit per-turn cost/time limits. Exact deadlines, error categories, and counters remain detailed design work. Do not restart the retry counter each time a different stage fails.

For meeting closure, settle any pending turn explicitly before freezing its checkpoint and record boundary. Do not close a meeting as though an unresolved draft was accepted. Full meeting lifecycle and record visibility are the next design topic.

## Checks once implemented

- Crash before commit versus after commit/before display.
- Duplicate delivery of the same request ID.
- Two messages arriving while one turn is in progress.
- Rejected draft that contains a secret or unsupported agreement.
- Provider timeout, invalid structured output, and failed database transaction.
- Retry exhaustion leaves the input intact and does not fabricate a business decision.

These are proposed reliability checks, not executed tests. The eventual schema must represent pending/completed/failed-or-retryable turn status and the request identity; the existing logical table sketch needs those details before implementation.
