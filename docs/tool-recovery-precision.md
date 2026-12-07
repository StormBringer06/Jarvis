# Tool arguments and recovery precision

This follow-up keeps the existing coordinator, workers and permission-controlled
registry. It adds no model stage, request-phrase routing or task-specific repair
workflow. The model still decides which tools and subtasks a request needs.

## Argument contracts

Workbook field descriptions now explain that `start_cell` positions the values
matrix and defaults to A1. A formatting range or formula address does not move
that matrix. Values remain a rectangular two-dimensional array with native JSON
types. Existing native defaults and callers remain compatible; descriptions do
not guarantee that a model will choose the right destination.

Text-edit fields distinguish the exact, uniquely matching original substring
from its complete replacement. Outside text remains protected by the existing
native replacement operation. Supplied originals remain usable without a
mandatory read; unknown content is not fabricated by the host.

## Candidate differences

Native review failures retain structured records with the path, worksheet/cell,
field, expected value, actual candidate value and supporting user-request ID.
Unexpected changes identify the original value to preserve. Text failures name
the required substring and whether its condition passed. Existing readable
feedback remains available.

These records describe immutable withheld candidate bytes, not a write to the
current file. Delegated recovery receives them through the existing failure
packet, with bounded-payload completeness markers. Preservation feedback lists
at most three unexpected field changes per check; it is not an exhaustive diff.
Checks themselves still inspect all relevant changes. Their interpreted
requirements remain fallible, and passing checks never grants permission.

## Replacement dependencies

Each replacement call receives twelve fresh local task-ID choices, excluding
IDs already present in the task tree. Both task IDs and dependency IDs use that
vocabulary. This prevents constrained generation from selecting the failed
parent or an earlier sibling as a dependency. Host validation still rejects
references to a fresh slot absent from the returned array, duplicate IDs, self
dependencies, cycles and scope expansion before executing any replacement.

Successful inherited results are supplied as inputs, without a dependency on an
old task ID. Pending goals remain fixed; completed proposals/evidence and human
permission boundaries retain their existing behaviour. The existing twelve-task
per-plan limit and shared budgets remain unchanged.

## Verification method

Offline checks cover actual wrong-cell rejection and correction, propagation of
typed candidate differences without changing the file, text preservation
differences, rejection of old dependency IDs before dispatch and fresh IDs in a
subsequent repair. Existing scope, cycle, approval and budget regressions remain.

The local comparison uses a fresh `99db7a9` source archive, verifies the changed
runtime files against that commit, then supplies both versions with the same
evaluation runner and new synthetic fixtures. Guarded GUID-labelled paths retain
the archive, candidate runtime sources, manifest and raw JSON outside Git.
The previous runtime is otherwise unchanged.

The original B2 edit is repeated alongside new single-cell/matrix destinations
and exact text replacements. Two repetitions reverse version order; inference
runs serially through the installed local `qwen3:4b`. Delegated trials keep twelve
model calls, twenty tool calls and a nominal 120-second per-trial deadline. A
simple Auto answer checks the direct path separately. This small reused/new
fixture comparison cannot establish general reliability or isolate the effect
of each bundled contract change. The first candidate was evaluated unchanged.
After that comparison, a scope correction restricted the new dependency guidance
to replacement plans: ordinary planning uses the previous JSON schema. A fresh
cohort records that final candidate separately; the initial results are retained.

## Initial comparison

The first cohort, `precision-99db7a9-20261207-e6b789ef`, did not demonstrate an
overall completion gain:

| Case | Previous | Initial candidate |
| --- | --- | --- |
| Original spreadsheet edit | 1/2 | 1/2 |
| New single-cell/matrix targets | 1/2 | 0/2 |
| Exact text replacements | 0/2, including one timeout | 0/2 |
| Simple Auto answer | 1/1, one model call | 1/1, one model call |

Three candidate failures stopped at planning with empty task lists. The new
dependency descriptions had also affected the shared ordinary-plan schema,
beyond the intended replacement scope. The follow-up restores that schema and
verifies equality against the preceding runtime for six tool/goal combinations.
This is a scope correction, not proof that the descriptions caused every failure.

The successful candidate B2 edit used workbook inspection, a range read and a
proposal, not a demonstrated recovery from a rejected candidate. Live evidence
therefore does not establish improved repair success. Text cases exposed
continued contract/review failures and budget exhaustion on both versions.

Two candidate worker durations (993.468 and 494.828 seconds) exceeded the nominal
120-second subprocess timeout, without being classified as timeouts. The cause
was not diagnosed in this pass. These measurements cannot support a latency or
deadline-enforcement claim; all raw results remain retained, not silently dropped.

## Final offline verification

After restricting the dependency guidance to repairs, the complete suite passed
**482 tests** with `python -m unittest discover -s tests -v`. The suite uses
temporary databases and no model inference. Native candidate checks, separate
approval, denied access, cancellation and shared budgets remain covered.

## Final local comparison

The scoped cohort is `precision-scoped-99db7a9-20261207-e0fb9028`. Final runtime
source hashes match its retained candidate snapshot. No further runtime changes
were made during this cohort.

| Trial | Previous outcome / model calls / tool calls | Final outcome / model calls / tool calls |
| --- | --- | --- |
| Original edit, wording 1 | Passed / 6 / 1 | Passed / 6 / 1 |
| New single-cell destination | Passed / 8 / 2 | Passed / 6 / 1 |
| Text replacement, wording 1 | Failed / 12 / 4 | Failed / 12 / 4 |
| Original edit, wording 2 | Passed / 5 / 1 | Passed / 5 / 1 |
| New matrix destination | Failed / 7 / 1 | Timed out / unknown / unknown |
| Text replacement, wording 2 | Timed out / unknown / unknown | Timed out / unknown / unknown |

Completion was **3/6 on both versions**, with one previous and two final
timeouts. Successful workbook trials passed actual value, format, preservation
and approved-write checks. The exact text edits remain unsuccessful; the matrix
trial remains unsuccessful on both versions. Timed-out counters are unknown,
not zero, and those trials are not excluded from the completion denominator.

The final simple Auto pair passed on both versions using one model call and no
tools (7.500 and 7.766 seconds respectively). No extra planning stage was added
to that path.

This does **not** demonstrate improved overall completion or recovery by the
local model. The delivered gains are clearer argument contracts and tested
native feedback/dependency boundaries. Ordinary planning uses the preceding
runtime's schema; model planning remains fallible. The first cohort's timing
anomalies and this small sample preclude a
latency claim. No extra agent layer or larger inference budget has been added.
