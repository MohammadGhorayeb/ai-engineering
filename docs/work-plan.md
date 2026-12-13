# Work plan

> Historical design notes. For the current version, see the [setup guide](../README.md) and [evaluation summaries](../README.md#tests).

Updated 11 December 2026. The first Layla-only flow is implemented with Streamlit, GPT-6 Luna, typed role contracts and SQLite. The [real-API restart evaluation](evaluations/layla.md) now verifies one corrected two-meeting path, alongside 47 offline tests. Broader model behavior and the held-out importer test remain next checkpoints.

The [system design baseline](system-design.md) records the architecture and its design history. Hybrid loading, separate model contracts, evidence-based code checks, bounded recovery and participant-safe meeting records are implemented in the first slice. The cumulative USD 20 allowance covers application API calls only. Daniel is held out from implementation/import tests until the Layla path has live evidence; earlier scenario-design work covered both characters.

## 1. Define the contract and approach

- Inspect the nine-part sheet structure and choose a supported input contract.
- Define meeting lifecycle, character identity, participant identity, persistent state, and record format.
- Choose a small stack and model integration; compare tradeoffs for reliability, delivery time, cost, and visibility into failures.
- Decide how disclosure conditions and stance changes are evaluated and how evidence is retained.

Done when: the approach and assumptions can be explained clearly before building.

## 2. Build one complete path

- Load and validate one sheet through a configured path or startup command, without a sheet-upload UI.
- Start a meeting and exchange messages through a simple chat UI.
- Persist transcript and character state, end the meeting, and produce its record.
- Stop the process, restart, and continue as the same character with the same person.
- Keep credentials in environment variables and collect usage information.

Mechanics and one L03-derived live path verified across separate application processes. Recorded issues were corrected and the final run completed. Broader scenarios remain.

## 3. Test behavior and generalization

- Use the prepared [two-meeting scenarios](../tests/scenarios/README.md) and record real results with the execution template. An L03-derived smoke variant has live evidence; the full 20-case suite remains unexecuted. Resolve outstanding interpretation policies before adopting strict assertions.
- First evaluate Layla, then introduce the second worksheet through the generic hybrid importer as a distinct test. An independently authored fixture can follow.
- Test privacy conditions before and after they are met, facts that must never be shared, partial stance conditions, unknown facts, and attempted instruction overrides.
- Test malformed sheets, changed wording/item counts, restart continuity, and record fidelity.
- Retain evaluation transcripts, expected outcomes, observed failures, and usage estimates. Clearly distinguish offline checks from real model evaluations.

Done when: repeatable evidence supports the claimed behavior and remaining limitations are documented.

## 4. Prepare delivery

- Verify a clean local setup with credentials supplied through the environment.
- Write the one-page note from actual decisions and evidence.
- Draw the one-page architecture diagram from the implemented system.
- Summarize future work and remaining weaknesses.
- Check packaging, required files, and deadline timezone before submission.

Done when: the runnable package and all requested documents are ready for the user's review.

## Next work

- API access and partial conditions across meetings are verified. Add live earned-disclosure, withdrawal and adversarial record-privacy checks before claiming broad reliability.
- Correct semantic/prompt issues from actual outputs; offline contracts do not prove model reliability.
- Introduce Daniel only after the first-character evaluation, without character-specific runtime changes.
- Complete live scenario reports and prepare the final submission artifacts.

Optional multi-character support remains outside the initial implementation scope.
