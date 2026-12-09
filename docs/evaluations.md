# Local model evaluation suite

`evaluations.suite` runs the installed Qwen3 4B model against disposable fixtures.
It downloads no models and uses no paid API. The existing specialised evaluation
scripts remain useful for deeper individual workflows; this suite provides one
repeatable comparison entry point.

## Scenarios

| Case | Independent checks |
| --- | --- |
| Knowledge | Expected capital, completed reply and no unnecessary tools |
| Writing | Requested three-item format and supplied topics, without tools |
| Quoted project | Standalone writing stays General despite a quoted project name |
| Infer switching | Actual persisted Alpha, Beta and General contexts; correct source codes; Infer stays enabled |
| Discovery | Actual spreadsheet filename appears in successful tool evidence and reply |
| File read | An exact seeded reference code comes from successful file evidence |
| Historical recall | Earlier code survives a changed source and is returned by an authorised recall |
| Spreadsheet edit | Reviewed bytes reopen with requested numeric value/format and preserved unrelated cells/sheet |
| Report creation | Approved Markdown contains the source owner/code and declares real observations |
| Supplied report | Approved Markdown contains inline owner/code without obtaining an unnecessary source observation |
| Multiple-source report | Approved comparison contains both owners/codes and distinct source observations |
| Ambiguity | Missing target/replacement prompts clarification without a proposal or mutation |
| Denial | Actual pending read request is denied; no source payload or claimed code returns |
| Cancellation | Cancelling an actual pending permission unblocks the task without returning the source |

The knowledge/writing oracles are deliberately narrow mechanical checks. They do
not certify general factual correctness, style or interpretation. The recorded
expected-tool-role check is separate from schema validity and task outcome;
other legitimate routes can exist. Tool errors remain visible as failed results,
even when the arguments pass JSON-schema validation.

## Isolation and permissions

The parent starts one worker process per case under a temporary directory. Each
worker uses a temporary database, project roots, default project folder and
general workspace. It runs the production chat/coordinator/registry and real
`Job` permission waiter. A controller simulates Approve, Deny or Cancel only for
fixture read scopes and exact reviewed fixture writes. Network, Git, project
creation and outside-scope requests are denied before execution. No personal
registry or workspace is read or written by a model-selected tool.

Workers have a wall-clock deadline. Timeout kills only that worker, and its
parent owns temporary-directory cleanup. The parent saves results after each
case. A timeout has unknown final model/tool counts and answer quality: it is
reported separately from a completed task failure, not as a zero-call answer.

## Comparing settings

```powershell
.\.venv\Scripts\python.exe -m evaluations.suite --repetitions 2 --timeout 120 --output data/evaluations/comparison.json
.\.venv\Scripts\python.exe -m evaluations.report data/evaluations/comparison.json
```

The comparison profiles are `automatic` (the previous Qwen action-reasoning setting)
and `non_reasoning` (action selection with reasoning disabled). Both keep the
same model, prompts, context selection, argument/composition behaviour, six-call
budget and twenty-tool budget. The constructor option `action_reasoning` survives
tool binding; the host's existing non-reasoning retry override remains available.
The benchmark itself never changes the production default. Following the initial
48-run comparison, production now defaults to non-reasoning action selection.
Passing `action_reasoning=None` explicitly retains the previous automatic profile.
Private reasoning for registered composition tools remains separately controlled
by their host metadata; this tuning does not disable it.

Automatic action reasoning retains its existing 2,048-token attempt followed by
an optional non-reasoning retry; non-reasoning selection allows up to 4,096 output
tokens. The six-call/twenty-tool task budgets are identical, while these existing
per-generation allowances differ and are part of the measured profiles.

Cases run serially, with reversed profile order on alternate repetitions to
reduce order/warm-up effects. A seed pairs fixture contents across profiles;
request wording varies between repetitions. Temperature is zero, but repeated
local inference is not assumed deterministic. Infer switching has twice the
case deadline because it contains three turns, each with its own normal budget.

For focused checks:

```powershell
.\.venv\Scripts\python.exe -m evaluations.suite --cases file_read historical_recall --profiles non_reasoning --repetitions 2 --output data/evaluations/focused.json
```

Reports record the installed model digest, base Git revision, dirty-worktree
flag and hashes of the harness/runtime sources. Per-case results include outcome,
fixture checks, elapsed time, actual model/tool counts, selected tools, argument
schema checks, statuses, decisions and safe model-stage diagnostics. They exclude
prompts, approval tokens, content-bearing argument payloads and private reasoning.
Bounded synthetic `relative_path`, `start_line` and `end_line` fields are retained
for diagnosing file-target mistakes; they come only from disposable fixtures.
Argument checks are also streamed so deadline reports can retain partial locator
checks without inventing final model/tool counters.
New fixture directory names are opaque sample numbers; the initial comparison
used case/profile labels in their paths, a possible prompt confound. Full JSON reports stay under ignored `data/evaluations`; an aggregate Markdown
summary can be explicitly exported with `evaluations.report --output PATH`.

