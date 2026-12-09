# Feedback for an empty-tool task

A synthetic exact-reference trace showed a delegated planner returning a
composition task with `kind=tool` and no tool. Native validation rejected the
plan. Its feedback said only that a tool worker needs a registered tool; the
model then selected an unrelated file reader for the supplied reference and
encountered permission denial.

The validation feedback now explains both valid alternatives: a tool task must
select an appropriate authorised tool, while work using already available
inputs can use a reasoning task with an empty tool. A child plan remains a
separate option. This changes no routing, permissions, tool scope, call budgets,
or native validation. The model still chooses the plan and can choose badly.

An initial experiment added conditional kind/tool constraints to the structured
plan schema. A matched local comparison completed 5/8 cases previously and 4/8
with the experimental schema, with one timeout on each. Both versions failed
both exact-reference trials; the experimental version also failed one text-edit
control that the previous version passed. These small development trials cannot
establish a general regression, but they do not support retaining the added
schema. It was removed; its source snapshot and raw report are retained under
`typed-plan-4c59774-20261208-1bdf59e2` in ignored evaluation data.

The feedback-only comparison uses the same verified `4c59774` snapshot, local
`qwen3:4b`, shared Delegate budget, two wordings and a 90-second deadline.
Exact-reference and arithmetic tasks are compared alongside file-answer and
text-edit controls. Version order reverses on the second repetition. Synthetic
fixture projects and simulated permissions are used throughout. The feedback
candidate and report have their own unique retained paths. The tasks are
developer-visible and the sample is too small to establish general reliability.

## Feedback comparison results

The retained run is `plan-feedback-4c59774-20261208-dacb7ea5`. The previous
and revised runtimes each completed **5/8** trials, with one timeout each.

| Case | Previous | Revised |
| --- | --- | --- |
| Exact reference | 0/2 | 1/2 |
| Arithmetic | 1/2, one timeout | 0/2, one timeout |
| File answer | 2/2 | 2/2 |
| Text edit | 2/2 | 2/2 |

Both revised exact-reference trials encountered the empty-tool validation
issue; one subsequently completed without a tool. The other remained blocked.
The previous trials failed after selecting an unrelated denied file tool.
Successful file answers required a real observation, and successful text edits
passed the actual approved-file check. Timeout model/tool counts remain unknown.
The overall completion rate is unchanged; the evidence supports a narrower
improvement in repair guidance, not a general accuracy or speed claim.

The final offline regression suite passed **490 tests**, including the empty-tool
correction path and existing permission and scope checks.
