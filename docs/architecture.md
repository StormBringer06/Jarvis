# Jarvis architecture and next steps

Jarvis is one local assistant with many capabilities. LangGraph coordinates tasks,
Ollama serves a shared local model, Python executes tools, and SQLite stores local
project metadata and audit records. No paid model API is required.

For normal use, the temporary [local chat web app](web-app.md) provides inferred
project context, native file/folder pickers, conversations and permission pop-ups.
Double-click the `Jarvis` shortcut;
the terminal CLI remains available for testing and advanced maintenance.

Natural web chat uses [semantic tool selection](semantic-agent.md): the model
understands the request and selects tools from the scoped registry. The host
owns permission, budgets and approval. Wording-specific example-table routing
has been removed. Explicit specialist workflows remain available for testing.

## Change from the prototype

The universal Planner → Executor → Reviewer loop has been replaced in the CLI by
a coordinator with task-specific workflows. A second call to the same model is
useful criticism, but does not independently verify an answer. Repeating that loop
for arithmetic, file reads, conversation, and future browser actions is expensive
and gives a misleading common `approved` flag.

Complex requests can now enter [adaptive delegation](delegation.md) from the
existing first semantic decision. A planner declares goals and dependencies;
scoped specialist workers can delegate further under host-owned state, shared
budgets and the same registry. Simple requests retain the direct path. This is
not a universal reviewer loop, and model judgements remain unverified.
The UI response mode defaults to Auto. Instant disables delegation in task-local
model choices and at the host boundary; Delegate starts the planning capability
without an action-selection call. Modes do not change project context or grant
permissions. Interactive delegated work has a shared 32-call ceiling, while
direct work retains six calls.
Delegated workers receive branch-specific requirements. Host preflight checks
reject unsuitable allocations before dispatch, and recovery distinguishes
argument corrections from replacement tasks. Repeated failures without actual
progress stop bounded work while preserving completed answers and unfinished
goals; model judgements remain unverified.
Delegation [interprets requested outcomes before planning](intent-and-assumptions.md),
using the existing checker independently of a workflow draft. Fixed contracts
remain separate from tentative planning assumptions, which the root can revise
for pending work. Normal delegation still starts with two shared-budget calls;
invalid interpretation can receive one bounded correction. Direct requests incur
no new stage. Interpretation is fallible and grants no execution authority.
Answer-producing workers may use a registered tool and finish from its actual
result inside the same logical task. The host checks completion after gathering
the inputs, rather than requiring separate planner-created read/answer nodes.
Successful tool results survive answer retries; execution alone cannot satisfy
an answer goal. Scope, budgets, evidence checks and write approval still apply.
Proposal-producing workers likewise own a bounded internal tool loop. They can
gather inputs, inspect state or calculate before choosing a scoped producing
tool. Completion requires actual matching proposal receipts, not a successful
read or a model declaration. Partial proposals retain independent approval
states; no worker can apply them or broaden its tool scope.

[Scoped recovery packets](recovery.md) bind failed arguments, actual tool
results and unmet requirements for both the correction worker and coordinator.
Worker claims remain distinct from observations. Replacement workers can target
only pending goals and retain completed evidence/proposals; host denial and
budget exhaustion remain terminal boundaries. This adds context and native
validation without another model stage or a fixed task workflow.

[Tool and recovery contracts](tool-recovery-precision.md) expose workbook
positioning defaults and exact text-replacement semantics. Native review failures
carry typed expected/actual candidate differences. Replacement plans use fresh
local task-ID choices; native membership/cycle checks still run before dispatch.

Review may ground a discovered worksheet cell in a successful authorised range
read of the same scope, path and original workbook bytes. This establishes that
the cell was observed, not that it is the intended semantic target; the model
critic and human approval remain fallible and separate.

For a single explicit text replacement, [typed review](typed-text-replacement.md)
can check the requested old/new strings against the actual candidate and retained
surrounding content. Interpretation remains fallible and approval remains separate.

