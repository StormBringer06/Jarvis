# Jarvis

A local general-purpose assistant built with Python, LangGraph, Ollama and
SQLite. Jarvis combines conversational answers with permission-controlled tools
for project files, spreadsheets, public web pages and local Git repositories.
Model inference runs locally; no paid model API is required.

The main interface is a temporary browser chat app with inferred project
context, native Windows file/folder pickers, saved conversations and permission
pop-ups. Terminal commands remain available for development and testing.

## Current capabilities

| Capability | What Jarvis can do |
| --- | --- |
| Conversation | Answer general questions, explain concepts and draft text using the local model. |
| Calculations | Evaluate supported arithmetic through a deterministic calculator. |
| Project files | Discover supported files, read bounded excerpts and inspect Python syntax without executing it. |
| Spreadsheets | Discover spreadsheet filenames and inspect XLSX worksheets, dimensions, cells, formulas and cached values. |
| Reviewed workbook edits | Propose custom XLSX tables, cell updates, formulas, basic formatting and column widths. A simpler demonstration-table tool is also available. |
| Reviewed text edits | Propose an exact replacement in an existing supported UTF-8 text/source file. |
| Reviewed new text files | Create text notes, Markdown reports and CSV exports after a complete review, without overwriting existing files. |
| Public web | Search the public web and read public HTTPS pages after approval of each exact query or URL. |
| Local Git | Read status, staged/unstaged diffs and recent commits through a restricted local MCP server. |
| Follow-up evidence | Recall dated source snapshots from the same chat/project after current permission, or choose a fresh read. |
| Projects and conversations | Infer project context, attach files/folders, create or delete projects, switch context, resume or delete saved chats. |

Normal chat uses semantic tool selection: the model chooses from the available
tools rather than requiring particular spreadsheet request wording. The host
controls access, budgets and writes. A successful tool call is evidence of what
ran, not a guarantee that the model's interpretation is correct.
Source observations record snapshots and coverage so the model can choose what
information it needs. Filename mentions do not impose a read sequence. New-file
reviews show declared source observations without certifying factual accuracy.

## Architecture

```mermaid
flowchart TB
    User[User] --> UI[Browser chat]
    User --> CLI[Development CLI]
    UI <--> Host[Local web host and permission pop-ups]
    Host --> Context[Explicit scope or semantic context selection]
    CLI --> Context
    Context --> Coordinator[LangGraph coordinator]
    Context <--> Adapter

    Coordinator <--> Adapter[Semantic action selection and typed arguments]
    Adapter -->|Complex task| Delegation[Interpret requested outcomes, plan and run scoped workers]
    Delegation <--> TaskState[Persistent goals, dependencies and evidence links]
    Delegation --> Registry
    Adapter <--> Ollama[Ollama: local Qwen3 4B]

    Coordinator --> Registry[Tool registry]
    Registry --> Policy[Scope, effect and budget checks]
    Policy <-->|Request and decision| Host
    Policy -->|Authorised calls| Readers[Calculator and scoped read tools]
    Policy -->|Authorised preparation| Proposals[Text and workbook proposal tools]

    Readers <--> Files[Selected project files]
    Readers --> External[Approved public HTTPS pages and local Git MCP]
    Readers --> Evidence[Source observations and visible coverage]
    Evidence --> Adapter
    Proposals -->|Store proposed bytes; no file write| Database[(Private SQLite store)]
    Proposals --> Requirements[Autonomous candidates: requirement predicates and local model criticism]
    Requirements -->|Suitable candidate| Review[Host-generated complete change review]
    Requirements -->|Withheld: bounded correction| Adapter
    Requirements -->|Withheld: worker recovery| Delegation
    Proposals -->|Explicit CLI operands| Review
    Review <-->|Separate write approval| Host
    Review -->|Explicit approval only| Apply[Freshness checks, replacement and byte verification]
    Apply --> Files
    Apply -->|Original-byte backups and edit events| Database
    Coordinator -->|Runs and tool receipts| Database
    Host <-->|Projects and conversations| Database
    Host -->|User clicks a saved result| Results[Verified file results and Windows opener]
    Results -->|Recheck approved bytes| Files
```

The model can request registered tools and prepare proposals. It cannot approve
its own changes, grant permissions or run arbitrary commands. Read access and
write approval are separate decisions. The CLI exposes explicit human review,
approval and rollback operations over the same edit lifecycle.

