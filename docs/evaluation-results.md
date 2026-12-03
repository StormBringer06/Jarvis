# Local model evaluation results

Model: `qwen3:4b`; digest `359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`.

Fixture seed: `20261203`. Base revision: `66ad23ca37aaf4efdf3c2e8f0e70bf20f9904af2`. Worktree changes present during the run: `True`.

Cases use temporary projects/files and simulated permission decisions. No personal registry, workspace, external web service or paid API is used.

| Profile | Passed / runs | Deadline overruns | Harness errors | Median case seconds | Generation exhaustions | Schema-valid arguments |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| automatic | 17 / 24 | 4 | 0 | 58.0 | 7 | 13 / 13 |
| non_reasoning | 18 / 24 | 3 | 0 | 9.6 | 0 | 15 / 15 |

| Case | automatic | non_reasoning |
| --- | --- | --- |
| knowledge | 2/2; 12.9s | 2/2; 4.4s |
| writing | 2/2; 20.4s | 2/2; 5.0s |
| quoted_project | 1/2; 15.6s | 1/2; 5.9s |
| infer_switching | 0/2; 221.7s; 1 deadline | 0/2; 32.6s |
| discovery | 2/2; 30.2s | 2/2; 12.6s |
| file_read | 1/2; 108.6s; 1 deadline | 1/2; 67.9s; 1 deadline |
| historical_recall | 1/2; 58.0s | 2/2; 17.2s |
| spreadsheet_edit | 2/2; 76.6s | 2/2; 10.9s |
| report_creation | 0/2; 120.0s; 2 deadline | 0/2; 120.1s; 2 deadline |
| ambiguity | 2/2; 36.0s | 2/2; 6.1s |
| denial | 2/2; 74.6s | 2/2; 7.4s |
| cancellation | 2/2; 56.9s | 2/2; 6.7s |

These are mechanical fixture checks, not a general correctness certificate. Knowledge/writing checks cover only the specified facts and format. Tool-choice checks describe expected roles; other legitimate routes can exist. JSON-schema validity does not prove that a filename, range or proposed value satisfies the request.

Deadline overruns have unknown final counters and answer quality. They are counted separately from completed failures. Median elapsed time includes the deadline value for those censored runs; generation/argument totals cover completed runs only.

Profiles run serially with counterbalanced order on alternate repetitions. Seeded fixtures are paired across profiles; request wording varies between repetitions. Temperature is zero, but repeated local inference is not assumed to be deterministic. This measures the current machine and model, not universal performance.

The initial comparison used case/profile-labelled fixture directories. Future runs use opaque sample directories to avoid those labels appearing in project metadata. Absolute fixture paths and observation IDs can still differ between isolated runs.

The automatic profile retains the existing 2,048-token reasoning attempt and optional non-reasoning retry; non-reasoning action selection allows up to 4,096 generated tokens. Both profiles keep the same six-model-call and twenty-tool task limits.

The source hashes in the JSON report identify the runtime and harness used, including uncommitted changes. Permission grants and exact review tokens are never copied into this summary.

## Selected change

Production now defaults to non-reasoning action selection. The six-call and
twenty-tool task limits, context inference, permissions and host-controlled
composition reasoning remain unchanged. The previous automatic setting can
still be selected explicitly with `LocalAgentModel(action_reasoning=None)`.

The 18/24 versus 17/24 result is too small to establish an accuracy advantage;
the decision is based on substantially lower measured latency without an
aggregate success reduction in this corpus. Both profiles still failed the
switching workflow through bad file targets despite correct context IDs, both
misclassified one quoted-name writing request, and both exceeded the report
creation deadline. No phrase-matching correction was added for those failures.

After selecting the default and removing case/profile labels from fixture paths,
a separate confirmation passed all six repeated knowledge, historical-recall
and workbook-editing checks, with no generation exhaustion or deadline overrun.
The four checked argument objects passed their schemas. This confirms only
those scenarios and does not erase the failures in the broader comparison.

Original local comparison JSON SHA-256: `8df2eb8a7b14d5d0749c495dcf4bf4a765dc813a594e7687b45066c0b2b2f0e8`.

Confirmation completed: `2026-12-03T13:49:24.815109+00:00`. Full JSON files remain in ignored `data/evaluations/`.

Final offline validation: **327 regression tests passed**, with source syntax and local documentation link/fence checks.
