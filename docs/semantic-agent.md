# Semantic tool selection in web chat

Normal web chat now asks the local model to understand the request and choose
tools from the registered catalogue. It does not route example-table requests
through wording-specific patterns. Proposal tools are exposed according to
project scope and policy, rather than the words used in a message.

Literal arithmetic retains a deterministic shortcut. CLI specialist options
remain deterministic workflows for direct use and testing. Natural web chat infers workbook and Git actions from the user's
request, without a tool-specific task-details form. New-project requests use a
separate host permission and native parent-folder picker before project tools
become available. Legacy CLI `auto` read shortcuts remain for compatibility;
`--capability general` exercises the agent loop.

`local_model.py` uses the installed Qwen3 4B through Ollama. Each turn proceeds
through bounded semantic decisions:

1. Infer the user's objective, then select a tool, answer, clarification or
   unsupported-capability response in one schema-constrained model decision.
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

Each selection and each argument-generation call consumes one model-call
allowance. No-input tools need no argument call. Tool dispatch consumes the
existing tool-call allowance.
Budgets are never reset between phases. Successful no-input discovery/status
tools are not advertised again within the same task; repeated successful reads
with identical arguments are stopped with the evidence already collected.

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

Model decisions do not grant permission, expand roots, enable arbitrary URLs or
register tools. The registry still checks effects and scope at dispatch. Schemas
reject unknown tools; file/path constraints and the separate exact-byte write
approval remain in force. Conversation, project metadata and tool contents are
untrusted reference. The same local model can make mistakes; structured output
does not certify correctness.

When the task contains an explicit search request and its exact query is
authorised, the agent can use the public web-search tool. Returned titles and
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