`main.py` is the CLI. `coordinator.py` owns routing and capability handlers.
`capabilities.py` owns registered tools, permissions, budgets, and receipts.
`spreadsheet_tools.py` supplies bounded read-only XLSX metadata and cell previews;
`file_discovery.py` supplies bounded spreadsheet filename discovery without model
calls or workbook parsing, through the same permission-controlled registry.
`workbook_changes.py` prepares bounded custom XLSX tables, values, formulas and
formatting through the existing host review, byte backup, approval and rollback
lifecycle. `spreadsheet_editing.py` retains the simpler demonstration-table tool
for semantic selection and the explicit CLI workflow.
`scoped_files.py` shares path restrictions with source-file tools.
`file_arguments.py` supplies a common relative-path contract and positive source
line fields for scoped readers/proposals. Model-visible tool copies carry the
trusted registry root, without mutating shared tools or opening source files.
During argument generation, the actual selected JSON schema is included in the
prompt as well as the constrained-output format. This exposes field descriptions,
defaults and types to the model. The exact schema text is budgeted once.
Already-returned successful file locators from the same scope can accompany the
request; missing locators never force a read or block a user-supplied filename.
Selection compacts catalogue descriptions further when necessary to leave room
for the latest returned tool result. This does not require a read: it protects
evidence only when a tool result already exists. New-file argument schemas expose
current-task observation IDs, and place declared provenance before document text.
The host still resolves every declared ID independently. Available IDs do not
prove that the generated text uses them correctly or that its facts are accurate.

UI action selection and argument generation consume local generation streams.
Only fixed host progress messages are exposed; drafts and private reasoning are
never published. Cancellation closes the stream at the next received chunk and
discards the accumulated response. Empty or unterminated streams cannot dispatch
tools. Task-specific callback bindings prevent concurrent tasks sharing gates.
Existing model-call, context and output limits remain in force.
Source-reader errors retain the rejected path, actual scope and correction
contract as structured failure feedback. No prefix is stripped, no alternative
path is guessed and no extra file is searched or opened automatically. Paths
such as `Beta/notes.txt` remain valid when Beta is a real subfolder within the
selected scope. All dispatch still uses the original permission-controlled tool.
`web_tools.py` handles bounded public HTTPS reads with exact per-task URL grants
and public search with exact per-task query grants. Search-result URLs are never
opened automatically.
`sessions.py` owns persistent chat and next-task grants; `project_selection.py`
separates automatic conversational project inference from file authorisation.
`memory.py` stores persistent project resource scopes as distinct files/folders;
each selected scope still receives its own task-bound read decision. Project
attachment metadata is supplied separately from file evidence through
`resource_inventory.py`. Main-folder listings include that inventory without
opening attachments; scope-specific tools inspect the actual resources after
approval. Single-file discovery never scans the file's parent directory. Explicit
file selections remain resources even when an attached folder already
covers the same path, or the file is within the main project folder. Only exact
duplicate file selections are collapsed; contextual visibility is distinct from
folder access coverage. Overlapping file/folder resources retain separate grants.
Adding files or folders updates the displayed project's resources without changing
the chat's selection mode. Inferred chats continue resolving context per message;
registering an attachment neither pins the chat nor grants file access.
Attachment requests carry the chat, mode and displayed project ID. If Infer mode
has resolved to a different project since the page was rendered, the host rejects
the stale request before opening a picker. It rechecks the destination after the
picker too. Files/folders attach to the displayed project while Infer stays on.
Project deletion removes only app registrations and leaves physical files and existing
chats intact. Deleting a chat removes its saved turns and run records; separate
file-review/rollback records remain available.
`editing.py` owns immutable edit proposals, review tokens, backups and replacement;
`edit_tools.py` exposes proposal preparation, while `edit_actions.py` contains
human-only review/approval/rollback operations.
The coordinator prepares one frozen `EditReview` per proposal, containing its
scope, operation, hashes, checks, expiry, complete display text and private token.
The browser consumes this record without regenerating a token or parsing display
text. Tokens are excluded from ordinary task text, receipts and diagnostics;
only explicit CLI rendering prints one for a human approval command. Exact-diff,
expiry, stale-file, chat-scope and byte-verification checks still apply.
New text, Markdown and CSV files reuse the no-overwrite creation lifecycle.
`file_results.py` derives file buttons from successful host write receipts,
binds launch actions to the current conversation and checks approved bytes.
Host progress callbacks report coordinator, tool and approval stages without
exposing private model reasoning or resetting budgets.
`evidence.py` supplies source observations: scope, observation time,
available source hashes, returned line/cell coverage and separate model-context
truncation. These describe snapshots, not factual support or current freshness.
Tool availability follows permissions and scope, not filename mentions or previous
reads. The agent chooses whether to reuse evidence, inspect a section or refresh
a source. Repeated reads remain available within the shared budgets.
New text proposals declare their content basis; source-based/mixed proposals
require observation IDs returned in the current task, including authorised recall results. Missing/unknown references
return recoverable tool feedback; valid references are stored in the immutable
proposal and displayed during approval. Empty declarations are allowed for
supplied or generated content and are explicitly labelled as having no declared
tool-source references. Neither the model's basis declaration nor approval certifies correctness.
`mcp_adapter.py` owns the reviewed local Git MCP profile; `mcp_config.json`
selects its read-only tools and limits without accepting arbitrary commands.
`source_helpers.py` owns reusable source explanation schemas and citation checks,
without constructing model clients. The unsupported graph and `router.py` have
been retired; `source_workflow.py` only re-exports helpers for compatibility.
Shared `Receipt`, `TaskResult`, `EditReview` and `ModelDiagnostic` records live in
`records.py`, independently of coordinator execution. `source_inspection.py` extracts
Python syntax facts without executing the inspected code.

