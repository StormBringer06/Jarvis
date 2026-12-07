# Pre-approval requirement review

Autonomous text and workbook proposals now undergo requirement review at the
shared tool-registry boundary, before a successful proposal receipt or a human
approval token is returned. Direct and delegated workers use the same gate.
Ordinary answers and read tools incur no reviewer call. Explicit CLI operations
with user-supplied operands retain their existing deterministic review lifecycle.
No paid service, additional model or wording-specific workflow is introduced.

## Requirements, candidates and correction

The first candidate for each target triggers a local structured call that
extracts supported requirements from the original user request and relevant
earlier user requests, without seeing candidate contents. Agreed goals remain
fallible context. Extraction selects only this branch's requirements when the
request has independent outputs. The model selects a host-supplied request ID
for each check rather than copying quotations. The host binds that ID to the
original text and checks cell addresses against addresses or bounded ranges in
that request. Incomplete predicates, such as a path without an expected filename,
are rejected before they can freeze an impossible contract. Valid checks then
remain fixed for this task.

Supported predicates are exact relative paths; worksheet cell values, formulas,
number formats and bold state; preservation of a sheet or other cells; and exact
text to include or preserve. Native checks inspect the immutable stored before
and after bytes, not the worker's explanation or tool arguments. Numeric and
string values remain distinct. Workbook checks compare literal/formula state
and the supported styles; they do not calculate formulas or certify rendering.
Preservation of other cells permits changes only to the fields named by the
extracted cell predicates. Formula cache invalidation is shown in the diff but
does not count as a changed formula. Broader layout/package guarantees retain
the existing tool and proposal-integrity checks.

Requirements outside these predicates remain for the focused model critic,
including tone, omissions, scope and factual use of declared evidence. A critic
sees the complete candidate diff, original request, agreed goals and bounded
declared source excerpts. It has no tools, approval tokens or write access.
The candidate occupies protected primary-request space in the context packer;
an oversized candidate fails rather than silently becoming a partial diff.
Creative or user-supplied content does not require an invented source read.

Failed predicates or model criticism withhold the candidate. The database state
becomes `withheld`, any review-token fields are cleared, and existing approval
entry points refuse it. The actual tool receipt records failure and bounded
feedback so the direct agent or delegated worker can prepare a corrected
candidate. Withheld receipts cannot satisfy delegated goals. Successful reads
and completed branches remain available through the existing recovery machinery.

The gate allows at most three assessed candidates per project/target per task,
refuses an unchanged previously rejected candidate without another critic call
when its declared provenance is unchanged too (fresh evidence permits review),
and never resets model/tool counters. Further prepared candidates are immediately
withheld. Extraction runs once for a valid frozen contract; native failures skip
semantic criticism. Each suitable candidate incurs one critic call. All calls
share the existing budget, including failed generation. Cancellation, exhausted
budgets, malformed or incomplete outputs and unavailable review fail closed;
they never offer an unchecked autonomous candidate for approval. The task can
end partial if there is insufficient budget for correction.

After acceptance, the coordinator still generates the complete frozen human
review and token. Scope, proposal integrity, freshness, expiry, explicit write
permission, backup and byte verification remain unchanged. File freshness is
checked again after model review and immediately before any approved write.
Passing model criticism is not human approval.

## Limits

Requirement extraction and criticism use the same fallible local model. Request
IDs and address grounding constrain fabrication but do not prove correct or complete
interpretation, resolve negation formally, or establish factual truth. A model
can omit a requirement, choose an unsuitable predicate or accept poor prose.
The native predicates certify only their extracted checks. A human must still
review the entire proposed change. This is a selective pre-approval stage for
autonomous mutations, not a universal claim that answers have been verified.

The change does not repair a planner that never reaches proposal preparation.
It adds bounded latency and can withhold a valid candidate if review fails.

## Verification

Offline integration tests exercise the omitted-start-cell A1/B2 mistake through
withholding, correction and actual human approval; semantic correction of prose
without a read; forged argument descriptions; string/number mismatches; source
request-ID/address grounding; preservation; review-call budgets; denial; cancellation;
incomplete output; externally changed files; and delegated worker recovery.
Existing execution/permission fixtures explicitly stub only an accepted critic;
the dedicated review tests exercise the real gate and actual proposal bytes.

The diagnostic harness records structured requirement/review results alongside
planner/worker outputs, never private reasoning. Runtime fingerprints now include
the reviewer, registry and edit lifecycle; a module absent from an older snapshot
is recorded as null. Raw synthetic traces remain in ignored `data/evaluations/`.

```powershell
.\.venv\Scripts\python.exe -m evaluations.workbook_diagnostic --reference-root data/evaluations/proposal-review-baseline --repetitions 2 --output data/evaluations/proposal-review-comparison.json
```

Normal trials include planning and goal checking. Controlled trials inject the
accepted allocation but use real worker generation, requirement review,
permissions, approval and byte checks. Controlled call counts exclude allocation
generation and must not be compared as end-to-end performance.

### Development observations, 7 December 2026

All live checks use the installed local `qwen3:4b` model, digest
`359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`,
with twelve model calls and a nominal 120-second subprocess deadline. Actual
elapsed time is retained; Windows process cleanup can overrun that deadline.
These are small diagnostic samples, not estimates of general reliability.

The initial comparison against `b0b34d6` encountered planning timeouts in both
versions. A separate Ollama probe overlapped the current version's first normal
trial and triggered runner reloading; that pair is inconclusive and excluded
from performance claims. The previous controlled worker passed in one call.
The new controlled worker exposed a malformed extracted path predicate: its
expected filename was empty. That development run was stopped and the invalid
predicate is now rejected before freezing.

A second attempt showed repeated corruption of a copied request quotation.
It was stopped rather than weakening grounding checks. Host-bound request IDs
replace verbatim copying. The resulting four-trial cohort passed both controlled
cases (three model calls and one tool call each, 36.047 and 23.157 seconds).
Both normal trials remained unsuccessful: one produced the A1/B2 error, which
was withheld with the original workbook preserved; another encountered an
unsupported-fact failure before producing an eligible proposal. This shows
protection against that bad edit, not reliable autonomous completion.

The next feedback refinement includes actual cell values and unexpected changes,
rather than only the expected condition. Repeated candidates retain that
specific feedback without another critic call. A final native hardening keeps
boolean True distinct from numeric 1 in whole-sheet preservation checks.
Intermediate cohorts are retained as development evidence and are not combined
with results from different source hashes or presented as a shipping benchmark.

### Final verification

The complete offline suite passed **459 tests**, including 20 dedicated
requirement-review tests. The final local file/report regression cohort passed
**3/3** (file reading, source-based report creation and supplied-text report
creation), with no timeouts and median 39.578 seconds. It uses the retained
reviewer implementation, including the provenance-sensitive duplicate cache.

The last workbook confirmation passed its controlled case in three model calls
and one tool call (30.906 seconds). Its normal case failed after twelve model
calls and two tool calls (97.828 seconds), leaving the original workbook intact.
The planner repeatedly imposed missing-source prerequisites and did not leave
enough budget to complete candidate review. That workbook cohort preceded the
final provenance-cache correction; its source hash is retained separately.
The added offline regression verifies that new evidence can reopen an identical
candidate for criticism, and the final report cases exercise the retained code.

These results support the new approval boundary and its correction mechanism,
not a claim of reliable normal spreadsheet planning. Planner errors before
proposal preparation and model interpretation/recovery errors remain unresolved.
