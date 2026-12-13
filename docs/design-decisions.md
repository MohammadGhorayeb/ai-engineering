# Design decisions and AI use

## What belongs in code

SQLite stores the pinned worksheet version, dialogue, evidence and state. A single transaction accepts a reply and its effects together. Closing a meeting freezes the evidence for that meeting, so a later negotiation cannot rewrite its record. This is a local, single-participant design.

The importer parses the worksheet structure directly. The model interprets the conditions for a change of position or disclosure. Python checks that extracted conditions quote the source and that each protected item has a rule. An early version mistook a reason to resist pressure for an extra requirement. Keeping those reasons separate fixed that example.

## What the model sees

The interpreter assesses the participant’s request. The speaker gets a narrower view of the conversation and only permitted private information. The reviewer checks the draft against the source and evidence. The extra calls add latency. Showing a reply only after approval avoids exposing a rejected draft during streaming.

A decision can change without creating a new task. The app tracks who made each offer, who performs the work and which commitments depend on the current agreement. A missed distinction between arranging a task and doing it led to stronger checks on the original offer and its citations.

## What the evidence supports

Codex helped compare approaches, implement the selected design, draft scenarios, run scripted evaluations and prepare the submission. Offline checks exercise storage and orchestration with controlled model outputs. The [Layla](evaluations/layla.md) and [Daniel](evaluations/daniel.md) evaluations used live model replies. Both examples were known during development. The evidence does not establish accuracy for every new worksheet.

The public release contains a separate demo worksheet, a synthetic offline fixture, and selected findings. The original worksheets, working notes and detailed model traces are excluded.
