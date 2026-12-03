# Report-generation investigation

Measured on 3 December 2026 with the installed local `qwen3:4b` model,
digest `359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`.
No model was downloaded and no paid API was used. Fixtures used temporary
projects and databases, with simulated permissions and separate write approval.

## Finding

Report generation remains unreliable within the existing deadline. This change
does **not** establish a faster, reliable report workflow. The initial successful
report took 115.9 seconds: reading and action selection accounted for about
25 seconds, while argument/content generation took 90.3 seconds and 2,725 output
tokens, including private reasoning. The other initial report exceeded 120 seconds.

Disabling composition reasoning reduced latency but produced incomplete tasks,
missing provenance, invented inputs or premature proposals. Extra planning also
consumed the available time. These configurations were not adopted as defaults.
The retained configuration still uses direct action selection and private
composition reasoning, with the original six-call and 4,096-token allowances.

| Configuration/stage | Passed | Timed out | Median seconds |
| --- | ---: | ---: | ---: |
| Initial runtime | 1/2 | 1/2 | 118.0 |
| Direct composition, first trial | 0/2 | 0/2 | 28.5 |
| Direct composition, evidence-packing revision | 1/2 | 0/2 | 14.9 |
| Direct composition, reordered argument contract | 0/2 | 0/2 | 13.3 |
| Private initial planning only, experimental | 1/2 | 1/2 | 113.8 |
| Extra private composition planning, experimental | 0/2 | 2/2 | 120.0 |
| Composition contracts with rewritten action guidance | 0/2 | 2/2 | 120.0 |
| Retained configuration, established action guidance | 0/2 | 1/2 | 67.0 |

These are small, sequential development trials with changing prompts, not a
controlled statistical comparison. Deadline observations are censored; completed
model/tool counters are unknown for killed workers. A failed fast run is not a
performance success. Checks require the actual output file, exact fixture owner
and random reference code, declared source observations and a successful approved
write. Neither the deadline nor the checks were relaxed.

## Retained changes

The broad action-guidance rewrite was also discarded after a historical-recall
control repeatedly recalled a snapshot instead of answering. The established
guidance is retained, with conversational writing distinguished from requested
file creation. Live controls remain sensitive to wording and inference variation;
restoring guidance does not establish general reliability.

The catalogue previously could fit while crowding out returned evidence. Action
selection now compacts descriptions further when needed to retain at least the
latest short result, or a bounded excerpt of a long result. This protects actual
evidence without requiring a read. Long-source excerpts retain explicit coverage
limits; requested output documents are never shortened to fit.

Tool contracts distinguish source filenames from source contents. Proposal
argument schemas expose only current-task observation IDs, with provenance before
the document body. Host validation still resolves IDs independently. A model can
still misdeclare the basis of its content: these controls do not verify factual
support. No phrase matching, automatic source read or fixed report sequence was
introduced. Experimental task-state fields and extra planning modes were removed.

UI generation now reports host-written stage/elapsed messages, supports
cancellation between received chunks, closes abandoned streams and rejects a
stream without a completion marker. Drafts/private reasoning never become UI
messages or dispatchable payloads. A stalled first chunk can still delay
cancellation until the local request resumes or times out. Complete proposals
retain separate human approval before writes.

Full trial JSON, model diagnostics and source hashes remain in ignored
`data/evaluations/report-*.json`. The retained configuration is reproducible with:

```powershell
.\.venv\Scripts\python.exe -m evaluations.suite --cases historical_recall spreadsheet_edit report_creation --profiles non_reasoning --repetitions 2 --output data/evaluations/report-retained.json
```

Report reliability needs further model/runtime work. The current evidence does
not justify replacing source checks with guessed facts, raising budgets by
default, or adding wording-specific workflow gates.

## Verification and remaining failures

The final full offline run passed **345 tests**. A subsequently added catalogue
compaction regression also passed in the **14-test** local-model module run.
These include real UI job cancellation during streamed composition, task-local
callback isolation, absent completion markers, length exhaustion, source-ID
isolation and evidence reservation. Offline tests use scripted responses; they
verify host behaviour rather than local-model intelligence.

The initial live controls passed **7/8**: knowledge, writing, discovery, file
reading, ambiguity, denial and cancellation passed; historical recall repeated
the same tool until its budget was exhausted. After restoring established action
guidance, workbook edits passed **2/2**, historical recall passed **1/2**, and
reports passed **0/2**. One report answered after reading without creating a
file; the other timed out during composition. The failed recall answered without
obtaining the historical code. These remain model-level failures and are not
hidden by passing host regressions.