| Component | Responsibility |
| --- | --- |
| `web_app.py`, `ui/` | Local HTTP server, chat interface and host-owned permission prompts. |
| `main.py`, `sessions.py` | Development CLI and persistent conversation handling. |
| `coordinator.py` | LangGraph execution, specialist workflows and the general agent loop. |
| `local_model.py`, `project_selection.py` | Budgeted semantic context selection, action selection, typed arguments and validation of registered project IDs. |
| `capabilities.py` | Tool registration, trusted effects, permission policy, task budgets and receipts. |
| `evidence.py` | Task-local source provenance, returned coverage and model-visible truncation. |
| `file_discovery.py`, `spreadsheet_tools.py` | Scoped filename discovery and read-only workbook inspection. |
| `workbook_changes.py` | Bounded custom workbook plans and OOXML changes. |
| `context_budget.py`, `retained_context.py` | Whole-prompt budgeting and scoped historical-source recall. |
| `records.py`, `diagnostics.py` | Shared host records and model-stage diagnostics, without private reasoning. |
| `source_helpers.py`, `source_inspection.py` | Source schemas, citation coverage and bounded static Python facts. |
| `editing.py`, `edit_actions.py` | Stored proposals, complete reviews, approval tokens, backups, verified writes and rollback. |
| `proposal_review.py` | Pre-approval requirements, checks against stored candidate bytes and fallible local model criticism for autonomous proposals. |
| `recovery.py` | Host failure categories and bounded recovery context for repairing unfinished branches. |
| `file_results.py` | Saved-result buttons and scoped, byte-checked Windows file/folder opening. |
| `web_tools.py`, `mcp_adapter.py` | Restricted public-page retrieval and the reviewed local Git MCP profile. |
| `memory.py` | SQLite projects, sessions, run records and tool events. |
| `delegation.py` | Adaptive plans, nested scoped specialist workers, task contracts and shared recovery. |

See [the architecture audit](docs/architecture-review.md),
[the architecture guide](docs/architecture.md) and
[semantic tool selection](docs/semantic-agent.md) for execution details.
Complex tasks can use [adaptive specialist delegation](docs/delegation.md), with
live plans and the same permission pop-ups and separate write approval.
The chat composer offers **Auto**, **Instant** and **Delegate** response modes:
let Jarvis choose, keep the direct path, or start a specialist plan explicitly.

## Installation

The launcher targets Windows. The current development environment uses Python
3.12. Install Python, Git and Ollama, then run these one-time setup commands in
PowerShell:

```powershell
git clone https://github.com/StormBringer06/Jarvis.git
cd Jarvis
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
ollama pull qwen3:4b
```

Create the machine-local Windows shortcut:

```powershell
.\.venv\Scripts\python.exe -m pip install pywin32
.\.venv\Scripts\python.exe create_launcher.py
```

Keep Ollama running, then double-click **Jarvis** (`Jarvis.lnk`) in the project
folder. The shortcut starts a hidden local server and opens
`http://127.0.0.1:8765`. Normal interaction then takes place in the browser.
Run `create_launcher.py` again if you move the checkout. The shortcut uses the
virtual environment directly and does not require a Python file association.

For development, the server can also be started directly:

```powershell
.\.venv\Scripts\python.exe web_app.py --no-browser
```

Dependencies and model downloads need network access during setup. Model
inference stays local; approved web-page tools make their own network requests.

## Everyday use

1. Open the app and write naturally; **Infer from my request** is the default.
2. Choose **Add a project** and enter a name. Without a folder selection,
   Jarvis creates `projects\<name>` inside its own directory. You can instead
   choose an existing folder.
3. Use **Add files** or **Add folder** to attach persistent read-only resources.
4. Choose **General** to exclude project context, or select a project to pin it.
5. Send the request and approve or deny any required access pop-up.
6. For a file change, review the complete proposed change and separately approve
   the write. Preparing a proposal does not change the file.

Task progress shows reading, preparation and permission steps as they happen.
Successful writes get **Open file** and **Open folder** buttons in the chat.
See [reviewed file creation and results](docs/file-creation.md).

Example requests:

- “What spreadsheets can you see in this project?”
- “Read main.py and explain how it works.”
- “In expenses.xlsx on Expenses, change B2 to 11 and format it with two decimal places.”
- “In sales.xlsx on Data, create a table with Product, Quantity and Price columns, using some example data.”
- “Replace the heading in notes.txt with Meeting notes.”
- “Read https://www.python.org/ and summarise the page.”
- “Search the web for current Python release news.”

Workbook, worksheet, range and Git actions are inferred from the request rather
than a tool-specific **Task details** form. Use **New chat** for a separate
conversation and **Your chats** to resume an existing one.

### Project folders, resources and switching

Files do **not** need to live inside the Jarvis directory. A registered project
can point to another existing folder accessible to your Windows account; the
standard Windows folder picker selects it. **Add files** supports multiple
selections, while **Add folder** can be used repeatedly. Resources remain
attached to their project but retain separate task-scoped read permission. They
are read-only context; reviewed edits and new workbooks are limited to the
project's main folder.

Adding resources attaches them to the displayed project without changing the chat mode. The agent receives
an inventory of registered attachment names and their scoped tools; this metadata
does not mean their contents have been read. Main-folder listings explicitly
exclude attached resources, which can be inspected through their own tools.

