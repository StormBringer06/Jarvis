# Adaptive planning and specialist delegation

Jarvis can choose between its direct agent loop and an adaptive task tree. The
choice is part of the existing first semantic action decision: simple requests
do not incur a separate planning/classification call. No request phrases,
filenames or message-length thresholds select the planning path.

All roles use the installed local Ollama model. A worker is a specialised
invocation with a bounded objective, relevant inputs, a permitted tool subset and
a typed output contract; it is not another trained model or an unrestricted
process. Adding workers does not multiply permissions or create model weights.

```mermaid
flowchart TD
    Request[Request and selected scope] --> Decision[Existing semantic action decision]
    Decision -->|Simple| Direct[Direct answer or existing tool loop]
    Decision -->|Delegate| GoalCheck[Interpret requested outcomes: unverified model judgement]
    GoalCheck -->|Valid contracts| Planner[Plan tasks and tentative assumptions]
    Planner --> State[Host-owned task tree and goal state]
    GoalCheck -->|Genuine ambiguity| Question[Ask the user before execution]
    State --> Scheduler[Dependency scheduler]
    Scheduler --> Worker[Scoped specialist worker]
    Worker -->|Further decomposition| Child[Child planner within parent scope]
    Child --> Scheduler
    Worker --> Checks[Schema, source and fact checks]
    Checks -->|Tool request| Registry[Existing permission-controlled registry]
    Registry <-->|Approval requests| Human[Human permission pop-ups]
    Registry --> Receipts[Actual operation receipts]
    Receipts -->|Continue scoped work until actual completion| Worker
    Receipts --> State
    Checks -->|Quoted facts or unverified answer| State
    State -->|Unfinished goals| Recovery[Root recovery with fixed goals]
    Recovery --> Planner
    State -->|Prepared proposals| Review[Immutable full review]
    Review -->|Separate human approval| Write[Host byte-checked write]
    Write --> Audit[Saved plan and write evidence]
```

## Plans and completion

[Requested outcomes and assumptions](intent-and-assumptions.md) now have separate
roles. Interpretation precedes planning; advisory prerequisites cannot become
new source/quotation requirements. The root can supersede assumptions concerning
pending work while retaining completed results. Source-derived content keeps its
source/fact checks, while fully supplied changes are checked against actual
candidate bytes. Argument-generation calls do not speculate about future results.

`delegation.py` owns the dynamic task tree inside the coordinator's delegated
capability. The outer LangGraph still routes capabilities; the task tree is a
host scheduler rather than a fixed LangGraph pipeline for each business task.

The existing local goal-check call first interprets deliverables, optional scoped
relative paths, source requirements, source freshness and requested literal facts
from the original request and relevant scoped conversation. It receives no planner
draft. It distinguishes answering, gathering evidence and preparing changes, or
requests clarification for genuine ambiguity. Valid outcomes freeze before task
planning; a child or repair cannot drop or weaken them. Interpretation has no
execution or approval authority.

This check judges outcomes rather than prescribing a sequence of tools. It uses
LLM interpretation, not request phrases. Interpretation can still misunderstand
intent; a valid contract is not independent verification of correctness.
The saved plan records the check's decision, brief note, interpreted goals and an
explicit unverified marker. It contains no private reasoning. Relative paths,
distinct goal IDs and every normal execution/permission contract still apply.

Normal interpretation and planning use two initial model calls, as did the
previous accepted-plan path. An invalid contract permits one bounded correction
attempt. All calls consume the same shared budget, including when a caller sets
a smaller limit. Interpretation runs only on entry to delegated planning,
not for Instant/direct requests or every child/recovery plan. Later repairs
retain the accepted root goals.

Tasks declare sibling dependencies, a specialist role and either a registered
tool, a reasoning job or further delegation. `goal_ids` refers only to root goal
IDs. Intermediate outputs flow through dependencies without inventing new root
goals. Duplicate IDs, cycles, unknown dependencies, unknown tools and child scope
expansion are rejected before execution.

There is no fixed number of delegation layers or a separate budget per worker.
A child plan can contain further child plans. Total work remains bounded by the
root budget and node limit. Inference runs serially on the shared local model;
independent graph branches do not imply parallel GPU inference.

Host code owns statuses. An answer is an unverified response; evidence requires
an actual successful operation; a proposal requires a real prepared artefact.
Model prose cannot substitute for a source receipt or a file proposal. Reads
alone cannot fulfil a proposal goal. Literal fact values required by a rendered
answer/artefact must be covered by its validated fact records and output.

Task completion means the interpreted goal contracts were satisfied, not that
every natural-language requirement was captured or every claim is true.

## Specialist workers

The initial role templates are research, extraction, composition, analysis,
operation, coordination and review. Each invocation has a more specific task and
tool scope. Any number of instances can serve different subjects within the
shared limits; host developers can extend `PROFILES` without rewriting routing.
Models cannot register new tools, change profiles or grant permissions.

