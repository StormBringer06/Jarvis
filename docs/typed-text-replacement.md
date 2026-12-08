# Reviewing exact text replacements

The reviewer previously represented a requested replacement using independent
`text_contains` and `preserve_text` checks. The local model repeatedly treated
the old match as text required in the finished file, blocking a correct edit.

The requirement interpreter can now return a typed `text_replacement` check
with distinct `old_text` and `new_text` fields. The host validates both strings
against the identified user request, then checks the actual before/after file
contents for one exact replacement and unchanged surrounding text. It preserves
the original byte-order mark and recognises the file's newline convention. This
does not use a request-phrase gate: the model interprets the task and selects
the check. Other text requirements continue using the existing check types.

The check is suitable for a single explicit replacement with unique original
text; requests with several changes or source-derived targets still need the
other review paths. The model can misinterpret or omit a requirement, and the
native check does not establish semantic intent. The existing model critic,
complete diff, separate human approval, stale-file checks and permissions remain.
Neither an interpreted check nor successful proposal writes the file.

The initial development probe passed the previously failing synthetic edit with
one tool call and four model calls, including candidate criticism and fixture
approval. That is not independent evidence of general reliability. A separate
matched comparison uses a fresh `8f395ad` source archive, two existing text
wordings, supplied-text report controls, Instant and Delegate budgets, serial
inference and a 90-second per-trial deadline. Both versions use temporary
projects and fixture approval. These are small development examples and the
wordings are visible to developers; they are not a blinded benchmark.

## Comparison on 8 December 2026

The recorded cohort is `typed-replacement-8f395ad-20261208-86243fc7`, using
local `qwen3:4b` and identical interactive budgets in each pair. Previous and
candidate source snapshots, hashes and raw synthetic results are retained in
ignored evaluation data. Version order reversed for the second wording.

| Case | Previous | Revised |
| --- | --- | --- |
| Text edit, Instant | 0/2 passed | 2/2 passed |
| Text edit, Delegate | 0/2 passed, one timeout | 2/2 passed |
| Supplied report, Instant | 0/2 completed, both timed out | 0/2 completed, both timed out |
| Supplied report, Delegate | 2/2 passed | 2/2 passed |

All four revised text edits passed the exact-file and approved-write oracle.
The four Instant report timeouts make that control inconclusive; their model
and tool counts are unknown. The text tasks are the same two development
wordings used during the investigation, so this is evidence for this failure
mode rather than a general success-rate estimate. The distinct delegated
arithmetic and ambiguity failures remain unresolved.

The final offline regression suite passed **488 tests**, including native
replacement/preservation checks, request grounding, candidate review and
separately approved application.
