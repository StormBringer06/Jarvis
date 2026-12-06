# Semantic tool selection in web chat

Normal web chat now asks the local model to understand the request and choose
tools from the registered catalogue. It does not route example-table requests
through wording-specific patterns. Proposal tools are exposed according to
project scope and policy, rather than the words used in a message.

Literal arithmetic retains a deterministic shortcut. CLI specialist options
remain deterministic workflows for direct use and testing. Natural web chat infers workbook and Git actions from the user's
request, without a tool-specific task-details form. New-project requests use a
separate host permission and native parent-folder picker before project tools
become available. CLI `auto` uses the agent for natural language; only literal
arithmetic and explicit specialist options bypass it.

`local_model.py` uses the installed Qwen3 4B through Ollama. Each turn proceeds
through bounded semantic decisions:

1. In inferred scope, choose General, a registered project ID or clarification
   through a bounded local-model call. Explicit General/project modes bypass this
   inference. Then infer the user's objective and select a tool, answer, clarification or
   unsupported-capability response, or delegation in one schema-constrained model decision.
   One action enum contains those response choices and the available tool names;
   there is no separate tool field that could contradict the action.
   Tool names and descriptions come from host registrations. When a selected
   tool needs inputs, a second schema-constrained call constructs its arguments
   using only that tool's full schema. No action is inferred by scraping prose.
2. Dispatch tool calls through the existing registry and permission gate. Return
   actual tool evidence to the model, then let it decide whether to continue or
   answer. Conversation references help resolve intent but grant no access.
3. Stop immediately when a write proposal is ready. The host presents its full
   review and waits for human approval; the model cannot approve or apply it.

The direct loop retains that stopping rule. The delegated path instead maintains
an explicit task tree and may prepare independent proposals before returning
them for host review. It does not assume that proposed files already exist.
See [adaptive delegation](delegation.md) for worker scopes, quoted-fact contracts,
recovery, shared budgets, plan views and current limitations.

Context inference, each action selection and each argument-generation call consume a model-call
allowance. No-input tools need no argument call. Tool dispatch consumes the
existing tool-call allowance.
Budgets are never reset between phases. Tools remain available after successful
use, including repeated reads and discovery when refreshing information is useful.
The agent decides when evidence is sufficient. Shared model/tool budgets bound
loops; successful prior use is not a reason to deny an otherwise authorised call.

The general loop does not force reads based on filenames, URL mentions or words
such as `review`. Explicit CLI specialists remain deliberately fixed workflows.
Permissions, supported formats, path restrictions, schema checks and human write
approval remain deterministic host boundaries.

Every certified read result receives a task-local observation ID, scope and time.
Available source hashes and returned line/cell coverage accompany the result.
The model also receives separate visibility metadata when a result is shortened
to fit its context. A complete source read can therefore still be only partially
visible to the model. Listings/search results retain their distinct evidence kinds;
they are not promoted to full file/page reads. Snapshots do not certify current
freshness, interpretation or factual accuracy.

New-file proposals declare `content_basis` as supplied, generated, source-based or
mixed. Source-based/mixed proposals require `source_observations`, using IDs from
successful current-task tool results. Missing/invalid IDs produce feedback so the
agent can correct the reference or gather information; they never silently become
source evidence.
Source references are optional for supplied/generated content. The content basis
is a model declaration, not an independently checked judgement of user intent.
The approval review displays declared snapshots or states that no tool-source
references were declared.
These records are fingerprinted with the proposed bytes. They establish provenance,
not that every claim follows from its source. Earlier chat prose is not restored
as a certified observation and never restores a permission grant.

The adapter uses schema-constrained output and a 12,288-token context. Selection
uses Qwen's private reasoning with a 2,048-token allowance. An unfinished
selection can retry once without thinking, using 4,096 tokens; that retry costs
another model call within the same budget. Typed argument extraction disables
thinking and allows 4,096 tokens. Tools marked by trusted host metadata as
requiring composition, such as report creation, use private reasoning during
argument generation to draft complete content from read evidence. This remains
one counted argument-generation call. The decision schema also asks for a bounded
account of the objective, actual evidence and next step before the action.
This field and private reasoning are discarded, never shown as chat replies.
This changes no base-model installation and adds no paid API.
Context selection uses a separate single-choice schema, 512 generated tokens and
no private thinking; its call is still charged to the same six-call allowance.
The model receives each project's exact choice label, and the host validates the
returned ID. This prevents contradictory action/ID fields but does not prove the
context choice correct. See the [architecture review](architecture-review.md)
for the recorded live successes and remaining misclassification.

Model decisions do not grant permission or register tools. A requested project
creation, search query or public page must reach its own host approval before
any side effect. No task-wording rule suppresses these requestable tools. The registry still checks effects and scope at dispatch. Schemas
reject unknown tools; file/path constraints and the separate exact-byte write
approval remain in force. Conversation, project metadata and tool contents are
untrusted reference. The same local model can make mistakes; structured output
does not certify correctness.

The agent can propose a bounded public search query from the task's meaning.
The host requests approval for that exact query before searching. Returned titles and
URLs are appended to the answer for attribution. Search results do not grant
permission to open those pages; each page still needs its own exact-URL approval.

If the model selects an unavailable tool, the host dispatches nothing and asks
for clarification. This is a safe failure, not evidence that the model understood
the request. A correct proposal still needs the user's review of every change.

The workbook writer now accepts typed plans for custom tables, values, formulas
and basic formatting. Its [bounded editing profile](spreadsheet-editing.md)
still refuses unsupported workbook features. Semantic interpretation does not
expand those limits or grant access.

Run `python -m evaluations.semantic_agent` with the project environment and
Ollama for live semantic checks, separate from the offline regression suite.
It uses temporary workbooks/databases, checks discovery, sample proposals,
unsupported requests and ordinary chat, and never approves any write. The
separate `evaluations.workbook_conversation` checks temporary workbook writes
and rollback using simulated human approval.

`python -m evaluations.flexible_agent` evaluates blank templates, supplied text,
attached-source reports, missing data and ordinary chat in temporary projects,
without approving writes. Repeat `--model <installed Ollama model>` to compare local
models and `--case template`, `supplied`, `sourced`, `missing` or `chat` to select
cases. It reports outcomes, calls and elapsed time. Its bounded checks are not a
general factual-correctness benchmark; inspect failures before adding procedural
rules. No model is downloaded and no paid API is used by this evaluation.

Initial live checks on 2 December 2026 with Qwen3 4B passed supplied-text creation
without unnecessary reads. A sourced-report case instead proposed a document
stating that facts were unavailable without using the available reader; a template
case exhausted its generation allowance. These are model failures, despite passing
host regression tests. Source declarations can themselves be mistaken. The proposal
tool description now explicitly states that it stores supplied content and cannot
retrieve sources. A repeat sourced-report check still failed: the model declared
the report as generated content and proposed placeholders without reading the
notes. The declaration contract cannot independently detect that semantic error.
Evaluate model/tool-description changes against these cases;
do not restore a filename gate to turn a failing evaluation green. Local inference
on this machine took several minutes per case. No alternative model was installed
or downloaded for comparison.

The coordinator's system instructions reach both selection and argument generation
as trusted host instructions. Retrieved content remains untrusted reference. The
Ollama reasoning option is authoritative; a contradictory `/no_think` message hint
is no longer appended when private reasoning is enabled.
