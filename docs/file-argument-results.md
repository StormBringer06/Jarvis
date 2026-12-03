# Scoped file argument reliability

The reproduced failure selected the correct Beta project and read tool, then
supplied `Beta/notes.txt` to a tool already rooted in Beta. Its valid JSON schema
shape concealed an incorrect target: the intended argument was `notes.txt`.
No project-selection or request-wording exception is needed to explain this.

The change has three parts:

- A shared relative-path/line contract across scoped readers and proposals.
- A model-visible tool copy bound to its trusted registry root, plus only
  previously returned successful locators from that same scope. This metadata
  performs no new scan/read and does not restrict the model to listed names.
- The full selected argument schema is now prompt text as well as Ollama's
  output format, exposing field descriptions/defaults rather than only structure.
  Prompt budgeting counts the exact schema once. Source-read errors include the
  requested path, scope, rejection reason and general correction guidance.

Paths are never silently rewritten. A genuine nested `Beta/notes.txt` remains
readable when Beta is a subfolder inside the current root. Permissions, linked
and protected-path checks, chat selection modes and task budgets are unchanged.
The model still chooses tools, retries or clarification; failed receipts remain
failed and cannot serve as source observations.

## Comparison and limits

| Run | Checked scenarios | Passed | Deadlines |
| --- | ---: | ---: | ---: |
| Baseline reproduction | 2 | 0 | 1 |
| Contracts/scope metadata, without schema prompt grounding | 14 | 10 | 0 |
| Full selected-schema prompt grounding | 14 | 14 | 0 |

The baseline has only direct-read and Infer-switching cases, once each; it is not
a matched fourteen-run comparison. The next two runs use the same seven families
and two repetitions: direct read, Infer switching, discovery, historical recall,
workbook editing, denial and cancellation. The contract-only attempt remained
unreliable and is recorded rather than omitted.

In the final run all fourteen checks passed. Both direct reads and all four
project-scoped switching reads supplied `notes.txt`, with correct source codes
and preserved Infer mode. Discovery, recalled snapshots, reviewed workbook bytes
and permission denial/cancellation checks also passed. The seventeen checked
argument objects passed their schemas, with no generation exhaustion or deadline
overrun. This small fixture corpus does not establish universal reliability or
resolve unrelated quoted-name inference/report-generation limits.

## Final run detail

Model: `qwen3:4b`; digest `359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`.

Fixture seed: `20261203`. Base revision: `2782735f56e5c9740245289492b09c57dffba4d6`. Worktree changes present during the run: `True`.

Cases use temporary projects/files and simulated permission decisions. No personal registry, workspace, external web service or paid API is used.

| Profile | Passed / runs | Deadline overruns | Harness errors | Median case seconds | Generation exhaustions | Schema-valid arguments |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| non_reasoning | 14 / 14 | 0 | 0 | 13.6 | 0 | 17 / 17 |

| Case | non_reasoning |
| --- | --- |
| file_read | 2/2; 19.5s |
| infer_switching | 2/2; 35.5s |
| discovery | 2/2; 13.0s |
| historical_recall | 2/2; 16.3s |
| spreadsheet_edit | 2/2; 13.2s |
| denial | 2/2; 8.2s |
| cancellation | 2/2; 7.9s |

These are mechanical fixture checks, not a general correctness certificate. Knowledge/writing checks cover only the specified facts and format. Tool-choice checks describe expected roles; other legitimate routes can exist. JSON-schema validity does not prove that a filename, range or proposed value satisfies the request.

Deadline overruns have unknown final counters and answer quality. They are counted separately from completed failures. Median elapsed time includes the deadline value for those censored runs; generation/argument totals cover completed runs only.

Profiles run serially with counterbalanced order on alternate repetitions. Seeded fixtures are paired across profiles; request wording varies between repetitions. Temperature is zero, but repeated local inference is not assumed to be deterministic. This measures the current machine and model, not universal performance.

This run uses opaque sample directories so case/profile labels do not appear in project metadata. Absolute fixture paths and observation IDs can still differ between isolated runs.

The automatic profile retains the existing 2,048-token reasoning attempt and optional non-reasoning retry; non-reasoning action selection allows up to 4,096 generated tokens. Both profiles keep the same six-model-call and twenty-tool task limits.

The source hashes in the JSON report identify the runtime and harness used, including uncommitted changes. Permission grants and exact review tokens are never copied into this summary.

## Provenance

- `file-arguments-before.json`: SHA-256 `9ce297539e7e39cedd016e4d4d4b1730bdff3b7f70f185d30b6ff6eff58ac4a7`.
- `file-arguments-after.json`: SHA-256 `9b080bfc3366684585dac705a336d0b786e88dafc1a5e39e97bbc14b3a7ac2d5`.
- `file-arguments-grounded.json`: SHA-256 `d7afa3aa69f80ff3c7d2ddaa7c9549c59ffe8539d8fdd4ebf0abc0e6ea59ab0d`.
- Shared file contract: SHA-256 `5e2e16d416f7950d3d65faef75f493c8e8426f66989ca1031203116e833b1c6c`.

Full synthetic JSON remains under ignored `data/evaluations`; no personal registry or source files were used.

Offline verification: **335 regression tests passed**.
