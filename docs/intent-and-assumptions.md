# Requested outcomes and planning assumptions

Delegation now interprets the requested outcomes before planning execution. The
existing `goal_check` call reads the original request and relevant chat context
without a planner-generated draft. A valid interpretation becomes the fixed
outcome contract; the planner then chooses tasks and tentative assumptions.
Ordinary delegation still starts with two model calls, in reverse order from
the earlier planner/checker flow. Direct Auto/Instant work acquires no new stage.
All calls use the existing local model, context limits and shared budgets.

```mermaid
flowchart LR
    Request[Original request and chat context] --> Intent[Interpret requested outcomes]
    Intent --> Outcomes[Fixed outcome contracts]
    Outcomes --> Plan[Plan pending work]
    Plan --> Assumptions[Tentative assumptions]
    Assumptions -. Advisory context .-> Plan
    Plan --> Workers[Scoped workers]
    Workers --> Registry[Permission-controlled registry]
    Registry --> Results[Actual tool receipts]
    Results --> Workers
    Results -->|Recovery and retained work| Plan
    Registry -->|Eligible file candidate| Review[Requirement checks and separate human approval]
```

## Fixed contracts and advisory state

Contracts retain IDs, descriptions, kinds, scoped filenames and genuine source
or quotation requirements. A text answer, an observation/authorised non-proposal
operation, and a file-change proposal are distinct. Canonical filenames use
forward slashes without an absolute root or drive. Schema constraints enforce
that representation; the host also rejects parent traversal and applies the
actual registered tool's scope and permission controls.

Interpretation can retry once after a native schema/contract error, within the
same budget. Feedback reports the validation problem without introducing a
planner draft. Exact duplicate file contracts differing only in ID are rejected
for correction, rather than silently merged or turned into duplicate approval
requests. Genuine clarification stops before planning or tool execution.

Plans may contain an `assumptions` array: IDs, pending goal IDs and short
operational descriptions. It remains optional for existing internal callers;
current model instructions request the complete list or `[]`. These records
cannot alter outcomes, source requirements, permissions or evidence. The root
can replace assumptions concerning pending work on reallocation or an approved
scope transition. Old records become `superseded`; current ones stay `tentative`,
never automatically certified true. Assumptions only about completed goals are
retained. Superseding a mixed assumption does not invalidate completed results.
Scoped children cannot amend root assumptions or broaden their tools.

## Checks belong to the correct phase

A fully supplied file change has `requires_sources=false`, `minimum_sources=0`
and no pre-execution quotation-label requirement. Its requested values remain in
the description and original request. Existing pre-approval review checks the
actual candidate bytes, instead of asking a worker to prove that the desired
new value already exists in an input file. This applies to supplied text and
structured operations alike.

Source-derived content retains real-observation requirements and exact source
fact checks. Source policies are coherent: no-source contracts have zero minimum;
source-based contracts require at least one observation. Text-answer quotation
constraints remain available, including exact replies from user-supplied data.
Assumptions cannot remove these fixed contracts.

Tool argument generation does not also request newly extracted facts: the
selected operation has not returned yet. Prior validated facts remain usable.
New facts can be extracted in an answer, reasoning or producing step after
actual results exist. This does not force a read or add an extractor call. A
proposal worker can still gather inputs and produce from them inside its tool
loop. Source quotations remain validated before source-dependent outputs.

Earlier selected-chat/project user requests can supply facts through host-bound
`user_previous_N` IDs. Exact quote/value checks bind to stored user `task` text,
never the assistant's `result`. These facts are not file-source observations or
permissions. Proposal review also reads the saved `task` field, retaining
`request` compatibility for context-selection callers. History/excerpt limits
still apply. Saved plans retain bounded advisory state and provenance links,
not private reasoning.

## Limits and verification

Interpretation remains fallible. Independent extraction does not prove the
contracts complete or correct; the original request remains authoritative.
Planning assumptions can change, but fixed outcomes cannot silently be relaxed
after failure. Incorrect interpretation can still stop work. Tool execution,
candidate suitability, approved bytes and semantic correctness remain separate.

Offline tests cover the call order, early clarification, bounded duplicate
correction, protected source constraints, advisory assumptions, pending-branch
revisions, supplied changes without quotation prerequisites, non-speculative read
arguments, saved user context and rejection of assistant speculation as user
facts. Existing permission, cancellation, review, approval and persistence tests
remain in the suite.

Live comparisons use a fresh verified `722b124` snapshot and the installed local
`qwen3:4b`. Explicit delegated trials share twelve model calls, twenty tool calls,
the fixture seed and a nominal 120-second deadline. Two spreadsheet wordings
reverse version order on repetition two. Supplied-text and two-source reports
run as matched pairs; a simple Auto case checks the direct path. Inference runs
serially. Model/runtime hashes, candidate source copies and guarded unique
output paths are retained in ignored evaluation data. These reused development
fixtures are not a held-out estimate of general capability. The candidate bundles
call ordering, typed contracts, advisory state and context bindings, so any
observed gain cannot be attributed to one change alone.

## Comparison on 7 December 2026

The final cohort is `intent-final-722b124-20261207-804cf525`, compared with
`722b124`. Earlier development cohorts (`intent-first-...-ae0db122` and
`intent-contract-...-9e7ec5a1`) exposed invalid kinds/paths, invented quotation
prerequisites and duplicated output contracts. They informed this change and
are not additional independent validation. Budget-one interpretation probes
deliberately could not execute tools and are not completion results.

The final two spreadsheet wordings completed 0/2 edits previously and 1/2 with
this change. In wording order, previous/current model calls were 10/6 and 6/5;
tool calls were 0/1 and 1/1. Whole-trial elapsed times were 56.343/42.829 seconds
and 53.219/28.750 seconds. The failed current trial supplied an unaddressed value
array and changed A1 instead of B2. Existing candidate checks detected the wrong
target and unintended change, withholding the proposal before approval. Recovery
then produced invalid dependencies and did not finish. The successful trial
passed actual value, format, preservation and approved-write checks.

The live candidate snapshot retains one redundant, idempotent schema assignment
removed from the final source during clean-up. Its normalised source otherwise
matches; other SHA differences in unchanged files arise from line endings. Raw
reports and candidate copies are retained without overwriting earlier runs.

| Final matched case | Previous/current completion | Model calls | Tool calls | Seconds |
| --- | --- | --- | --- | --- |
| Supplied-text report | Passed / passed | 5 / 5 | 1 / 1 | 23.265 / 18.844 |
| Two-source report | Passed / passed | 11 / 11 | 3 / 3 | 70.937 / 64.047 |
| Simple Auto answer | Passed / passed | 1 / 1 | 0 / 0 | 4.172 / 2.906 |

Both report trials passed the actual output/fact/write checks; the supplied
report used no source read, and the two-source report used separate sources.
Including the spreadsheets, complex completion was 2/4 previously and 3/4 now.
This small development sample shows a useful improvement on one wording, not
general reliability or a robust speed-up. The remaining spreadsheet targeting
and recovery failure is unresolved. No further agent layer has been added.

The final report/simple trials used the final source hashes, including removal
of the redundant assignment. Final offline verification passed all **479 tests**
with `python -m unittest discover -s tests -v`. Tests use temporary databases;
live fixtures are synthetic, with temporary projects and local Ollama inference.
