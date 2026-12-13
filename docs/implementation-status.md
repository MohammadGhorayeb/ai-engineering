# First implementation — 11 December 2026

> Historical design notes. For the current version, see the [setup guide](../README.md) and [evaluation summaries](../README.md#tests).

The user selected Streamlit and GPT-6 Luna and requested one worksheet first. This document describes the implemented slice; the earlier design documents record decisions and broader intentions. The [live Layla restart evaluation](evaluations/layla.md) now provides real-API evidence and documents the issues found and fixed.

## Implemented flow

```mermaid
flowchart TD
    Sheet[YAML / JSON sheet] --> Parse[Safe parser and nine-section validation]
    Parse --> Normalize[LLM: source-linked rules]
    Normalize --> Validate[Code: coverage, quotes, gate validation]
    Validate --> DB[(SQLite: pinned character and conversation)]
    UI[Streamlit: Start, Chat, End] --> Input[Persist pending participant input]
    DB --> Interpret[LLM: interpreter]
    Input --> Interpret
    Interpret --> Policy[Code: evidence and permissions]
    Policy --> Speak[LLM: speaker with filtered context]
    Speak --> Review[LLM: semantic reviewer]
    Review --> Accept{Accepted?}
    Accept -->|Yes| Commit[Atomic reply, memory, evidence, disclosure commit]
    Commit --> DB
    Commit --> UI
    Accept -->|Wording issue, one repair available| Speak
    Accept -->|Unresolved or interpretation issue| Retry[Saved input and operational retry notice]
    DB --> End[Freeze meeting checkpoint]
    End --> Record[LLM: record and record reviewer]
    Record --> DB
    DB --> Restart[Restart: resume active meeting or start meeting two]
```

All model calls use the same configurable runner and separate contracts/prompts. The provider implementation uses `langchain-openai`, explicit Responses API, strict JSON-schema output, low reasoning, a 45-second request timeout, and zero hidden transport retries. Requests use Standard processing and `store=False`; continuation comes from local SQLite, not provider conversation state.

The normal turn takes three calls. There is one shared semantic repair allowance: an invalid interpreter output may be repaired once, or a rejected draft may be rewritten and reviewed once. A rejection of the underlying interpretation ends the attempt instead of cosmetically rewriting it. User-initiated retry is explicit and reuses the saved request ID. Record generation/review has one record-repair allowance. Empty meetings require no record model call.

## Hybrid sheet contract

- Supports UTF-8 YAML/JSON up to 64 KB with `name` and all nine named sections in the supplied sample format. PDF, Excel, arbitrary field names and free-form documents are not input adapters in this slice.
- Rejects duplicate keys, YAML aliases, unsafe YAML constructors, missing/unknown sections and invalid field types.
- Preserves the exact source and every section; the LLM extracts only rule structure. Private facts get deterministic IDs by source order.
- Gates use OR alternatives containing AND conditions, including optional numeric threshold/unit/period checks. Empty alternatives mean never permitted. Explicit never-source phrases cannot be unlocked by a model output.
- Hybrid v2 stores non-qualifying persuasion reasons separately from actual prerequisites. A deadline being insufficient persuasion must not become an extra requirement to prove that no deadline exists. These reasons retain exact source quotes.
- Checks private-fact coverage, unique condition IDs, verbatim rule quotes, nonempty clauses and numeric metadata. This validates structure and provenance, **not complete semantic equivalence** to prose. Ambiguous/unrecognized imports fail closed where detected; human/live evaluation is still necessary.
- The cache key includes source bytes and normalizer version. Restart reuses the saved import. A different source requires a new conversation ID.
- Existing v1 conversations remain pinned and readable after the importer upgrade. Restart checks their original source/version rather than silently reimporting or rewriting their rules.

Production policy and orchestration do not check character names or sample-specific phrases. Layla-specific scripted outputs live only in `tests/support.py`. A changed-name/item-count synthetic variation checks the schema path without opening the second worksheet.

## Durable data

| Table | Purpose |
|---|---|
| `character_versions` | Original source, canonical sections, source-linked rules and normalizer version |
| `conversations` | Participant, pinned version, state revision and current state JSON |
| `meetings` | Two meeting identities, lifecycle, start state, frozen ending checkpoint/boundary and record status |
| `turns` | Stable request ID, processing/completed/failed/abandoned status and input revision |
| `messages` | Exact participant input and accepted character replies, with stable evidence IDs |
| `events` | Append-only accepted memory/assessment/reply events and evidence references |
| `disclosures` | Facts actually shared, linked to the accepted reply |

The first physical schema consolidates current state into `conversations.state_json` and assessments/evidence into events, rather than creating every table in the earlier logical sketch. State includes proposal, stance, attributed memories, supersession links, current assessments and actual disclosure IDs. History is retained when memory is corrected. A new character commitment is saved only when observed in an accepted reply.

SQLite transactions are short and never span model calls. An OS file lock serializes each conversation across processes; a crash releases it. SQLite uniqueness constraints prevent multiple active meetings, unresolved inputs and duplicate replies. A pending input survives interruption, and a completed request returns its saved reply without another model call. The first schema is version 1; future schema upgrades will require explicit migrations.

Ending a meeting first saves a checkpoint and exact message boundary. Record generation can fail independently and be retried after meeting two begins; it still reads only its original boundary. The record is participant-safe and cannot disclose a merely eligible secret. Published records are immutable in this slice; versioned record correction is future work.

## Context and privacy

The interpreter/reviewer receive the source and usable conversation history, plus an explicit checklist of all required condition IDs. The speaker receives public profile, current stance/proposal, accepted memory, the last 12 accepted character replies, a sanitized request and eligible/already-disclosed facts. It does not receive the full private source or raw participant history. The record generator gets the character name, visible meeting evidence, checkpoint stance and actually shared confidential facts; its reviewer gets the full source. Unmentioned worksheet goals cannot become meeting questions in the report. The confidential whitelist applies only to private facts. Whitespace-only stance differences are canonicalized to the checkpoint; changed meaning is rejected.

Code checks evidence identities, numeric comparisons, allowed actions, actual disclosure IDs and exact protected-fact copies. Semantic extraction, evidence sufficiency, safe-request filtering, remembered wording, paraphrased disclosure and reviewer reliability still depend on the model. Using the same model for all roles can produce correlated mistakes. These are remaining evaluation risks, not guarantees that offline tests resolve.

This first slice retains full usable history for interpretation/review with a conservative input-size cap; it does not yet compact or retrieve long histories. Oversized input fails with a retryable operational notice rather than silently discarding evidence. Individual messages are limited to 4,000 characters. This is a local, single-participant application, not a deployed multi-user service.

## API allowance

`api-usage.sqlite3` is independent of conversation state. Before each paid request the app reserves cost using UTF-8 prompt/schema size plus overhead and the output ceiling. Provider-reported usage replaces that reservation, including billed reasoning output. Unknown billing retains the reservation across restarts. Imports, repairs, records and live tests use this same boundary. SDK automatic retries and external tracing are disabled.

The default operating cutoff is $18 within the user's $20 API allowance. Price configuration is restricted to the verified GPT-6 Luna Standard short-context rates: $0.10/M input, $0.50/M output; no cache discount is assumed. The input cap avoids the model's long-context price tier. Prices must be rechecked if the provider changes them. Account spend outside this app is not observable; supply any prior project API spend in configuration. Codex subscription work and offline tests are excluded.

Sources checked 11 December 2026: [OpenAI model documentation](https://developers.openai.com/api/docs/models/gpt-6-luna), [LangChain integration](https://docs.langchain.com/oss/python/integrations/chat/openai).

## Verification and remaining work

Latest offline result: **47 tests passed**, with Ruff lint/format checks and server health checks passing. These automated regression checks make no paid API calls. A separate opt-in live test used real GPT-6 Luna calls; see the linked summary for the later two-meeting results.

Offline verification covers a Streamlit-driven meeting one in one OS process and meeting two in a second OS process, source-cache reuse, active resume, committed-reply replay, crash-pending recovery, disclosure/stance persistence, withdrawn terms, incomplete conditions, bounded repair, invalid evidence, SQL rollback, concurrency locks and record failure with a frozen boundary. Additional checks exercise input rejection, AND/OR/never/numeric gates, changed sheet rejection, cumulative usage, timeout reservation and real LangChain request serialization through mock HTTP.

The offline contracts are deliberately scripted and do not establish model quality. The live L03-derived smoke path now verifies actual recall and agreement across process restart after the documented fixes. It does not establish all 20 scenario outcomes, long-session performance or adversarial confidentiality robustness. Daniel's worksheet was not loaded or evaluated.

Next: evaluate more Layla boundaries, then introduce the second sheet through the same importer. Prepare the final submission note and diagram using the actual evidence and limitations.