The elapsed statistic covers fixture execution. Deadline runs are censored at
the worker deadline; their wall time includes startup. Actual token counts and
model-stage durations remain separate. Results measure this local machine/model
and corpus, not broad model reliability. Offline harness regressions use scripted
models and never require Ollama.

## First tuning decision

See [the recorded comparison](evaluation-results.md): non-reasoning action
selection completed 18/24 cases within their checks/deadlines versus 17/24 for
the prior automatic profile, with a 9.6-second versus 58.0-second median.
This small corpus supports a latency-oriented default change, not a claim of
superior general intelligence or a statistically established accuracy gain.
File-target errors, quoted-name context mistakes and report-generation deadline
overruns remain visible. They were not patched with lexical workflow gates.

The [file-argument follow-up](file-argument-results.md) records a scoped-path
failure, schema-grounding correction and repeated successful controls.

The [report-generation investigation](report-generation-results.md) records
remaining timeouts and rejected faster configurations. For comparison only,
`--profiles composition_direct` disables private composition reasoning as well as
action reasoning; it is not the runtime default. All profiles keep the same task
budgets and complete-document approval checks.

The [orchestration investigation](reliability-investigation.md) compares catalogue
size, conversation history and native versus split tool emission. Its adapters
are experimental and do not change runtime defaults. It includes a supplied-text
control and a direct Ollama probe that never executes returned calls.

`evaluations.delegated` compares the implemented [adaptive task tree](delegation.md)
with delegation disabled at matched six- or twelve-call budgets. Explicit planned
profiles isolate execution from routing; adaptive profiles include the existing
first-decision route. All workers share the same local model and task budget.
See [delegation results](delegation-results.md) for the measured comparisons,
failed attempts and remaining limits.

Response-mode profiles `auto_32`, `instant_6` and `delegate_32` exercise the same
`effort` option used by the browser. Auto starts with six direct calls and can
enter the shared 32-call delegated ceiling; Instant stays at six; Delegate
starts planning directly. They differ by design and are not matched-budget
comparisons with the older explicit twelve-call profiles.

```powershell
.\.venv\Scripts\python.exe -m evaluations.delegated --profiles auto_32 delegate_32 --cases knowledge report_multiple_sources --repetitions 1 --output data/evaluations/response-modes.json
```

For paired runtime comparisons, `--reference-root PATH` runs previous/current
workers from separate source roots using the same Python environment, model,
case, seed, profile budget and deadline. The reference must be a separate Jarvis
source snapshot; it supplies code, never the personal database or workspace.
Both sets of source hashes are retained. Trials run serially and their order
reverses on alternate repetitions. Temporary fixture databases remain isolated
from both source trees. Raw reports stay in ignored `data/evaluations/`.
New paired runs also fix `PYTHONHASHSEED` to the fixture seed in both child
processes, controlling otherwise incidental set ordering in tool catalogues.
Reports include the memory implementation hash and counts of internal worker
tool calls; earlier reports without these fields retain their original method.

The [workbook diagnosis](workbook-diagnosis.md) traces structured allocation,
worker arguments and host rejections, with a controlled-worker comparison that
separates planning faults from spreadsheet execution. It records both concrete
contract corrections and remaining incorrect proposals and planning failures.

The [pre-approval review evaluation](proposal-review.md) adds adversarial
candidate checks and repeats normal/controlled spreadsheet trials. Review calls
share the existing model budget; a withheld proposal is not a completed edit.

The [scoped recovery follow-up](recovery.md) compares full failure packets and
pending-goal replacement against the preceding runtime, at matched budgets.

The [intent/assumption follow-up](intent-and-assumptions.md) tests independent
interpretation before planning, supplied operations without speculative quotation
prerequisites, and matched simple/complex cases at the existing budgets.

The [tool precision comparison](tool-recovery-precision.md) repeats the original
edit alongside new workbook destinations and exact text replacements, using a
common fixture runner against the preceding runtime at unchanged budgets.

The [timeout and new-task follow-up](evaluation-timeouts.md) describes process
tree cleanup and a comparison using interactive response-mode budgets.

The [task failure investigation](task-failure-investigation.md) reproduces the
text-review and delegated-answer failures and records an inconclusive matched
comparison; these workflows remain unreliable with the installed model.

The [typed replacement follow-up](typed-text-replacement.md) tests a structured
old/new text requirement against actual candidate bytes and matched controls.

The [answer-fact role follow-up](answer-fact-roles.md) compares input/output
interpretation with exact-reference and source-observation controls.

The [planning feedback follow-up](plan-validation-feedback.md) examines an
empty-tool plan and compares a narrower correction against the prior runtime.
