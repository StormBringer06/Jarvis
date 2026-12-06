# Temporary local chat app

Double-click the `Jarvis` shortcut (`Jarvis.lnk`) in the Jarvis folder. It starts a hidden local
server and opens `http://127.0.0.1:8765` in your browser. Running it again stops
the existing Jarvis server gracefully before starting a fresh one. Pending
permissions are denied and new work is blocked; an operation already dispatched
is allowed to settle. The launcher never force-kills it. If shutdown takes more
than twenty seconds, it asks you to wait and reopen Jarvis. The existing virtual environment and requirements must be
installed. The shortcut calls the environment's Python directly, so no Windows
Python file association is needed. Run the environment's Python with
`create_launcher.py` after moving the
folder or setting up a new checkout to recreate this machine-local shortcut.
`launch_jarvis.pyw` remains the underlying launcher. Startup
errors appear in a message box; logs are in the ignored `data/ui-server.log`.
Ollama must be running with `qwen3:4b` for model answers. Arithmetic does not
need model inference. The UI adds no packages or paid APIs.

## Using it

Write naturally and choose **Send message**, or press Ctrl + Enter. **Infer from
my request** is the default: general questions stay general, while file-oriented
requests use a named, recently used, or unambiguous project. Choose a project to
pin the chat. Select Infer mode for dynamic project switching. **General** disables
project context for that chat.

Complex requests can use an adaptive task plan. The activity area shows the
specialist subtasks and their current states; the saved reply includes a
collapsible plan with its deliverables and dependencies. These are execution
states, not private model reasoning or a guarantee that the answer is correct.
Prepared changes still open the usual complete review and permission pop-up.
See [adaptive delegation](delegation.md) for budgets and limitations.

Use **Response mode** beside Send message to choose **Auto** (the default),
**Instant** (direct answers/tools without delegation) or **Delegate** (start a
specialist task plan). Instant still asks for permissions and can take time when
tools are needed. Delegate skips the model's decision about whether to plan;
it does not skip context selection, source access or write approval. The chosen
mode stays selected while the page is open and resets to Auto on reload.
Direct work keeps its six-call ceiling; delegated work can use 32 calls shared
by all workers, including any calls already spent selecting context or actions.

**Add a project** requires only a name. If no folder is selected, Jarvis creates
`projects\<name>` inside the Jarvis directory. The form shows the default location;
**Choose existing folder** selects an existing project folder instead, and
**Use default folder** clears that selection.
If Jarvis proposes a substantial new artefact such as a budgeting
spreadsheet, Jarvis first asks permission to create a project at the displayed
destination. It defaults to `Jarvis\projects`; an explicitly supplied existing
parent folder can override that location. The project is
switched into the current conversation.

**Add files** opens a multi-select file picker; **Add folder** attaches one folder.
They attach to the project displayed when the request was sent. Infer mode stays
in Infer mode. If the displayed destination changed behind the scenes, a stale
request is rejected and the page refreshes instead of attaching to another project.
Selected resources stay attached to the project across chats, can be removed
from the sidebar, and never broaden to a shared parent directory. When used,
each attached file/folder gets its own task-scoped read permission prompt.
Adding resources attaches them to the project currently displayed in the sidebar
without changing the chat's mode. **Infer from my request** stays dynamic: a later
message can use general context or another inferred project. A chat with an
explicit project selected keeps that selection. **General**, and inferred chats
with no displayed project, require a project before resources can be added.
Registered names and the matching tool namespaces are included when the model
selects that project for the current request,
even if earlier conversation said the main folder was empty. These names are
registration metadata, not verified file contents. Main-folder listings also
show the registered attachment inventory; single attached spreadsheets have
their own filename-discovery tool, which never scans sibling files.
Explicitly selecting a file keeps its exact filename in the inventory even if
an attached folder already contains it. Files inside the main project folder can
also be selected as explicit references. Selecting the same path again does not
duplicate it. File-only read permission does not grant access to the containing
folder or its other files. Full filenames are preserved, including repeated
extensions such as `update.txt.txt`; no file is renamed or copied.
Attached resources are read-only context; reviewed edits and new workbooks are
limited to the project's main folder. A reference to a file already inside that
folder does not remove the existing ability to propose a separately approved edit
through the main-folder tools.

`python -m evaluations.attachment_read` exercises Add folder followed by Add files
with a temporary text file, then asks the local model to read it despite an earlier
incorrect chat reply. It checks an unpredictable reference code from the actual
read result. Native picker selections are fixtures; personal files and the project
registry are not used.
The 2 December 2026 live check exhausted the local model's generation allowance
before dispatching any tool. This remains a model-generation failure, separate
from the regression-tested attachment registration, inventory and permission flow.