Root requirements, including exact fact labels, reach intermediate workers as
read-only context. Workers receive actual dependency receipts, quoted fact
records and clearly labelled prior worker outputs. Original source observations
remain separate from model interpretations and earlier conversational prose.

A separate extractor is useful for complicated inputs, but is not mandatory.
A simple composer can return quoted fact records alongside its arguments when
the required values are already supplied or observed. Supplied text and creative
content do not require an arbitrary source read.

Workers identify a literal value and select a host-provided evidence ID. The host
locates its supporting quote in the actual successful receipt, or in the current
request for supplied facts. Workers need not transcribe long quotes or invent
source IDs. The host checks literal coverage and records source-span links without duplicating
source bodies into a new cache. Required observed facts must declare their real
sources. Current-task source IDs constrain generation, and source-based text
cannot be relabelled as supplied/generated to bypass an accepted goal contract.

These checks do not establish logical entailment: a model can still mislabel a
quoted value, omit an unstated requirement, or produce an unsupported broader
interpretation. A reviewer role is fallible criticism, not an independent truth
certificate. Computation and actual tool execution remain distinct from prose.

## Recovery, scope and permissions

Workers can request further decomposition. Failed work can be retried or replaced
with smaller dependent tasks. A child cannot widen its parent's tool scope during
repair. If necessary, the root coordinator can allocate a different worker from
the root's existing authority while retaining the goals and successful evidence.
Neither path restores a denied grant or resets usage.

Recovery distinguishes structural allocation errors from correctable worker
arguments. A read alone cannot fulfil a proposal goal, and prose cannot stand
in for execution evidence or an actual proposal. A tool-backed answer worker may execute its selected
registered tool and then generate an answer from the actual result, without
requiring the planner to create separate reading and answering nodes. These
checks use registered tool metadata and typed goal contracts before generation
or dispatch; they do not match user wording. Structural errors require
replacement, clarification or stopping, rather than another argument retry.

For an answer goal, input gathering is not blocked by requirements that can only
be checked after the tool returns. A successful call alone does not fulfil the
goal: the continuation must return a non-empty answer, declare the observation
from its own read when one exists, and satisfy the required literal-fact and
freshness checks. Non-observational tools such as computation retain their actual
execution receipts without inventing a file observation. Literal checks and
source declarations do not prove that every sentence follows from the evidence.

The returned result is retained inside the worker while its answer is pending.
Retrying answer generation reuses that snapshot rather than repeating the
successful operation. Recovery receives the same actual result and can still
replace or decompose work within the permitted tool scope. Further calls and
generation share the existing budgets; denied/failed operations and cancellation
cannot become completed answers. This task-local cache is not crash recovery or
a permission grant. Proposals still require their own proposal goal and separate
host review/approval; a pending proposal cannot stand in for an applied write.

Proposal-producing workers have a scoped internal tool loop as well. Their
assigned tools bound the whole loop, including any further delegation. They can
choose several information-gathering or computation steps, then prepare a
proposal without asking the planner to create separate nodes. A producing tool
can still run immediately when its inputs are already supplied. There is no
mandatory read, read count, extraction stage or request-phrase gate.

Each internal choice selects a registered tool; a separate typed call constructs
its arguments. Input-gathering calls return arguments and no invented fact
records before execution. Tool metadata supplies bound scope; a reader's own
output is not a prerequisite for calling it. Actual returned data is retained
across preparation retries. Repeating an unchanged operation triggers a
no-progress failure, and every step consumes the original shared budgets.

For each change goal, the host requires an actual proposal for its scoped target
and validates the existing source, freshness, literal-value and path contracts
before preparation. The plan records which receipt fulfils each goal, so approving
one output cannot mark another output as written. A worker may retain a prepared
goal while another remains blocked. Human approval and byte-checked application
stay outside the model's tool loop. Project creation inside a worker returns to
the trusted root scope transition; it does not grant the child new tools.

If a worker can read but has no permitted producing tool, it can return its
actual gathered evidence to root recovery. The root may allocate another worker
from its existing authority; the child cannot widen its own scope. Blocked
workers and failed validation remain possible with the same weak model.

Workers receive only their branch's root requirements, including the requirements
of downstream consumers and the containing delegated task. Fact labels from
unrelated branches are omitted. A tool result has empty narrative text: its
actual receipt supplies the result. Existing dependency-scoped evidence and
permission-controlled tool subsets remain in force.
Containing tasks are linked explicitly by the host. Requirements are not
inferred from key prefixes or model-chosen task names; nested intermediate work
can inherit the requirements of its containing task's downstream consumers.

Recovery counts repeated failure signatures against actual progress. A second
identical failure removes the retry option; a third blocks that worker and leaves
root reallocation available. Repeating the same root allocation for a third time
without progress stops the plan. Repeating a root validation error after its
correction attempt stops planning. Root allocation checks ignore task names;
new call IDs and repeated unchanged reads do not count as progress. New successful data,
validated facts, fulfilled goals or a host scope transition can constitute
progress. Global model/tool/node budgets remain the final bounds.