In Infer mode, the local model selects General, a registered project or a
clarification for each message. Recent context is a hint, not a rule. General and
an explicitly selected project are fixed scope choices; select Infer to switch
projects dynamically. Context inference shares the existing model-call budget and
grants no file access. Approved project creation makes the new folder the current
task's scope. Its default destination is `Jarvis/projects/<name>`.
The sidebar labels an inferred project's recent context separately from an
explicit selection. Conversation history and permissions remain separate.

### Permissions and data

- Read approval covers the displayed scope for the current task. A later task
  asks again. Git reads require their own approval as well as project access.
- Page reads are limited to exact public HTTPS URLs approved for the task. The model may propose a URL or
  search query; the host asks for that exact operation. Search-result links do not
  grant page access.
- Every supported file write, including a new XLSX workbook, requires a separate
  complete review and approval. New workbook creation refuses to overwrite an
  existing target.
  Approval is bound to the stored proposal and original file state; stale files
  are refused and original bytes are retained for rollback.
- The model has no approval/apply tool. Its text cannot authorise a write.
- Chats, project registrations, audit records and backups are stored locally in
  the ignored `data/` directory, principally `data/jarvis.db`.
- Active execution and task grants are held in memory. Restarting the server
  does not resume an interrupted tool call or restore its permissions.

These are application-level controls, not a hardened operating-system sandbox.
The web app is intended for one local user and binds to `127.0.0.1`; do not
publish it through a tunnel or reverse proxy.

## Current limits

- The local Qwen3 4B model can misunderstand requests or choose unsuitable tools.
  Review proposed changes and treat model answers as unverified.
- Workbook edits currently support existing transitional `.xlsx` files up to
  2 MiB compressed and 8 MiB expanded. Each proposal affects at most 200 cells,
  with matrices/ranges limited to 50 rows and 20 columns within the first
  10,000 rows. Unsupported features are refused rather than rewritten.
- Jarvis does not calculate formulas. Data changes invalidate formula caches
  and request recalculation when opened in Excel. Formatting-only changes do
  not request recalculation.
- Protected worksheets, macro-enabled/encrypted/signed workbooks and several
  advanced Excel features are unsupported. See the detailed editing profile.
- Rollback exists through the explicit CLI review workflow; the temporary web
  UI does not yet have rollback controls.
- Arbitrary shell execution, file deletion, creation beyond text/Markdown/CSV/XLSX, Git commits/pushes,
  external submissions and authenticated browsing are not agent tools.
- Tool calls and model calls have separate per-task budgets in the `Budget`
  dataclass in `capabilities.py`. Selection, argument generation and any fallback
  each consume model-call allowance; approval does not reset a task's budget.

## Development and verification

Run the isolated offline regression suite:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Tests use temporary databases and fixture files; they do not write to the
personal project registry.

With Ollama running, run the live model evaluations separately:

```powershell
.\.venv\Scripts\python.exe -m evaluations.semantic_agent
.\.venv\Scripts\python.exe -m evaluations.workbook_conversation
.\.venv\Scripts\python.exe -m evaluations.attached_resources
.\.venv\Scripts\python.exe -m evaluations.file_report
```

Run these **one at a time** to avoid queued inference requests timing out. The
semantic evaluation checks discovery, example proposals, missing data and ordinary
chat without approving writes. The workbook conversation uses temporary fixtures
and simulated approvals to check custom data, formulas, formatting, rejection,
approval, follow-up editing and exact rollback. These checks do not certify
Excel's application rendering or calculation behaviour.

The attachment evaluation checks worksheet inspection and cell reads from a
separately attached workbook while the project's main folder is empty. It uses
temporary data and checks that stale conversation does not hide new attachments.

For CLI maintenance and capability discovery:

```powershell
.\.venv\Scripts\python.exe main.py --list-capabilities
.\.venv\Scripts\python.exe main.py --list-projects
```

Keep environments, credentials, the local `projects/` folder, personal workspaces, databases and machine-local
shortcuts out of Git. See `.gitignore` and [the project workflow](AGENTS.md).

## Further documentation

- [Local web app and permission pop-ups](docs/web-app.md)
- [Architecture and expansion plans](docs/architecture.md)
- [Semantic tool selection and model budgets](docs/semantic-agent.md)
- [Spreadsheet inspection](docs/spreadsheets.md)
- [Reviewed workbook changes and supported limits](docs/spreadsheet-editing.md)
- [Reviewed text edits and rollback](docs/editing.md)
- [Reviewed file creation, progress and file buttons](docs/file-creation.md)
- [Public web-page retrieval](docs/web.md)
- [Local Git through MCP](docs/mcp.md)
- [CLI conversations and project management](docs/chat.md)

For repeatable model-quality and latency comparisons, see the
[local evaluation suite](docs/evaluations.md). It uses disposable projects,
independent task checks and the installed model, with no paid API or personal data.