Normal requests start in the bounded general agent, which can select a delegated
task tree without a separate routing call. Only literal arithmetic syntax
has a deterministic shortcut; no intent phrases choose specialist workflows.
Explicit CLI capability/worksheet/URL options can select a fixed specialist. This is an incremental
coordinator. Accepted plans track explicit goal contracts, but are still fallible
interpretations rather than a complete formal specification of arbitrary requests.

## Execution and verification are separate

Autonomously prepared file changes pass through the shared registry's
[pre-approval requirement review](proposal-review.md). A local model extracts
supported predicates from the request without seeing candidate contents; native
code checks the stored bytes and a focused model critic assesses remaining
requirements. Withheld candidates receive no approval token and return correction
feedback through the existing direct/delegated worker paths. Model acceptance
remains fallible; only the human can authorise a write. Reads, answers and explicit
CLI operations with supplied operands retain their existing paths.

| Result | Meaning |
| --- | --- |
| `answered` / `unverified` | A general model answer was produced; no correctness certificate |
| `completed` / `tool_result` | Arithmetic result comes directly from the Python calculator |
| `completed` / `source_evidence` | Requested source files were inspected and citation locations checked; interpretation remains unverified |
| `completed` / `spreadsheet_evidence` | Requested workbook metadata/range was read; formulas were not recalculated and cached values are unverified |
| `completed` / `web_evidence` | Public page text was retrieved with source URLs/time; independent factual verification was not performed |
| `completed` / `web_search_evidence` | Public search results were retrieved for the approved query; result pages were not opened and results are unverified |
| `completed` / `git_evidence` | Local Git status/diffs/history were read through the reviewed MCP profile; code correctness remains unverified |
| `partial` | Some work could not finish; receipts/evidence and gaps are reported |
| `needs_input` | More information or an explicit project is required |
| `needs_permission` | The selected project has no read grant for this task |
| `unsupported` | The explicitly requested capability is not installed |
| `failed` | A handler/model/tool failed; executed tool receipts are retained |
| `needs_approval` / `proposal` | A complete edit diff is ready; the project file remains unchanged |
| `completed` / `file_write_evidence` | An explicitly approved edit was written and byte-verified; functional correctness remains unverified |

