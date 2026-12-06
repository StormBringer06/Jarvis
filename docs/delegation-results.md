# Adaptive delegation evaluation — 6 December 2026

Jarvis now supports recursive, scoped specialist task trees using the installed
local model. The host boundaries are regression-tested. Live tests show that
decomposition can help particular report tasks, but do not establish reliable
general-purpose performance or consistently correct planning.

## Method

The executable harness is `python -m evaluations.delegated`. All inference used
the installed `qwen3:4b`, digest
`359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`.
No paid API or additional model was used. Tests used temporary project folders
and databases, not personal files or the project registry.

Baseline profiles disable delegation; planned profiles enter it explicitly.
Adaptive profiles let the ordinary action selector choose. Each comparison uses
the same call ceiling, twenty-tool-call limit, 12,288-token context and
4,096-token maximum output. Each trial has a 120-second wall-clock deadline;
timeouts count as failures and their recorded durations are censored. Two
repetitions use seeded fixture facts, with profile order reversed on the second
repetition. Workers run serially. Run reports retain source hashes and the model
digest in ignored `data/evaluations/` files.

Report checks require actual approved output bytes with the fixture's exact
owner/reference values. Source-based reports also require real declared source
observations; two-source reports require both owners/codes and separate source
observations. Merely creating a file or declaring success does not pass. The
supplied-text case checks that a report can use facts inline without reading an
arbitrary file. These are narrow synthetic checks, not semantic truth scoring.

## Development trials

These successive cohorts used changing implementations and reused the same
small corpus. They are development evidence, not independent held-out estimates.
The filename `delegated-final.json` identifies one intermediate cohort, not the
final retained implementation.

| Report | Profile | Passes | Timeouts | Median seconds |
| --- | --- | ---: | ---: | ---: |
| `delegated-initial.json` | Baseline, six calls | 0/2 | 1 | 75.391 |
| `delegated-initial.json` | Planned, six calls | 0/2 | 0 | 85.305 |
| `delegated-goal-protocol.json` | Planned, six calls | 1/2 | 0 | 29.640 |
| `delegated-source-contracts.json` | Planned, six calls | 1/2 | 0 | 23.344 |
| `delegated-comparison.json` | Baseline, twelve calls | 1/4 | 3 | 120.032 |
| `delegated-comparison.json` | Planned, twelve calls | 1/4 | 0 | 38.376 |
| `delegated-final.json` | Baseline, twelve calls | 1/6 | 3 | 114.374 |
| `delegated-final.json` | Planned, twelve calls | 3/6 | 0 | 50.906 |
| `delegated-evidence-ids.json` | Planned, twelve calls | 2/6 | 2 | 100.664 |

The first planner invented intermediate goal IDs. The protocol now distinguishes
root deliverables from intermediate dependency outputs, and freezes valid root
goals during plan repair. Actual Ollama calls also exposed invalid empty enums
in empty tool scopes; these now use zero-length array constraints. Result mode
requires typed tool arguments, while blocked/delegating control modes cannot
masquerade as executable results.

In the twelve-trial intermediate comparison, planned single-source reports passed
2/2 against baseline 0/2, and planned two-source reports passed 1/2 against
baseline 0/2. Supplied-text reports passed planned 0/2 against baseline 1/2.
That is evidence of a narrow gain and a real regression, not universal progress.

The next fact interface used host-provided evidence IDs and derived literal
quotes instead of asking workers to transcribe both IDs and quotations. That
cohort still failed. Investigation also found a host bug: a current-freshness
preference incorrectly required an external source even when the goal needed
none. The condition is corrected and covered by a supplied-facts regression
test. Freshness now constrains sources that are actually required or declared.

## Retained implementation

The corrected, retained runtime was exercised again in
`delegated-retained.json`, with twelve calls and two repetitions per report case.

| Case | Passes | Timeouts |
| --- | ---: | ---: |
| Supplied-text report | 1/2 | 0 |
| Single-source report | 1/2 | 0 |
| Two-source report | 1/2 | 1 |
| Total | 3/6 | 1 |

The median was 57.875 seconds. Successful trials used two, six and six model
calls respectively. The supplied-text success used only the proposal tool and
no source read. Its other repetition failed plan dependency validation. The
single-source failure exhausted its call allowance before dispatching a read.
The second two-source trial exceeded the deadline. Failed plans did not become
successful writes merely because their goals had been declared.

These final runs were sequential follow-up checks, not a fresh paired baseline
comparison. The earlier twelve-call baseline achieved 1/6 on the same small
corpus, while the retained planner achieved 3/6. That is encouraging narrow
evidence, with substantial remaining failure rates; it does not demonstrate a
statistically reliable gain or establish adaptive routing quality.

