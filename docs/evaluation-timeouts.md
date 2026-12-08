# Evaluation timeouts and new task comparison

The evaluation runners launch isolated fixture workers with a wall-clock
deadline. On Windows, a virtual-environment Python launcher can spawn another
interpreter. Terminating only the launcher can leave a descendant holding an
output pipe open. This is a plausible cause of earlier overruns, but the old
traces do not prove the cause of each overrun.

The shared process guard starts a base-interpreter guardian. The guardian owns
a Windows kill-on-close job; a separate member joins the job before launching
the fixture worker. On timeout the runner terminates the guardian, which closes
the job and ends member processes and their descendants. On POSIX the worker
starts in a new process group which is killed on timeout. Temporary output files
preserve partial progress without waiting for inherited pipe handles to close.
Job setup errors fail the trial rather than silently running without containment.
This controls local worker processes, not the separately running Ollama server;
the model server may still need time to stop an in-flight request.

Offline tests use real processes, including a descendant that would create a
delayed marker if it survived. They check completion status, partial output,
bounded timeout and descendant termination without model inference.

The comparison adds five new fixture tasks: arithmetic, an observed file answer,
an exact text edit, an explicit workbook change and an ambiguous request. They
use synthetic projects and the real registry, permissions and separately
approved file writes. Instant uses the interactive six-call limit; Auto and
Delegate use the interactive delegated ceiling of 32 calls, retaining the shared
twenty-tool-call limit. A single trial per case and mode is diagnostic, not a
general success-rate estimate or a controlled comparison at equal budgets.
The task examples and checks are visible in the repository, so this is a fresh
development set, not an independently blinded benchmark. Task order and mode
order are fixed in this initial cohort; warm-up and order effects are possible.

## Results, 8 December 2026

The retained run `heldout-026b623-20261208` has a unique suffix and raw JSON in
ignored evaluation data. It used the installed local `qwen3:4b`, the recorded
model digest and source hashes, seed 20261208 and a 120-second worker deadline.
All 15 trials finished without a timeout or harness error. No tuning occurred
between these trials. The guard docstring was corrected afterwards; its executable
code is unchanged from the version with the recorded hash.

| Task | Instant: result / model calls / tool calls | Auto: result / model calls / tool calls | Delegate: result / model calls / tool calls |
| --- | --- | --- | --- |
| Arithmetic | Passed / 3 / 1 | Passed / 3 / 1 | Failed / 17 / 5 |
| File answer | Passed / 3 / 1 | Passed / 3 / 1 | Passed / 3 / 1 |
| Exact text edit | Failed / 6 / 2 | Failed / 6 / 2 | Failed / 13 / 2 |
| Workbook edit | Passed / 4 / 1 | Passed / 4 / 1 | Passed / 6 / 1 |
| Ambiguity | Passed / 1 / 0 | Passed / 1 / 0 | Failed / 32 / 0 |

The spreadsheet check inspected the actual approved file; the text check required
an exact approved replacement; the file answer required an actual observation.
The ambiguity check required clarification, no proposal and unchanged bytes.
Delegate repeatedly attempted work on the arithmetic and ambiguity trials; its
arithmetic tool receipts were successful, but the requested answer did not
complete. All modes failed the text edit. Reported medians were 15.204, 10.469
and 56.735 seconds respectively; these five fixed-order trials do not establish
a general speed difference. Nor do they show that delegation cannot improve
other, more complex tasks. The outcome argues for investigating the failed
text and delegated paths before expanding the architecture.
