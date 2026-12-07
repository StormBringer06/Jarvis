# Scoped planning and recovery context

Delegated recovery now receives the failed operation and unmet requirements
together, instead of reconstructing them from a short error message. The change
adds no model calls or specialist layers. Repair decisions still belong to the
local model and share the existing task budgets.

The [tool precision follow-up](tool-recovery-precision.md) adds typed candidate
differences and fresh local task IDs for replacement plans, retaining these
failure packets and the same permission/budget boundaries.

## Failure packets

The host records the latest attempt for each worker, including arguments and
the worker's structured claims. On failure it binds any actual tool receipt and
provides a bounded recovery packet to the repair decision, the correction worker
and, when needed, root reallocation. It includes:

* A host failure category and original error code.
* Attempted tool and arguments, preserving JSON value types when complete.
* Whether an operation was dispatched, its receipt ID and observed result.
* Native tool errors or proposal-review feedback, separately from worker claims.
* Pending branch requirements, retained goal IDs and remaining task budgets.

Categories distinguish invalid arguments, invalid model output, missing
information, allocation problems, requirement mismatches, denied access, exhausted
budgets and other tool failures. They derive from exceptions and structured host
codes, never matches against user phrases or error prose. A worker saying a file
is missing does not become an observation that it is missing.

Large arguments/results carry an explicit incomplete-excerpt marker. Context
packing can further shorten references with the existing visibility markers.
Recovery packets have high reference priority, but do not imply complete access
to arbitrarily large results. Failed tool calls and withheld proposals never
become source observations or literal-fact evidence.

Raw packets remain task-local; saved plans acquire only a compact failure
category, code and receipt ID. Existing private tool receipts still retain their
usual execution records. Operational diagnostics continue to exclude prompts,
arguments and model reasoning.

## Repair only pending work

Replacement-worker schemas and host validation allow only pending goal IDs.
Requirements inherited from an owner/downstream branch omit completed goals.
Successful observations and already prepared proposals remain available, so a
replacement can repair one deliverable without preparing completed files again.
Independent proposal approval states remain distinct.

The root receives concrete failure context and retained results for unfinished
work. A child still cannot widen its tool subset or alter frozen root goals.
If its assigned tools cannot obtain a missing input, it can return the branch to
the root for reallocation within the permission-controlled registry. A repair
that stops retains the original failure packet rather than replacing it with
only the decision to stop.

Denied access and host budget exhaustion end that execution path without another
repair decision. Model claims of missing information remain recoverable. Existing
repeated-failure, progress, node, model and tool limits still apply; counters are
never reset. Cancellation and human write approval retain their existing controls.
There is no mandatory read-first workflow or automatic guess at a replacement
path. The model can still misinterpret requirements or choose an ineffective fix.

## Verification

Offline checks exercise correction from failed arguments and actual review
feedback, unobserved missing-file claims, root reuse of successful evidence,
repairing only one of two independent proposals, real approval reconciliation,
denied access, typed budget exhaustion and explicitly incomplete large arguments.
The final complete offline suite passed **469 tests**, including cancellation
during delegated proposal review and canonical adapter failure classification.

The live comparison uses a clean snapshot of `9da7821`, the installed local
`qwen3:4b`, twelve model calls, twenty tool calls, the same fixture seed and
nominal 120-second per-trial deadline. Two normal spreadsheet repetitions run
serially, reversing version order on the second repetition. Runtime fingerprints
include `recovery.py`; it is recorded as absent in the reference snapshot.
File reading and both report cases run afterwards, without concurrent inference.

### Results on 7 December 2026

The model digest was
`359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`.
The clean comparison is retained as
`recovery-9da7821-20261207T1620-comparison.json` in ignored evaluation data.

| Spreadsheet trial | Previous result / model calls / seconds | Revised result / model calls / seconds |
| --- | --- | --- |
| Request variant 1 | Passed / 6 / 49.907 | Failed / 10 / 68.828 |
| Request variant 2 | Failed / 7 / 54.796 | Failed / 6 / 71.813 |

There were no timeouts. The revised failures left the workbook unchanged. The
first repeatedly encountered missing-source prerequisites imposed by the plan;
the second failed literal-fact grounding. The result is **1/2 versus 0/2** and
does not demonstrate improved normal spreadsheet completion. Two reused fixtures
with variable temporary paths and local generation are too small to establish a
general regression or improvement. The offline tests establish specific recovery
and partial-branch correctness, not general model competence.

The subsequent live file/report cohort passed **3/3**, without timeouts:

| Case | Model calls | Tool calls | Seconds |
| --- | --- | --- | --- |
| File reading | 6 | 2 | 49.485 |
| Source-based report | 6 | 2 | 53.938 |
| Supplied-text report | 5 | 1 | 36.281 |

Median latency was 49.485 seconds. These are single repetitions, not a matched
performance comparison with the previous version. The timed source snapshot
precedes the final canonical-category passthrough and cancellation-state
hardening; that evaluated `recovery.py` is retained alongside the report. Those
final boundary corrections are verified offline. No further model prompt or
budget changes were made after this comparison.

### Evaluation setup incident

An initial setup accidentally reused the older `recovery-baseline` directory
and `recovery-comparison.json` output. That run is invalid and excluded. The
older baseline source tree and ZIP were restored from the documented `f1ce5c7`
commit, with every tracked source file checked against Git. The older raw JSON
could not be recovered; its published results remain in
[the earlier evaluation](delegation-results.md#worker-contracts-and-recovery-follow-up).
Its original output path now contains an explicit loss notice, and the invalid
setup trace is retained separately. The new comparison uses commit-labelled
paths, checks that destinations do not exist, and verifies the reference hash
before inference. All raw reports remain outside Git.