These checks do not decide which interpretation is correct, and novel mistakes
can still consume the shared budget. When work stops, the host preserves
completed goal answers, identifies unfinished deliverables and reports bounded
failure feedback. It does not spend another model call inventing a completion
summary. Prepared changes still require their full separate approval.

[Recovery context](recovery.md) now includes the attempted arguments, observed
tool result, proposal-review feedback and unmet branch requirements. Replacement
schemas and host validation restrict work to pending goals; successful inputs
and prepared artefacts survive. Raw packets remain task-local while plans store
compact category/code/receipt links. Native categories distinguish missing input
claims from invalid arguments, access denial and exhausted budgets without
matching request phrases.

Denied access stops the task tree. Cancellation closes streamed generation at
the next received chunk and prevents further dispatch. An already dispatched
operation may finish; its actual receipts remain in the audit log.

Approved project creation is a host-controlled scope transition. Old pending
workers are closed, the existing coordinator refreshes registered project tools,
and the root replans unfinished goals in the new scope. This is not a child
granting itself tools. Access to the new project and writes still require the
normal separate permission decisions. Infer mode and attachment destination
behaviour are unchanged.

Proposals remain preparation, not applied files. Independent proposals may be
prepared during a plan; the host presents complete frozen reviews afterwards.
Applying a change remains outside the model registry. Work that requires an
already-applied change cannot assume that a pending proposal has been written;
the plan may remain partial and require a follow-up turn after approval. This
release does not add automatic post-write task resumption or crash recovery.

Autonomous proposals also pass the shared [requirement review](proposal-review.md)
before becoming successful proposal receipts. Native predicates inspect actual
stored candidate bytes; a focused model critic assesses remaining requirements.
Withheld candidates cannot satisfy a goal or obtain an approval token. Their
specific feedback enters normal worker recovery, with fixed extracted checks,
three review attempts per target and the unchanged shared task budgets. A model
critic can still make mistakes; passing this step does not certify correctness.

## Budgets, persistence and UI

Direct work retains the six-model-call default. Interactive chat/CLI permits a
complex-task ceiling of 32 calls, configured by `DEFAULT_COMPLEX_MODEL_CALLS` in
`capabilities.py`. Entering delegation allocates that ceiling once, including
calls already spent on context and action selection. It never resets counters.
The existing twenty-tool-call limit remains, with a default limit of 128 planned
nodes. Explicit `Budget(max_models=N)` keeps its chosen ceiling unless a caller
also supplies `max_delegated_models`.

The plan persists across model calls, appears live in the activity area and is
stored with the final run in the ignored SQLite database. Saved plans belong to
the chat and project context; deleting a chat removes its plan records. Plans
record objectives, dependencies, statuses, evidence links and bounded issues,
not private reasoning or approval tokens. No write permission survives a restart.
In-flight plans are held in memory and are not automatically resumed after a
process failure.

The composer offers **Auto**, **Instant** and **Delegate** response modes. Auto
uses the model's semantic decision, with instructions to prefer delegation for
coordinated work. Instant excludes delegation from local action choices and the
host refuses a delegation request from any adapter. It still allows direct tools
and permission requests; it does not guarantee immediate completion. Delegate
bypasses action selection and starts planning after the usual context selection.
All modes preserve project selection, attachment scopes and approvals. The choice
applies to subsequent messages while the page is open; reloading defaults to Auto.
The host accepts only this mode option, not arbitrary capabilities or budgets
from the browser. An explicit caller-supplied budget remains authoritative.

Plan views reconcile prepared changes with actual host edit states: a proposal
can become `written_unverified` only after an applied host edit, or `declined`
after rejection. A successful write does not conceal unfinished goals or certify
the factual correctness of the document.

## Testing and comparison

Offline tests use temporary registries/databases and scripted model decisions to
check nested delegation, immutable goals, scope isolation, recovery, shared
budgets, real proposals, actual permission pop-ups, cancellation, project-scope
transitions and plan persistence. They do not measure model intelligence.

The local comparison harness disables delegation for the baseline, and compares
explicit plans and adaptive routing with the same per-profile call ceilings,
fixture facts and deadlines. Supplied-text controls ensure no forced read path;
two-source controls check both actual facts and separate source observations.

```powershell
.\.venv\Scripts\python.exe -m evaluations.delegated --profiles baseline_12 planned_12 --cases report_creation report_supplied report_multiple_sources --repetitions 2 --output data/evaluations/delegated-final.json
.\.venv\Scripts\python.exe -m evaluations.delegated --profiles adaptive_12 --cases knowledge writing file_read historical_recall --repetitions 2 --output data/evaluations/delegated-routing.json
```

Use `LocalAgentModel(delegation_enabled=False)` to compare the existing direct
agent, or explicit capability `delegated` for planner tests without routing as a
confound. Normal web use requires no terminal commands or task-specific forms.

Measured outcomes and development failures are recorded in the
[delegation results](delegation-results.md). A valid plan or passing host test
does not establish general model competence.