An initial adaptive-routing smoke test (`delegated-adaptive.json`) passed the
simple knowledge question, historical recall and spreadsheet edit, using one,
three and two calls respectively, without creating plans. The complex two-source
report stayed in the direct workflow and timed out while composing. Its overall
score was 3/4, with one timeout and a 12.429-second median; this is not evidence
that automatic routing selected good decompositions.

The routing instruction was then clarified to choose delegation before work
that combines multiple independent sources into an artefact, coordinates
dependent deliverables, or needs a multi-stage investigation. This is a semantic
model decision, not a phrase matcher. The explicit-planner cohort bypassed this
decision, so its results are unaffected by that instruction change. Each report
records the precise source hashes used.

The follow-up (`delegated-routing-criteria.json`) again passed the simple
question in one call, but the two-source report still used the direct workflow
and timed out while composing: 1/2 passed, one timeout, median 64.195 seconds.
The wording clarification therefore did not establish a routing improvement.
The mechanism is integrated and its route is covered by scripted tests, but
dependable automatic selection remains an unresolved model limitation. The
explicit-planner gains must not be presented as proven end-to-end gains for
ordinary chat requests.

The full offline suite passed 380 tests, including 24 new delegation tests.
These exercise real registry dispatch, full review generation, actual host
approval and written bytes, nested delegation, recovery, scope and cancellation.
JavaScript syntax and Git whitespace checks also passed. Offline tests use
scripted decisions and establish host behaviour, not live model competence.

## Response-mode follow-up

The browser now offers Auto, Instant and Delegate. The coordinator's instruction
more strongly favours delegation before coordinated work, and the interactive
delegated ceiling increased from 24 to 32 calls. Instant stays on the direct
path with six calls. Manual Delegate bypasses action selection; context selection
and permissions remain separate.

`response-modes.json` exercised the actual `effort` option used by the browser,
with one repetition per case/profile and the same installed model, fixture seed
and 120-second deadline. Its source hashes identify the follow-up implementation.

| Case | Mode | Outcome | Model calls | Seconds |
| --- | --- | --- | ---: | ---: |
| Simple knowledge question | Auto | Passed | 1 | 15.828 |
| Simple knowledge question | Delegate | Failed | 32 | 95.109 |
| Two-source report | Auto | Timed out in direct composition | Unknown | 120.047 |
| Two-source report | Delegate | Passed | 6 | 46.032 |

The successful report used five planned nodes and three tools: two actual source
reads and a proposal. The fixture checked the approved file's exact owner/code
values and separate source observations. Its six calls did not need the larger
ceiling, so the success cannot be attributed to the budget increase.

Forced planning on the simple question produced an unsuitable tool allocation
for an answer goal and exhausted its allowance without a tool dispatch. Auto
therefore remains the default. The stronger instruction still did not reliably
select delegation for the complex case; the manual control solves the selection
problem when explicitly chosen, not the model's broader planning weaknesses.
These four trials are smoke tests on reused fixtures, not an accuracy estimate.

Offline tests cover manual selection bypass, host enforcement of Instant even
with a non-compliant adapter, isolation from shared model settings, option
validation, retained budget counters and the real read/write approval pop-ups.
The follow-up full suite passed 388 tests; JavaScript syntax and Git whitespace
checks also passed.

## Worker contracts and recovery follow-up

`recovery-comparison.json` compared the revised runtime against a source snapshot
of commit `f1ce5c7`. Both versions used explicit planning with twelve model calls,
twenty tool calls, the same installed model/digest, fixture seed, context/output
limits and a 120-second deadline. There was one trial per case/version, run
serially with the previous version first. Both source-hash sets were recorded.
This is a small development comparison on reused cases, not a held-out accuracy
estimate; ordering, cache effects and generation variability remain limitations.

| Case | Previous outcome / calls / seconds | Revised outcome / calls / seconds |
| --- | --- | --- |
| Source-based report | Failed / 12 / 61.953 | Passed / 3 / 19.937 |
| Supplied-text report | Passed / 2 / 14.828 | Passed / 2 / 13.891 |
| File inspection | Failed / 12 / 41.453 | Failed / 7 / 26.656 |
| Spreadsheet edit | Failed / 3 / 20.890 | Failed / 12 / 57.953 |

The revised runtime passed 2/4 against 1/4 previously. Neither version timed out.
Median durations were 23.297 and 31.172 seconds respectively. The supplied-text
report needed only a proposal, preserving the path without an arbitrary read.
File inspection still failed, but its stalled recovery stopped after seven
calls instead of exhausting twelve. Spreadsheet planning remained unsuccessful
and spent more calls, so recovery is not uniformly faster or more accurate.

