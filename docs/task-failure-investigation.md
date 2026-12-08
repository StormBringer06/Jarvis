# Text edits, calculations and missing decisions

The earlier interactive-budget comparison failed an exact text edit in all
three modes, and forced delegation failed a calculation and a request missing
a replacement value. Its public reports omit generated arguments and review
details. A separate reproduction used disposable synthetic projects and a local
model, with full synthetic-only traces retained outside Git.

The text reproduction prepared the correct replacement, but the requirement
interpreter asked for the old text in the finished file and invented a
spreadsheet preservation check for a text file. Review withheld the unchanged
candidate and subsequent identical attempts. The requirement schema now offers
only checks applicable to the artefact type, and its instructions distinguish
old match text from requested finished content. Semantic review and separate
human approval remain, and the host does not filter checks by user phrases.

The calculation reproduction interpreted the numbers supplied as inputs as
required quotations in the final answer. The worker obtained the correct
calculation, but the host rejected the answer for not repeating those inputs.
An instruction clarifying this distinction was tested; it did not establish an
improvement and was removed. Explicit literal-output contracts remain enforced;
the host does not silently remove model-generated requirements.

The missing-value reproduction accepted an outcome that omitted the user's
unresolved decision. The model then planned work instead of asking. The existing
interpretation call was tested with clearer instructions about unresolved
decisions. Results did not establish an improvement, so the instruction was
removed. This remains a fallible model judgement, not a host phrase gate.

The matched comparison uses a fresh verified `6068f0e` snapshot, the same
evaluation fixture definitions in both versions, Instant and Delegate's normal
interactive budgets, two differently worded requests per task, a 90-second
per-trial deadline and the installed local model. Version order reverses on the
second repetition. Each paired task uses temporary projects and simulated
permission decisions; actual reviewed writes are checked in fixture files.
Trials are small development examples, not blinded estimates of general
capability. Raw synthetic traces and uniquely named reports remain ignored.

## Observed comparison and remaining work

The candidate and previous runtime each passed 4/6 Instant trials and 1/6
Delegate trials. All text-edit trials failed or timed out for both versions;
Instant arithmetic and ambiguity passed for both wordings on both versions.
Both Delegate arithmetic wordings failed or timed out; the first ambiguity
wording passed on both, while the second failed or timed out. Previous Delegate
had two timeouts; the candidate had three. This does not demonstrate improved
completion, and small fixed fixtures do not establish a broad regression either.

The retained artefact-specific review schema prevents structurally inapplicable
spreadsheet checks on text files. A further revised-model trace still required
the old text in the finished document. A bounded model re-interpretation attempt
repeated the same mistake while consuming another call, so that step was
removed. The user-visible text edit remains unresolved; passing scripted
approval tests cannot establish local-model success. Do not use these results
to claim the interpreter instructions fixed delegated calculation or ambiguity.

The retained runtime differs from the paired candidate: the unhelpful
calculation/ambiguity prompt additions were removed. The separate
re-interpretation probe used an extra temporary review call which was also
removed. Synthetic traces and source snapshots identify each version.
