# Architecture review — 3 December 2026

This review covers the supported browser/CLI paths, context and history selection,
Ollama adapter, registry, permissions, tool implementations, file approvals,
SQLite persistence, Windows launcher/pickers, local Git MCP and retained prototypes.
It uses code inspection and offline regressions. Live local-model evaluations are
reported separately; passing host tests is not a certificate of model competence.

## Overall assessment

The core boundary is coherent: the model requests registered operations, the host
authorises exact effects/scopes, adapters validate inputs, and writes require an
immutable review followed by byte verification. Task history, source observations
and factual correctness remain distinct. Inference stays in Ollama; no paid API,
new document capability or external integration was added.

The previous routing layer was inconsistent with that boundary. Phrase matching
could prevent the model from requesting an operation even when the host could
safely present it for approval. That was a genuine architectural problem, not
merely a weak-model limitation.

## Implemented after explaining the design

| Previous behaviour | Current behaviour |
| --- | --- |
| Project names, file suffixes and action words determined project scope | The LLM chooses General, a registered ID or clarification in Infer mode |
| Project-name mentions could override a manually selected project | Explicit General/project choices are authoritative; Infer enables dynamic switching |
| Capability phrases chose specialist workflows in normal CLI requests | Natural language uses the agent; only arithmetic syntax and explicit specialist options bypass it |
| Creation vocabulary determined whether project creation was offered | The registered capability can request its own exact host approval, independent of wording |
| Search grammar determined which query could reach a popup | The model proposes a bounded query; each exact query gets its own decision |
| Page requests were restricted to URLs extracted from the initial message | The model can propose a validated public URL, including a search result; each URL needs approval |
| Project creation assumed no old file tools were registered | An approved transition retires previous file registrations before binding the new root; receipts survive |
| Context classification had no shared execution budget | Classification consumes the same model-call budget as action/argument generation and retries |

Context inference receives bounded project/attachment metadata, a weak recent-ID
hint and at most two earlier user requests from the same chat. It receives no
other projects' assistant read results or other chats' conversations. IDs, action
shape and explicit modes are checked by code. Invalid/unfinished inference asks
for clarification; it never selects a project through a lexical fallback.

The old word gates in `project_selection.py`, `choose_capability`, project-creation
eligibility and search-query extraction have been removed. The unsupported
source graph/router have since been retired; the explicit source specialist uses
the coordinator, independent helpers and the normal registry.
Remaining regular expressions parse/validate arithmetic syntax, URLs, filenames,
cell references, citations, approval tokens or API routes. Source-inspection term
ranking influences a bounded static excerpt, not tool eligibility or permission.

## Code clean-ups and correctness fixes

- Coordinator system instructions now reach the actual model during action and
  argument generation. Previously the JSON adapter silently discarded them.
- Removed the contradictory `/no_think` message hint; the Ollama reasoning option
  remains the authority. No private reasoning is exposed as a user reply.
- Cancellation blocks even pre-granted computation before dispatch, and the
  coordinator stops starting further inference after cancellation.
- Setup and manual router evaluation scripts no longer register projects, create
  folders or run inference merely because test discovery imports them.
- Regression cleanup cancels outstanding application approval waiters before
  releasing the temporary database.
- Removed unused imports and an unreachable duplicate URL check, corrected stale
  comments and sidebar scope labels, and declared the already-used Windows
  shortcut dependency (`pywin32`, Windows only).

## Important retained limits

- Six model-call attempts and twenty dispatched tool calls per task; inference
  and retries share that allowance. Infer mode costs a context call. Literal
  arithmetic syntax requires neither context classification nor inference.
- One-shot CLI file/Git pre-grants require an explicit `--project NAME`; semantic
  selection alone cannot receive a pre-grant.
- Scope is one selected project per task, with a host-controlled transition after
  approved project creation. This is not autonomous, unrestricted filesystem access.
- Projects own attachment references; chats own turns. Only short, same-scope
  conversation excerpts reach the execution agent. Snapshots are task-local and
  do not restore grants when a chat is resumed.
- File tools use bounded formats, protected paths and linked-path checks. These
  are application controls, not an OS sandbox. The sensitive-filename denylist can
  reject benign names and cannot identify every secret by content.
- A source declaration proves only that an observation exists. The model can
  misclassify a source-based output as generated or misinterpret real evidence.
- XLSX formulas are validated within a restricted profile, not recalculated.
  Approved bytes and supported syntax are verified; business correctness is not.
- The unsupported graph/router entry points have been retired. Source helper
  imports remain compatible through `source_workflow.py`; its old `app` and
  `initial_state` APIs are removed. `test_router.py` runs the supported context
  evaluation. Production consumers use independent source helpers and records.

## Follow-up improvements and status

1. **Implemented: repeatable local model evaluation.** Twelve scenario families
   run with seeded temporary fixtures, real permission waiters, independent file
   outcome checks, repeated profiles and deadline accounting. The initial 48-run
   comparison supports non-reasoning action selection for latency; composition
   reasoning remains available. The suite neither downloads models nor adds
   wording-specific routing. [Results and limits](evaluation-results.md).
