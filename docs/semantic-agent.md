# Semantic tool selection in web chat

Normal web chat now asks the local model to understand the request and choose
tools from the registered catalogue. It does not route example-table requests
through wording-specific patterns. Proposal tools are exposed according to
project scope and policy, rather than the words used in a message.

Literal arithmetic retains a deterministic shortcut. Explicit Task details Git
views and CLI specialist capabilities remain deterministic workflows for direct
use and testing. Legacy CLI `auto` read shortcuts remain for compatibility;
`--capability general` exercises the agent loop. Natural web chat uses that loop.

`local_model.py` uses the installed Qwen3 4B through Ollama. Each turn proceeds
through bounded semantic decisions:

1. Infer the user's objective, then select a tool, answer, clarification or
   unsupported-capability response in one schema-constrained model decision.
   Tool descriptions and input schemas come from host registrations, not the
   user's wording. No action is inferred by scraping free-form prose.
2. Dispatch tool calls through the existing registry and permission gate. Return
   actual tool evidence to the model, then let it decide whether to continue or
   answer. Conversation references help resolve intent but grant no access.
3. Stop immediately when a write proposal is ready. The host presents its full
   review and waits for human approval; the model cannot approve or apply it.

Each decision consumes one model-call allowance. Tool dispatch consumes the existing tool-call allowance.
Budgets are never reset between phases. Successful no-input discovery/status
tools are not advertised again within the same task; repeated successful reads
with identical arguments are stopped with the evidence already collected.

The installed model template did not reliably honour the earlier non-thinking
setup. The new adapter uses Ollama's private reasoning channel and a JSON schema
for the final response, with an 8,192-token context and 2,048-token generation
allowance. Private reasoning is not forwarded into chat replies or tool calls.
This changes no base-model installation and adds no paid API.

Model decisions do not grant permission, expand roots, enable arbitrary URLs or
register tools. The registry still checks effects and scope at dispatch. Schemas
reject unknown tools; file/path constraints and the separate exact-byte write
approval remain in force. Conversation, project metadata and tool contents are
untrusted reference. The same local model can make mistakes; structured output
does not certify correctness.

Tool capability limits remain real: the current workbook writer only adds a
fixed sample on a new worksheet. A general-purpose agent needs additional safe
tools to support arbitrary workbook editing; it cannot gain that capability
merely by interpreting a request differently.

Run `python -m evaluations.semantic_agent` with the project environment and
Ollama for live semantic checks, separate from the offline regression suite.
It uses temporary workbooks/databases, checks discovery, sample proposals,
unsupported custom data and ordinary chat, and never approves any write.
