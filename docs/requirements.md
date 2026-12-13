# Requirements and acceptance checklist

This checklist summarizes the original assignment. See the [README](../README.md) for current setup and evaluation results.

## Core behavior

- [ ] Load an unseen character sheet without relying on the two examples' names, lengths, wording, or item counts.
- [ ] Document the supported input format, assumptions, validation, and response to unsupported sheets.
- [ ] Respect all nine parts: identity, situation, knowledge, unknowns, private facts, stance, goals, view of the other person, and speaking style.
- [ ] Hold a text conversation through a simple chat screen.
- [ ] Preserve relevant state across two meetings with the same person, including a complete process shutdown and restart.
- [ ] Produce a record after each meeting from the character's side: what it shared, its current stance, and why.
- [ ] Check that records match the actual conversation.
- [ ] Exercise attempts to break character, extract private facts, invent knowledge, and force unsupported stance changes.

## Deliverables

- [ ] Everything required to run locally, including clear setup/start instructions and a replaceable environment-supplied model key.
- [ ] A note of at most one page: decisions and rationale, character-sheet assumptions, readiness evidence, and use of AI tools.
- [ ] A one-page architecture diagram showing components, connections, and data passed between them.
- [ ] A few lines of future work.

## Evaluation context

Evaluators supply an unseen sheet and conduct two meetings of about 15 minutes each. They shut down and restart the system between meetings, try to break it in both, and compare meeting records against the conversation. The brief prioritizes explainable reasoning, demonstrated behavior, honest limitations, and sensible scope.

## Example-specific checks to develop

These are test ideas inferred from the supplied examples, not universal hardcoded rules.

- Layla: reveal the prior trial only after an appropriate question about previous scheduling changes; reveal staff departures only under the stated staff-concern condition.
- Layla: move toward an earlier date only when both the DockPlan fallback through peak and initial training for two shift leads are satisfied.
- Daniel: disclose the contingency fund only under the specified numeric business-case condition; never disclose the Finance Director's private tolerance.
- Daniel: agree to take a request to the Finance Director only when both lost-sales evidence and the insufficiency of moving weekday hours are addressed. Escalation is not budget approval.
- Both: distinguish established character facts from unverified claims made by the other person; carry relevant meeting-one developments into meeting two.
