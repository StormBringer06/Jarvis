# Temporary local chat app

Double-click the `Jarvis` shortcut (`Jarvis.lnk`) in the Jarvis folder. It starts a hidden local
server and opens `http://127.0.0.1:8765` in your browser. Running it again reopens
the existing app. The existing virtual environment and requirements must be
installed. The shortcut calls the environment's Python directly, so no Windows
Python file association is needed. Run the environment's Python with
`create_launcher.py` after moving the
folder or setting up a new checkout to recreate this machine-local shortcut.
`launch_jarvis.pyw` remains the underlying launcher. Startup
errors appear in a message box; logs are in the ignored `data/ui-server.log`.
Ollama must be running with `qwen3:4b` for model answers. Arithmetic and explicit
Git views do not need model inference. The UI adds no packages or paid APIs.

## Using it

Write naturally and choose **Send message**, or press Ctrl + Enter. Under
**Working context**, choose **General**, a project, or **Choose from my message**
for existing deterministic project-name matching. **Add a project** registers an
existing folder anywhere accessible to your Windows account without granting
file access. **New chat** starts a separate conversation; **Your chats** resumes
an existing one. Normal interaction requires no terminal commands.

Natural chat uses [semantic tool selection](semantic-agent.md), including file
discovery and edit proposals. The model receives the available tool descriptions
and selects an action; approval is still controlled by the host.

Examples: “Calculate (125 * 48) + 375”, “Read main.py and explain how it works”,
“Show git status”, “Read https://www.python.org/”, or “Replace the heading in
notes.txt with Meeting notes”. **Task details** has optional workbook, sheet,
cell range and Git view fields, which apply only to the next message.

Project selection filters displayed history. Automatic mode displays this chat's
turns across its automatically selected projects; the model still receives only
the existing bounded history for the actual project of the current task. The UI
shows up to 100 turns; older records remain in SQLite.

## Permission pop-ups

Access is denied initially. A capability or tool needing access pauses execution
and opens a host-generated pop-up showing your task, requested operation and
scope. Choose **Approve for this task** or **Deny**. Escape also denies. Separate
requests cover supported project-file reads, general workspace reads, local Git
MCP access (in addition to project access), and each exact public HTTPS URL
explicitly included in your message, plus each exact public web-search query.
Search-result URLs are not granted and are never opened automatically.
Advertising tools never grants access.

Read approval covers that scope for the current task. A later task asks again.
Denied scopes stay denied for that task. Unknown tools, other roots, arbitrary
URLs and unsupported side effects cannot be enabled by the model. Generic
commands and external writes remain unavailable. The
[workbook editing workflow](spreadsheet-editing.md) supports bounded custom
tables, cell updates, formulas and formatting after a separate complete review.

File changes get a separate **Apply this exact file change?** pop-up with the
complete diff, target, hashes and checks. Approval invokes the existing host
workflow with a fresh review token, stale-file checks and retained original
bytes. The token is handled internally. Approving reads never approves a write;
denying the change rejects its proposal. Existing CLI review/rollback tools are
retained; this temporary UI does not yet provide rollback controls.

Prompts expire after five minutes as denials. Refresh reconnects to the current
task/prompt while the server runs. **Stop task** cancels pending approval and
prevents further protected operations; it cannot undo a completed action or
instantly interrupt a model/tool already running. Chat/project switching is
blocked until the task finishes. Stale pages cannot submit against a silently
changed project. The same coordinator invocation continues after approval,
preserving budgets and receipts instead of repeating earlier calls.

## Local execution and limits

The server binds only to `127.0.0.1`, validates Host and Origin headers, requires
a per-process HttpOnly SameSite cookie for APIs, serves three fixed assets, and
sets a restrictive content security policy. Model output and diffs are rendered
as plain text. This is a single-user local app, not an internet-facing service;
do not expose it through a tunnel or reverse proxy.

Chat/run logs remain in the ignored `data/jarvis.db`. `ui_permissions` records
requested, approved, denied, expired and cancelled decisions against task,
session, request and scope IDs. Audit records never restore permission. Active
tasks/grants exist only in memory and disappear on server restart; mid-task
execution cannot resume after restart. Existing model/capability limits remain.

For development, use `web_app.py --no-browser --port PORT` and the existing CLI.
Offline tests use temporary databases, scripted model replies and real HTTP
requests to check grants, denials, expiry, cancellation, stale prompts, origin
checks and actual reviewed file replacements. Visual browser verification could
not finish in this session because Computer Use could not reliably identify
Edge's current URL.