A successful tool invocation does not prove its natural-language interpretation.
Valid source lines do not prove that a claim follows from those lines. No model
answer is automatically promoted to verified memory. Old rejected task-history
rows are excluded from recent project memory. Run logs and tool receipts are
stored separately in `task_runs` and `tool_events` under the ignored `data/` folder.
`diagnostics.py` records operational model events in the separate `model_events`
table: stage, outcome, selected tool, duration and available token counters.
Diagnostics exclude prompts, responses, arguments, objectives and private reasoning.
Context selection, action selection, argument generation, source summarisation
and completed final replies are distinguished. A truncated combined action/reply
JSON object cannot reliably reveal its intended action: it remains labelled
`action_selection`, rather than claiming that final-answer generation failed.
Missing transport metadata stays unknown; completion is not a truth certificate.
Retries share the same budget. Chat deletion removes its model events as well as
run/receipt records; existing rows acquire no fabricated diagnostic history.
The general agent receives bounded selected-project metadata and summary as
untrusted reference; past run outputs are not automatically injected as facts.
Chat supplies up to twelve same-chat/project turns as potentially mistaken
reference (bounded storage excerpts: 2,000 request / 4,000 reply characters).
`context_budget.py` packs recent conversation and source evidence alongside the
complete instructions, current request, tool catalogue and selected argument
schema. It reserves generation space and a 1,024-token safety margin. All tool
names/input names remain available; descriptions can shorten to fit. Recent tool
evidence and a compact retained-source index take priority over old dialogue.
Truncated source text carries explicit visible-coverage metadata; full receipts
remain unchanged. Instructions and the current request are never silently cut.
A request/schema that cannot fit is rejected with a context-budget explanation.

Prompt sizing is an offline estimate, not an exact Qwen token count: ASCII is
estimated at two bytes/token and other UTF-8 at one byte/token. No extra tokeniser
or model is downloaded. Diagnostics record the estimate, context shortening and
Ollama's actual token usage so this policy can be evaluated. It cannot guarantee
that an arbitrary model's tokenisation matches the estimate.

`retained_context.py` offers permission-controlled recall tools for original
source receipts from this chat and selected project only. It queries at most
60 recent receipt rows and retains at most 20 distinct original observations;
newer reads supersede older snapshots of the same tool/arguments. Recalled copies,
assistant prose, proposals and failed calls never become new original sources.
No second copy of source payloads or new cache database is created.

Recall is model-selected, not automatically injected as file contents. The host
checks that file/Git scopes still exist in the current registry; removed external
attachment scopes cannot be recalled. Each recall passes the original effect and
scope through current-task policy, including exact URL/query checks for public
web snapshots. Old grants never return. Recall does not open, hash or refresh the
source. Results retain the original observation time, hash where available and
partial line/cell coverage, alongside the new recall event. The model chooses
whether the request needs historical evidence or a fresh read; no message gates
or fixed read-first sequences are added. These snapshots do not certify truth.


## Permissions

Tool registrations carry trusted effect classifications. The model can request
only registered tools; it cannot add registrations, assign effects, or grant
permissions. Both advertised tools and actual dispatch are checked against policy.
Project tools additionally constrain paths, extensions, file sizes, and linked
paths. These are application-level controls, not a hardened OS sandbox.

Project context and permission are distinct. In Infer mode, `project_selection.py`
asks the local model to choose General, a registered project ID or clarification.
It uses bounded project/attachment metadata, a recent-project hint and the current
chat's last two user requests with their context IDs. It does not receive other
projects' source contents or other chats' conversations. IDs are validated by the
host, and inference consumes the same model budget as execution. Invalid or
unfinished decisions ask for clarification; there is no word-matching fallback.
General and a manually selected project remain fixed until the user changes mode
or approves creation of a new project. `test_router.py` is now a compatibility
entry point for the supported metadata-only context evaluation.

