# Workbook planning and worker diagnosis

These development checks on 6 December 2026 separate task allocation from
spreadsheet argument generation. They use local Ollama `qwen3:4b`, digest
`359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`,
a twelve-model-call ceiling and a 120-second deadline per trial. These small
diagnostic samples do not estimate general reliability.

## Method

`evaluations.workbook_diagnostic` runs the existing spreadsheet fixture in two
modes. Normal mode forces delegation through the production planner and goal
checker. Controlled mode injects an accepted outcome and one scoped proposal
worker, leaving real worker generation, registry execution, permissions, approval
and workbook-byte checks intact. Its model-call count excludes planning and goal
checking, so it is not an end-to-end speed comparison.

Both modes request numeric 17 in `Data!B2`, number format `0.00`, and preservation
of other cells and the Notes sheet. Two repetitions use different request
wordings. Temporary projects and databases never touch the personal registry.
The synthetic harness approves proposals to inspect the resulting file; a real
user must review and approve the actual proposed changes.

Structured planner/worker outputs, arguments and host rejections are recorded,
including completed trace events before a timeout. Private reasoning is not
recorded. Reports retain model/runtime hashes; raw traces stay in ignored
`data/evaluations/`. Paired comparisons run serially, reverse version order on
alternate repetitions, and fix the Python hash seed.

```powershell
.\.venv\Scripts\python.exe -m evaluations.workbook_diagnostic --repetitions 2 --output data/evaluations/workbook-diagnostic.json
```

Add `--reference-root PATH` for a separate source snapshot, or `--modes normal`
for ordinary delegated allocation only. No model download is performed.

## Concrete faults and corrections

The initial normal trace failed before spreadsheet execution. The planner mixed
a file path with a resource selector (`book.xlsx/Data!B2`), and allocated a
reasoning-only task to rediscover the active project. The planner had project
metadata but the worker did not. Controlled allocation produced the correct
proposal in one model call and one tool call.

Workers now receive the bound project identity and scoped tool registrations.
Instructions distinguish metadata from evidence of file existence or contents.
Goal contracts separate file paths from worksheet/cell selectors. Planner and
checker instructions distinguish literal source-content requirements from
existence, access and preservation conditions checked during tool execution.
Genuine source requirements remain.

The workbook input description incorrectly required headers for all writes.
It now requires headers only for table creation. Ordinary cell updates contain
the requested values at `start_cell`, without an added header.

A selected listing tool with no arguments previously incurred another model
call merely to generate `{}`; the model could invent a blocking condition
instead. Argument generation is now skipped only when both the input schema
and inspectable native callable take no arguments. Proposal tools are excluded.
Selection, permissions, cancellation, budgets, execution and evidence validation
retain their existing host controls. No request-phrase matching or mandatory
read-before-write workflow was added.

## Results and limits

| Development cohort | Normal delegation | Controlled worker |
| --- | --- | --- |
| Previous runtime `fde066b`, paired comparison | 0/2 | 2/2 |
| Initial context/path/header corrections, same paired run | 1/2 | 2/2 |
| Additional operational-condition clarification | 1/2 | Not repeated |
| Retained runtime, including no-argument shortcut | 0/2 | Not repeated |

All four controlled trials in the paired run used one real model call and one
tool call. The clarification cohort's successful normal trial used four model
calls and one tool call; its failure exhausted twelve calls without a tool.
Changes between cohorts have separate runtime hashes in the reports. Later
cohorts are not paired comparisons, and controlled successes do not prove that
the retained runtime always succeeds.

The retained normal failures show two distinct remaining problems:

* One worker supplied numeric 17 but omitted `start_cell`, whose default is A1.
  The approved synthetic proposal therefore wrote A1, left B2 blank and failed
  preservation checks, although formatting targeted B2. Registry success and
  valid schema arguments did not establish task correctness.
* Another repeatedly asserted that the workbook did not exist without executing
  an observation tool. Recovery exhausted twelve calls without a tool call.
  Earlier traces also contained tool tasks with no selected tool.

These failures remain visible. The changes correct missing context and
misleading contracts; they do not establish reliable end-to-end delegated
spreadsheet work. Human proposal review remains essential. Goal receipts do not
independently verify every cell instruction.

An intermediate Auto-mode UI cohort passed spreadsheet editing and file reading,
but both report cases exceeded the deadline (2/4 overall). A later explicit
twelve-call delegated cohort passed file reading, source-based report creation
and supplied-text report creation (3/3). These different routes and development
versions must not be combined into one success rate.

On the retained runtime, the same three explicit delegated regression cases
passed again (3/3, no timeouts, median 49.828 seconds). This is one repetition
per case. It verifies those examples after the final shortcut change, without
overriding the failed spreadsheet results above.

Offline verification: `python -m unittest discover -s tests -v` completed all
439 tests successfully. New checks cover project metadata without fabricated
reads, corrected workbook paths through actual approval, permission enforcement
for no-argument execution, and partial diagnostic trace parsing.

The next architectural question is how to validate proposed mutations against
the requested target and preservation constraints before asking for approval.
That needs a general design rather than another wording-specific instruction.