The retained changes narrow branch requirements, remove unused tool-result
narrative, reject unsuitable allocations before generation/dispatch, distinguish
replacement from argument correction, detect repeated failures/root allocations
without progress, and preserve completed answers on later failure. No request
phrases select workflows. Shared budgets, source checks and human approval remain
in force. The ten new offline tests exercise these host guarantees, including
the distinction between repeated unchanged reads and actually changed data.

After this paired cohort, the final ownership review replaced key-prefix
ancestry with explicit host-owned parent links, and added regressions for nested
intermediate work and task names resembling root namespaces. A separate retained
runtime confirmation is recorded in `recovery-confirmation.json`; its source
hashes distinguish it from the paired development cohort.
That confirmation also passed 2/4 with no timeouts: source report 3 calls/
22.766 seconds, supplied report 2/12.453, file inspection failed at 7/28.953,
and spreadsheet editing failed at 10/50.937. Its median was 25.859 seconds.
The reports therefore passed again, while the two unresolved task types remain
failures. This follow-up was not a new paired baseline comparison.
The final full offline suite passed 398 tests, including all ten new recovery
and ownership tests. Git whitespace checks also passed.

These results support retaining the host safeguards and show a narrow report
gain. They do not establish reliable planning, general spreadsheet competence,
or an improvement in automatic delegation selection.

## Outcome-checking follow-up

`goal-check-comparison.json` compared outcome checking against a snapshot of
commit `177e86f`. Both versions used explicit delegated planning, twelve total
model calls, twenty tool calls, the same installed model/digest and fixture seed,
and a 120-second deadline. The checker and any fresh plan consumed this shared
allowance. One previous/current pair ran serially per case, previous first;
both source-hash sets were recorded. These reused development fixtures, ordering
and generation variability limit the conclusions.

| Case | Previous outcome / calls / seconds | With outcome check / calls / seconds |
| --- | --- | --- |
| File inspection | Failed / 5 / 33.703 | Failed / 6 / 26.218 |
| Spreadsheet edit | Failed / 12 / 90.859 | Passed / 12 / 64.891 |
| Source-based report | Passed / 3 / 21.985 | Passed / 6 / 39.296 |
| Supplied-text report | Passed / 2 / 14.563 | Passed / 3 / 16.094 |

The checked runtime passed 3/4 against 2/4, with no timeouts on either version.
Median duration increased from 27.844 to 32.757 seconds. The spreadsheet oracle
checked actual approved workbook changes. Both report oracles still passed;
the supplied-text case used only its proposal tool, preserving the route without
an arbitrary read. File inspection remained unsuccessful. These results are a
narrow gain with additional overhead, not proof of reliable intent checking or
general accuracy.

Offline integration tests exercise acceptance, correction and fresh task planning,
clarification before execution, resolving an unnecessary planner question,
invalid corrected paths, malformed checker output, shared-budget exhaustion,
actual approved bytes and bypassing the step in Instant mode. Existing execution
fixtures stub acceptance to isolate their previous recovery guarantees; the new
tests invoke the real host checking step with scripted model judgements. Such
tests establish enforcement and flow, not the correctness of model judgement.
The full offline suite passed 406 tests, including eight new outcome-checking
tests. Git whitespace checks also passed.

## Tool-backed answer workers

The file-inspection diagnosis exposed an orchestration restriction: an answer
goal assigned directly to `read_project_file` was rejected before the tool call.
Recovery could keep making the same allocation. The outcome was appropriate, so
checking the goal alone did not fix its execution. Answer workers now gather
inputs with their selected tool and complete the answer from its actual result
inside the same logical task. Execution alone still cannot fulfil an answer goal.

`answer-worker-comparison.json` compared this change with commit `37d0bd4`, using
explicit planning, twelve total model calls, twenty tool calls, the same local
model/digest and seed, and a 120-second deadline. One previous/current pair ran
serially per case, previous first; source hashes were recorded. These are small,
reused development fixtures, with ordering and generation variability, not a
general accuracy estimate.

| Case | Previous outcome / calls / seconds | Tool-backed answer / calls / seconds |
| --- | --- | --- |
| File inspection | Failed / 8 / 36.391 | Passed / 6 / 21.703 |
| Spreadsheet edit | Failed / 12 / 78.125 | Failed / 12 / 52.297 |
| Source-based report | Failed / 7 / 47.844 | Failed / 10 / 82.735 |
| Supplied-text report | Passed / 3 / 17.484 | Passed / 3 / 19.891 |

The revised runtime passed 2/4 against 1/4. Neither version timed out; medians
were 37.000 and 42.117 seconds respectively. The file oracle checked the actual
unpredictable reference from a successful read and the completed response.
The other planning failures remain unresolved. The supplied-text report still
used only its proposal tool; the change does not force a read.