`--allow-project-read` grants reads only in the selected project root and its
explicitly attached resource roots for a single task.
In chat, next-task grants expire after the turn and are cleared on switching or
resuming; conversation persistence never restores permission.
General workspace `.txt` and `.xlsx` reads are available without a project and can be disabled
with `--no-workspace-read`. Workspace files are not exposed when a project is
selected. CLI web reads require exact pre-grants; the web host can request approval for
any validated public HTTPS URL or bounded search query proposed by the model. Search results do not grant page access.
Project selection grants no network access. The web app can request creation of a
named project; the user must approve its destination before Jarvis creates a child
folder, defaulting to `Jarvis/projects` when no parent folder is supplied.
New workbooks and edits are proposals under a project-read
grant, then require separate human host review and approval. Generic writes,
shell commands and external submissions remain denied. No model tool can
approve/apply, and no unrestricted file-write grant is introduced.
Local Git MCP reads additionally require `--allow-mcp-git` for the same selected
root. This does not grant general command or network execution. In chat, both
the Git grant and project read grant expire after the next task.

The web app supplies a host-owned permission gate instead of pre-grant flags.
Requestable tools can be advertised without granting access; specialist checks
and actual dispatch pause for an explicit decision. File scope is bound to the resolved project. Public URL/query decisions bind to
the exact validated arguments shown in the popup, not recognised message phrases. Read decisions last only for one task.
File changes require their own host diff review and approval. The same task
continues after approval, preserving budgets and receipts.

On approved project creation the host retires old file-tool registrations before
registering the new root. Old receipts remain evidence but confer no further access.
Cancellation blocks even pre-granted computation before dispatch.

Per task: at most 20 dispatched tool calls and six model-call attempts, sequentially,
including context inference, action selection, argument generation and retries.
An oversized tool batch executes nothing. Rejected calls receive error receipts
without consuming dispatched-call counts. Model failures do not erase receipts.

## Commands

From PowerShell in the project directory:

```powershell
.\.venv\Scripts\python.exe main.py --list-capabilities
.\.venv\Scripts\python.exe main.py --chat
.\.venv\Scripts\python.exe main.py --task "(125 * 48) + 375"
.\.venv\Scripts\python.exe main.py --general --task "Explain Python dictionaries"
.\.venv\Scripts\python.exe main.py --project Jarvis --allow-project-read --capability inspect_source --task "Read main.py, memory.py and project_selection.py and explain routing and memory retrieval"
.\.venv\Scripts\python.exe main.py --general --workbook "expenses.xlsx" --sheet "Expenses" --range A1:F10 --task "Preview the selected cells"
.\.venv\Scripts\python.exe main.py --general --allow-web --url https://www.python.org/ --task "Read this page"
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
```

The source command requires Ollama and the installed local model. Literal
arithmetic and capability listing need no inference. Explicitly scoped specialist
permission checks need no model call; Infer mode can spend a context call first.
The CLI appends local audit logs; regression tests use temporary databases.

## Expansion order

1. Read-only spreadsheet inspection is implemented: scoped `.xlsx` input, sheet
   selection, typed range previews, formula/cache separation, and fixture tests.
   See [spreadsheet usage and limits](spreadsheets.md). Reviewed writes now cover
   [custom tables, cell updates, formulas and formatting](spreadsheet-editing.md).
   A calculation engine and broader Excel feature coverage remain future work.
2. Public HTTPS retrieval, URL-based summaries and query-scoped public search are
   implemented. See [web usage and limits](web.md). JavaScript and authenticated
   browsing remain future integrations; public reads are separate from external writes.
3. A local Git MCP adapter is implemented behind the same registry, with a pinned
   server profile, a four-tool read-only allowlist, separate one-task grants,
   schema checks, exchange deadlines and receipts. See [MCP usage and limits](mcp.md).
   MCP is an interoperability protocol, not a replacement for host permissions.
   Additional servers require their own reviewed profiles and effect decisions.
4. Task-bound text-edit approvals, complete diffs, original-byte backups, stale
   checks and separately approved rollback are implemented; see [editing usage](editing.md).
   Reviewed TXT/Markdown/CSV creation and visible file results are implemented;
   see [file creation](file-creation.md). Other new file formats, workbook features beyond the bounded editing profile,
   test/command execution and other side effects
   require their own reviewed capabilities and verification.