2. **Implemented: separate source helpers and shared records.** Production source
   schemas/citation checks now live in `source_helpers.py`; shared host records
   live in `records.py`. The unsupported graph and router were retired. Their
   useful source/path/coverage tests now exercise supported helpers, coordinator
   and registry behaviour; prototype-only planner/reviewer state tests were removed.
3. **Implemented: structured host reviews.** One frozen review record carries
   scope, hashes, checks, expiry, display text and the private approval token.
   Browser approval consumes it directly, avoiding a second review/token and
   display-text parsing. CLI rendering remains available; tokens are no longer
   included in saved task text or receipts. Existing approval checks remain.
4. **Implemented: bounded conversation and source recall.** Complete-prompt
   budgeting includes catalogue/schema costs, generation allowance and a safety
   reserve. Recent same-scope conversation and evidence fit within that estimate.
   Original source receipts supply a bounded same-chat/project index; the model
   can choose dated recall after renewed scope permission or a fresh source read.
   Recall preserves version/coverage and never certifies current freshness.
   Token sizing is explicitly estimated without a downloaded tokeniser; actual
   Ollama usage and prompt-shortening are also recorded in diagnostics.
5. **Implemented: displayed-destination guard and graceful shutdown.** Attachment
   requests carry the displayed project as well as the chat/mode. Stale requests
   are rejected; attaching files/folders never pins an inferred chat. Authenticated
   shutdown rejects new work, denies pending approvals and waits for dispatched
   operations rather than force-killing the process. Tabs still share selection.
6. **Implemented: diagnostics without reasoning.** Per-run model events record
   stage, selected tool, generation outcome, duration and available token counts
   independently of tool receipts. Context/argument exhaustion, retries and
   invalid output are distinguishable. Incomplete combined action/reply JSON
   remains action-selection exhaustion when the intended action is unknown.
   No prompts, model output, objectives, tool arguments or private reasoning are
   stored in these events. Browser job/history data and live evaluations expose
   these operational records; approval preserves the original inference counters.

Item 1 now has a repeatable evaluation suite and recorded Qwen3 4B comparison.
Additional local models remain optional; none were downloaded. Non-reasoning
selection is the first measured tuning change. Small mechanical checks and
schema-valid tool arguments do not certify general model-answer correctness.

Items 4 and 5 were subsequently authorised and implemented. The complete design,
resource bounds, token-estimation limit and permission/freshness rules are in
[the architecture guide](architecture.md). Existing source receipts are reused
without a duplicate cache or a schema migration. No lexical workflow gates were
added. The local historical-recall evaluation passed: after a temporary source
changed, the model recalled its earlier unpredictable code in four model calls
and one recall operation. This is one fixture, not a general reliability claim.

## Live evaluation findings

Previous audit verification: **305 regression tests passed**, alongside the
JavaScript syntax check and local documentation link/fence checks. These tests
exercise host boundaries with scripted model outputs and temporary databases.

The refreshed scoped attachment-read path passed with an unpredictable reference
code from a temporary file. The complete inferred-chat version also passed: the
chat remained in Infer mode, the model chose the attached project's context,
read the real fixture and answered correctly within five shared model calls.
Read approval was simulated only for temporary fixture scopes; no personal files
or registry were used.

The metadata-only context evaluation is deliberately retained as a failing
baseline. With the final non-thinking, single-choice schema, Qwen3 4B selected
General for a knowledge question and the correct project for an attachment
request, but selected that project for a writing request that merely quoted its
name. A private-reasoning comparison exhausted its allowance on two cases and
was not adopted. No phrase exception was added to hide either failure. These
small checks demonstrate execution and model limitations, not broad reliability.

## Follow-up verification

The changes for items 2, 3 and 6 passed **307 offline regression tests**.
Useful prototype source/path/citation checks were migrated to the supported
coordinator, registry and helpers; obsolete graph-state tests were retired.
New regressions cover model-stage exhaustion, retry accounting, private-content
exclusion, additive database migration, chat isolation/deletion and exactly one
browser review while preserving inference counters through approval.

The follow-up live attachment-read evaluation passed against the installed Qwen3
4B model, using temporary files and a temporary registry. The chat stayed in
Infer mode and returned an unpredictable code from the actual attached file.
It used six shared model calls and one file read. Two action-selection attempts
exhausted their generation allowance (about 70 and 78 seconds); their counted
non-reasoning retries selected the reader and produced the final answer. The
stage/token diagnostics expose this cost without revealing private reasoning.
This is one successful fixture, not a general reliability or performance claim.
JavaScript syntax and Python compilation checks also passed.

## Context and lifecycle verification

Items 4 and 5 passed **319 offline regression tests**, JavaScript syntax and
local documentation link/fence checks. Tests cover same-chat/project recall,
renewed grants, changed/deleted source snapshots, retired scopes, exact cached
web URL grants, prompt packing and coverage flags, Infer attachment destinations,
authenticated shutdown, pending approval cancellation and waiting for in-flight
inference without dispatching a later tool. The live temporary historical-source
fixture passed in four shared model calls and one recall operation.