Pickers use Windows' modern [Common Item Dialog](https://learn.microsoft.com/en-us/windows/win32/shell/common-file-dialog)
with [per-monitor DPI awareness](https://learn.microsoft.com/en-us/windows/win32/hidpi/dpi-awareness-context).
The foreground browser window is supplied as the owner so Windows can place
the picker on that window's monitor. Placement remains controlled by Windows.

**Delete project** removes its project/resource registrations from Jarvis without
deleting any physical files or folders. Existing chats are kept and switched to
inferred context. **Delete chat** removes the saved conversation, run and
permission records, then opens a fresh chat; separate file-review and rollback
records are retained. Both actions require confirmation.

**New chat** starts a separate conversation; **Your chats** resumes an existing
one. Normal interaction requires no terminal commands.

Natural chat uses [semantic tool selection](semantic-agent.md), including file
discovery and edit proposals. The model receives the available tool descriptions
and selects an action; approval is still controlled by the host.

Examples: “Calculate (125 * 48) + 375”, “Read main.py and explain how it works”,
“Show git status”, “Read https://www.python.org/”, “Replace the heading in
notes.txt with Meeting notes”, or “Create a new budgeting spreadsheet for the
household”. Workbook, sheet, range and Git actions are inferred from the request;
there is no tool-specific task-details form.

Automatic mode displays this chat's turns across its automatically selected
projects; the model still receives only the bounded history for the actual
project of the current task. General questions do not inherit project history.
The UI shows up to 100 turns; older records remain in SQLite.

## Permission pop-ups

Access is denied initially. A capability or tool needing access pauses execution
and opens a host-generated pop-up showing your task, requested operation and
scope. Choose **Approve for this task** or **Deny**. Escape also denies. Separate
requests cover the project root and each attached resource separately, general
workspace reads, local Git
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

File changes and new XLSX workbooks get a separate **Apply this exact file
change?** pop-up with the complete diff, target, hashes and checks. New workbook
approval uses a no-overwrite create operation and verifies the written bytes.
New text, Markdown and CSV files use the same complete review and no-overwrite
creation flow. Successful writes offer persistent **Open file** and **Open folder**
buttons; only approved, unchanged results in the current chat can be opened.
Source-code files offer folder opening only. See [file creation](file-creation.md).
Approval invokes the existing host
workflow with the coordinator's single structured review, stale-file checks and
retained original bytes. The token stays in the host review record; the browser
neither parses it from text nor requests a second review. It is excluded from
saved task text and receipts. The job retains the inference counters and model
stage diagnostics after the separate file decision. Approving reads never approves a write;
denying the change rejects its proposal. Existing CLI review/rollback tools are
retained; this temporary UI does not yet provide rollback controls.

Prompts expire after five minutes as denials. Refresh reconnects to the current
task/prompt while the server runs. **Stop task** cancels pending approval and
prevents further protected operations; it cannot undo a completed action or
instantly interrupt a model/tool already running. Chat/project switching is
blocked until the task finishes. Stale pages cannot submit against a silently
changed project. The same coordinator invocation continues after approval,
preserving budgets and receipts instead of repeating earlier calls.

The activity area shows actual host stages: considering the request, reading,
preparing, waiting for permission and saving. Recent progress is held in memory
and contains no private reasoning. Tool and edit receipts remain the durable
audit evidence.

While the local model generates an action or tool arguments, the activity area
shows the generation stage and elapsed time. File-content generation appears as
**Composing the complete file content**. These are host status messages, not
streamed drafts or private reasoning. **Cancel** discards unfinished generation
and closes its stream at the next received chunk. Waiting for the first chunk
or a stalled connection can delay this until the local request resumes or times
out. No partial document is proposed or written. A complete proposal still needs
its normal separate approval.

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
checks and actual reviewed file replacements.

Infer mode uses a counted semantic context decision, not project-name or action-verb
matching. The sidebar says **Recent project** for its inferred hint; this does not
fix the scope of the next message. General and manually selected project modes
are authoritative. Project creation, public page reads and searches remain
requestable independently of the words used; each exact operation still needs
its host approval.

## Follow-up context

Jarvis can select a recall tool for an earlier source snapshot in this chat and
project. It asks for the relevant source permission again for a later task.
Recalling shows historical evidence, not a fresh read; the original timestamp,
version/hash and coverage are retained. The model can instead choose a normal
read when current information is needed. Earlier assistant replies remain
unverified conversational reference. No request wording forces either choice.