5. Session IDs, resumable terminal chat, scoped turn history and project-management
   commands are implemented; see [chat usage](chat.md). A temporary local browser
   UI with permission pop-ups is implemented; see [web app usage](web-app.md).
   Durable mid-tool checkpoints remain future work. Execution state, conversation history,
   audit records and curated knowledge stay separate.
6. Expand planning/delegation only when representative end-to-end evaluations
   justify it. Benchmark model/tool choices against arithmetic, source inspection,
   spreadsheet, research, ambiguity, permissions, and failure-recovery tasks.

Specialist agents are optional workflows over a shared model and tool registry;
they do not require independent model copies. Qwen's interpretation quality remains
a known limit, independent of routing, permission checks, and tool execution.

Design references: [LangGraph workflows and agents](https://langchain-ai.github.io/langgraph/tutorials/workflows/)
and [MCP architecture](https://modelcontextprotocol.io/specification/2025-11-25/architecture).
Qwen-specific thinking controls follow the [Qwen3 model documentation](https://qwenlm.github.io/blog/qwen3/);
unfinished model drafts are reported as partial responses rather than final answers.

## Server lifecycle

The launcher verifies the running installation through an authenticated local
instance endpoint, then requests shutdown using its session cookie and Origin.
Shutdown rejects new tasks, cancels pending approvals and waits for dispatched
operations/model calls to settle before closing the server. It does not forcibly
terminate a process. If this exceeds the launcher's twenty-second wait, the user
is told to wait and reopen Jarvis rather than starting a competing server.
Browser tabs still share the selected chat; stale-scope rejection prevents silent
attachment redirection, rather than introducing per-tab sessions.

## Evaluating model behaviour

The [local evaluation suite](evaluations.md) compares actual outcomes in temporary
projects using the production coordinator, registry and permission waiters.
Recorded checks distinguish completed answers, tool/argument protocol validity,
source evidence, approved file bytes and deadline overruns. Seeded fixtures,
repetitions, model digest and runtime hashes make results inspectable. Reports
exclude private reasoning and remain separate from personal task history.

The first 48-run comparison selected non-reasoning action selection as the
production default for latency: 18/24 checked runs versus 17/24 for automatic
reasoning, with medians of 9.6 and 58.0 seconds respectively. Context inference
and registered composition reasoning are unchanged; automatic action reasoning
remains explicitly selectable in the adapter and evaluation suite. The small
corpus does not establish broad model competence. Known file-target/context
errors and report deadline overruns remain unresolved, rather than hidden by
fixed request-wording rules. See [the results](evaluation-results.md).

The argument-schema prompt grounding follows the [Ollama structured-output
guidance](https://docs.ollama.com/capabilities/structured-outputs), which recommends
supplying the schema in the prompt alongside the format constraint. This is a
general tool-argument change, not a rule selecting workflows from user phrases.

See the [file-argument evaluation](file-argument-results.md) for the reproduced
failure, intermediate attempt and final repeated checks.

The [orchestration investigation](reliability-investigation.md) compares reduced
catalogues, shortened ledgers and native tool calls without changing production
defaults. Those experiments did not establish a reliable replacement for the
current adapter or justify a new routing architecture.

The subsequent [adaptive delegation implementation](delegation.md) tests a
different hypothesis: explicit deliverable contracts, dependency-scoped evidence
and narrow specialist calls can help the same local model complete complex
work. It retains the existing adapter and permission registry. See the
[delegation results](delegation-results.md) for measured outcomes and limits.

Delegated workers receive the bound project identity and their scoped tool
registrations as host metadata, separate from observed file evidence. Goals keep
filesystem paths separate from worksheet/cell selectors. A selected native tool
whose schema and callable both take no arguments can execute without a separate
argument-generation call, through the same permission and budget checks.
The [workbook diagnosis](workbook-diagnosis.md) documents these corrections and
shows why schema-valid proposals still require review for semantic correctness.
