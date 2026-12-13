# Implementation stack and budget

> Historical design notes. For the current version, see the [setup guide](../README.md) and [evaluation summaries](../README.md#tests).

Updated 11 December 2026. Streamlit and GPT-6 Luna are selected and implemented. See [implementation status](implementation-status.md) and the [live restart evaluation](evaluations/layla.md) for the implementation and evaluation findings. Earlier recommendations and budget rationale remain below as design context.

## Selected by the user

| Area | Choice |
|---|---|
| Language | Python |
| LLM integration/pipeline library | LangChain |
| Persistence | SQLite |
| Sheet loading | Through code/configuration; no sheet-upload or sheet-loading UI |
| Participant UI | Minimal chat, Start meeting, End meeting; preserve the agreed continuation behavior |
| Model provider | OpenAI, with a low-cost model |
| Total available API budget | USD 20; treat this as a cumulative project constraint, not a fresh allowance per session or test run |

Budget scope clarified by the user: the USD 20 allowance applies only to OpenAI API calls made by the application or its API-based evaluation scripts. Codex chat, planning, coding, research, and local/offline work are covered by the user's separate subscription and must not be charged to this API ledger. Application API calls made during development/testing still count because they use the supplied API allowance.

LangChain handles model integration, prompts, and structured outputs. Ordinary Python controls application rules, ordered turns, validation, and database commits. Use the documented `langchain-openai` integration; separate per-role model inputs remain required. No autonomous tool-using agent loop is needed for the selected fixed pipeline.

Load the sheet by configured filesystem path, for example a startup environment variable or CLI argument. The final interface is still to be chosen. Do not hardcode the sample characters or require code edits to run an unseen sheet. Preserve and reuse the normalized version when resuming the same conversation; a restart must not silently reimport different rules or spend another import call unnecessarily.

## UI recommendation

Streamlit is selected for the small all-Python interface and implemented using chat input/message components. The core service is separate from Streamlit callbacks so tests can run without the UI.

The participant sees chat, meeting status, Start/End controls, and the participant-safe record produced at meeting end. Resume/next-meeting behavior can use the same Start control with an appropriate label/state. No upload widget, character-sheet editor, or secret inspection panel. Operational retry notices remain distinct from character dialogue. SQLite, rather than only UI session state, holds durable conversation data. UI reruns must not repeat model calls or commit the same turn twice.

Source: [Streamlit chat elements](https://docs.streamlit.io/develop/api-reference/chat).

## Selected model

Selected: `gpt-6-luna` for all roles, with separate role prompts, schemas and output ceilings. Real API access and one corrected Layla two-meeting path are now verified; broader behavioral performance remains unevaluated. No automatic substitution with a more expensive model.

Published on the official model page, checked 11 December 2026:

| Standard text rate | USD per million tokens |
|---|---:|
| Uncached input | 0.10 |
| Output | 0.50 |

These rates apply to the ordinary short-context Standard tier; the page lists different charges for long inputs, processing tiers, regional processing, and caching. Budget calculations should not assume cache hits or discounted processing. Output accounting must include billed reasoning/output tokens where applicable. Recheck rates and model compatibility when implementing.

The model page lists structured outputs and the Responses API. Use LangChain's supported structured-output integration with explicit role schemas; verify the chosen API/method/model combination in a small compatibility test before broader live evaluation. Start with limited output/reasoning settings, then judge behavioral reliability against scenarios rather than choosing settings only by price.

Sources: [GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna), [OpenAI pricing](https://developers.openai.com/api/docs/pricing), [LangChain ChatOpenAI](https://docs.langchain.com/oss/python/integrations/chat/openai).

## Proposed budget controls

1. Persist a project-level usage ledger in SQLite across restarts and scenario runs. Keep it separate from character memory and conversation resets.
2. Charge every paid operation to it: sheet normalization, interpretation, speaking, review, repair, record generation/validation, and live evaluations. Offline/mock checks do not consume model API budget.
3. Track provider-reported input/output usage and rates by request, role, model, and status. Do not record credentials. The schema sketch needs usage/reservation records before paid testing.
4. Before sending a request, reserve a conservative maximum cost using the input estimate plus a margin and the configured maximum billed output. Include supported reasoning-token limits and selected service-tier rates. Refuse a call if it cannot fit the remaining operational allowance.
5. Reconcile the reservation after the response. If a timeout leaves billing unknown, retain the reservation until reconciled; do not assume a failed response was free.
6. Route every API request, including retries and library/SDK automatic retries, through the accounting policy. Disable hidden automatic retries where they would bypass it. The selected one-repair policy still applies.
7. Proposed operational cutoff: USD 18, retaining USD 2 as uncertainty/headroom within the user's USD 20 ceiling. Do not spend the reserve automatically. Exact per-stage token ceilings and timeout limits remain implementation settings.
8. Run offline tests first, then a small live scenario sample, measure actual usage and reliability, and expand only within the remaining budget. Do not launch all scenarios/repetitions without accounting for their cost.

An application ledger covers calls made through this application. It cannot enforce total account spending by other programs or establish prior key usage. Before live evaluation, account for any known previous spend and use an isolated key/project or the provider's actual remaining allowance where available. No claim is made that all USD 20 remains unused on the user's account; this chat has made no application-model API calls.

Paid tools, hosted retrieval, external tracing services, and deployment services are not required for this implementation. Any model upgrade must have verified pricing and fit the same remaining allowance; do not treat the budget as permission to exceed USD 20.

## Next implementation-facing work

- Configure the key locally and verify live compatibility and behavior on Layla.
- Inspect actual transcripts, records, model latency and the cumulative API ledger.
- Introduce the held-out second worksheet through the existing generic importer, then expand evaluation.