A final audit retained explicit path validation for evidence goals while deferring
answer requirements until after input gathering, with a regression for a wrong
source path. `answer-worker-confirmation.json` checked the retained runtime:
file inspection passed again in 15.469 seconds, with four model calls, one tool
call and one planned node. No separate read/answer nodes were needed. Its source
hashes distinguish this confirmation from the development comparison.

Offline tests cover missing/invented evidence, a successful read without a final
answer, retrying against the same snapshot after the source file changes,
permission denial, failed tools, cancellation, computation without a fabricated
file observation, unchanged proposal safeguards and source-path validation.
The real goal-check flow and the UI's read-permission pop-up are also exercised.
Literal checks and valid source declarations remain weaker than semantic truth.
The final full offline suite passed 417 tests, including eleven additional
regressions. Git whitespace checks also passed.

## Scoped proposal tool loops

Diagnostic reproductions on `b17cb7f` found more than one failure mode. A report
worker supplied unsupported literal facts before reading its source; a
spreadsheet worker declared the project path missing despite a bound tool, and
then treated the reader's own output as a prerequisite for calling it. The
existing reader/proposal allocation restriction was another architectural limit,
not a complete explanation of all remaining failures.

The revised runtime gives proposal-producing workers a bounded internal tool
loop. It separates choosing a scoped tool from constructing its arguments,
retains actual data across retries, and validates matching proposal receipts at
completion. Gathering calls return no guessed fact records before execution.
Each goal links to its own proposal receipts for independent approval tracking.

`proposal-worker-comparison.json` compared the revised runtime with `b17cb7f`
using twelve total model calls, twenty tool calls, the same local model/digest,
fixture seed, context/output limits and a 120-second deadline. One previous/
current pair ran serially per case, previous first. Both processes also used the
same fixed Python hash seed to control incidental set ordering. Source hashes
include the memory implementation. These are reused development fixtures,
not held-out accuracy estimates.

| Case | Previous outcome / calls / seconds | Scoped loop / calls / seconds |
| --- | --- | --- |
| Source-based report | Passed / 4 / 37.187 | Passed / 4 / 26.172 |
| Spreadsheet edit | Failed / 12 / 82.078 | Failed / 12 / 64.422 |
| File inspection | Passed / 4 / 16.406 | Passed / 6 / 28.063 |
| Supplied-text report | Passed / 3 / 23.734 | Passed / 3 / 24.735 |

Both versions passed 3/4 with no timeouts. Medians were 30.460 seconds previously
and 27.117 with the changes. This cohort does not show an accuracy improvement;
the spreadsheet failure remains, and file inspection used more calls. The
supplied-text report still required no source read.

After this cohort, a wording clean-up clarified that argument generation only
constructs inputs, while actual tool execution returns the data. A retained-code
probe (`proposal-worker-probe.json`) injected one accepted worker allocation and
used the real local model for arguments, internal choices, recovery and further
decomposition. The normal permission and approved-byte oracle remained in force.
It passed the report case using eight model calls and four tool calls, expanding
to four nodes after a contract failure. One worker executed two internal tool
steps. This verifies an exercised tool-loop/recovery path, not reliable root
planning or a clean single-worker success. Its recorded runtime hash identifies
the final wording change; injected planning/checking is excluded from its call
count and must not be compared directly with the paired end-to-end trials.

Offline checks cover several reads, producing directly from supplied inputs,
preserved data on preparation retries, scope escapes, independent approvals for
several outputs, partial prepared goals, cancellation, denial, source/path
contracts, unchanged-read loops, project-scope transitions and real UI approval
waiters. The shared call/node/tool limits and separate human write approval
remain in force. These safeguards do not establish semantic correctness.
The retained full offline suite passed 434 tests, including seventeen additional
regressions. Git whitespace checks also passed.

## Interpretation and limits

The task tree gives the model narrower jobs and gives the host explicit state,
dependencies, provenance checks and bounded recovery. It does not change the
model's weights. Specialist profiles are trusted role instructions with scoped
tools, not independently trained experts. Workers currently execute serially.

Root goals remain a fallible model interpretation: the planner can omit part of
the request or choose inappropriate constraints. Literal inclusion establishes
that a value appeared in evidence, not that its assigned label is correct or
that the surrounding conclusion follows. Review workers use the same fallible
model. Passing these fixtures cannot certify broader accuracy.

The default interactive complex-task ceiling is now 32 model calls (24 at the
time of the original cohorts); measured
twelve-call outcomes do not establish the success rate or latency at that
larger ceiling. Simple requests retain their direct route and six-call ceiling.
All descendants share usage and the existing permission registry. No model
output approves a write. Plans are saved with completed runs; automatic crash
recovery and continuation after an approved write are not implemented.
