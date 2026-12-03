# Persistent chat and project management

For a browser interface with permission pop-ups, double-click the `Jarvis` shortcut.
See [local web app usage](web-app.md). The commands below remain available for
testing and maintenance.

Completed chat turns now survive restarting Jarvis. They retain their project,
execution receipts and verification labels; conversation is not automatically
promoted to verified knowledge.

## Start and resume

```powershell
.\.venv\Scripts\python.exe main.py --chat --session-title "Everyday work"
.\.venv\Scripts\python.exe main.py --chat --project Jarvis
.\.venv\Scripts\python.exe main.py --list-sessions
.\.venv\Scripts\python.exe main.py --session SESSION_ID
.\.venv\Scripts\python.exe main.py --session SESSION_ID --task "Explain the previous answer further"
```

The full session ID is printed at startup; `--list-sessions` shows the 20 most
recent sessions. `/exit`, Ctrl+C and end-of-input leave completed turns saved.
An interrupted task is not automatically resumed. `--chat --task "..."` runs an
initial turn and continues interactively. `--session ID --task "..."` runs one
turn and exits unless `--chat` is also given.

## Projects and external folders

Register an existing folder without a Python helper:

```powershell
.\.venv\Scripts\python.exe main.py --register-project Finances --root "C:\Users\bened\Documents\Finances" --description "Personal spreadsheets"
.\.venv\Scripts\python.exe main.py --list-projects
```

Within chat:

```text
/register Finances "C:\Users\bened\Documents\Finances" "Personal spreadsheets"
/projects
/project Finances
/general
/auto
```

Registration grants no file access and does not change selection. The folder must
exist; names are checked without case distinctions to prevent ambiguous duplicates.
`/project NAME` pins the conversation until a direct scope change. `/general`
excludes project history. `/auto` uses the local model to select context per
message from project metadata and recent request hints. Naming a project inside
a quotation does not force a switch. Inference shares the execution model budget. Ambiguous file tasks ask you to identify a project.

Returning to a project restores its own recent conversation from this session.
Other projects, General turns and other sessions are excluded.

## One-task permissions and options

```text
/project Jarvis
/allow-read
Read main.py and explain the entry point

/allow-web https://www.python.org/
Summarise https://www.python.org/

/allow-web --search current Python release news
Search the web for current Python release news

/status
/revoke
```

One-shot CLI project pre-grants require an explicit `--project NAME`; the model
cannot choose a root and silently receive a pre-grant. Read grants cover the
selected project and its explicitly attached resources;
exact-URL/search-query grants are consumed by the next task, including failed or
ambiguous tasks. Switching project/mode clears them; resuming never restores
them. The model, retrieved content and stored conversation cannot issue host
commands. Existing `--allow-project-read`/`--allow-web` flags can grant the first
task when starting/resuming. General workspace reads remain enabled by default;
reapply `--no-workspace-read` on startup/resume when desired.
Search grants authorise only the exact query; result pages are not opened
automatically and need separate exact-URL grants.

Use `/task` for one turn with workbook/range/URL/capability options. Put `--`
before its request:

```text
/project Finances
/allow-read
/task --workbook "Budget.xlsx" --sheet "Expenses" --range A1:D10 -- Preview these cells

/allow-web https://www.python.org/
/task --capability general --url https://www.python.org/ -- Summarise this page
```

Workbook/URL options do not carry into later turns. Grant commands are separate
from `/task`. `/help` lists all commands.

Reviewed text-file proposals also work in chat through `/task --edit-file ...
--find ... --replace ... -- REQUEST`, followed by human `/review`, `/approve`,
`/rollback`, `/reject` and `/edit-status` commands. See [editing usage](editing.md).
Read grants never directly authorise file writes. In the web app, a new workbook
can be proposed inside a project and created only after a separate review and
approval; the web app can also request a new project and native parent-folder
selection.

Read-only Git MCP inspection uses `/allow-read` plus `/allow-mcp-git`, followed
by `/task --git-view status -- Read Git status`. Views also include `diff`,
`staged`, `log` and `overview`. Both grants expire after one task and are cleared
on switching/resuming. CLI startup supports `--allow-mcp-git` with
`--allow-project-read`. See [MCP usage and limits](mcp.md).

## Storage and limits

`chat_sessions` stores identity and selection; `session_turns` links ordered turns
to existing `task_runs`, `tool_events` and separate `model_events` diagnostics.
Model events contain stage/outcome/tool, duration and available token counts,
without prompts, replies or private reasoning. They are scoped to the chat and
removed with its run records. The run, receipts, diagnostics and turn commit
atomically. Existing registry/history rows are preserved. Data stays in the
ignored local `data/jarvis.db`. Session state never stores permission grants.

The model can receive up to twelve recent turns from this session and scope,
with 2,000 request / 4,000 reply character storage excerpts. Complete-prompt
budgeting decides which records fit, while treating earlier model replies as
potentially mistaken reference. Full stored transcripts remain accessible in the
UI. This is not automatic promotion of model prose into verified knowledge.

Original source receipts also provide a bounded retained-source index. The model
can recall a dated snapshot after renewed scope permission, or choose a normal
read to refresh it. Recall keeps the original source version and coverage; it
does not re-open the file or certify freshness. Removed attachment scopes and
other chats/projects are excluded. Saved history itself remains visible after a
grant expires; recalling source payloads still passes current-task policy.

This increment provides conversational persistence, not semantic memory,
multi-user accounts or mid-tool LangGraph checkpoint recovery. Use one
interactive process per session. Execution checkpoints and curated knowledge
remain separate future work.
