# Reviewed file creation and visible results

Jarvis can propose new `.txt`, `.md` and `.csv` files in the selected project's
main folder. A proposal is not a saved file: the complete review must be approved
first. Existing targets are never overwritten.

Example requests:

- “Read the attached meeting notes and create report.md in this project.”
- “Save a short checklist as checklist.txt in this project.”
- “Create costs.csv in this project with Item and Amount columns and these rows: Paper, 12.50; Pens, 4.”
- “Summarise https://www.example.com/notice and save a Markdown report in this project, including the source URL.”

Read permissions for files and web pages remain separate from write approval.
Search results do not authorise opening result pages. The model should read the
requested evidence before drafting a sourced report and preserve source names,
dates and numbers. It can still make mistakes: byte verification does not
certify factual accuracy. Review the actual proposed content.
Mentioning an attachment does not force a read or hide creation tools. The agent
chooses the information needed for the task, including relevant partial reads,
evidence already available in the task, supplied text and generated templates.
Read results include observation IDs, source versions where available and coverage;
separate visibility metadata identifies shortened model excerpts.

Proposals declare their `content_basis`: supplied, generated, source-based or
mixed. Source-based/mixed content requires `source_observations` with successful
current-task IDs. Missing/unknown IDs return feedback rather than creating a proposal. The host review
displays the declared snapshots, or explicitly states that no tool-source
references were declared. Stored declarations are protected by the proposal's
fingerprint. They do not prove factual support, complete coverage or current
source freshness. Supplied/generated content needs no source reference. The
declared basis is a model judgement and can itself be mistaken; review the content.

## Creation profile

`propose_new_text_file` accepts a relative filename and complete content.
`editing.py` checks scope, extension, UTF-8 content and the full diff before
storing the proposal. The model cannot approve or apply it. Host approval
rechecks that the target is still absent and the parent folder has not changed,
creates without overwriting, and verifies the written bytes. Denial creates nothing.

Parent directories must already exist. The initial profile allows at most
100,000 UTF-8 bytes and a complete review of at most 24,000 characters. New text
files use LF line endings. Protected and linked paths remain excluded. CSV uses
comma-separated rows with consistent column counts; spreadsheet formula cells
and separator directives are refused. Prefix formula-like literal text with an
apostrophe when appropriate. No formula calculation is performed.

Existing edits retain original-byte backups and separately reviewed rollback.
New-file creation cannot currently be rolled back through that workflow; it
does not authorise deleting files.

## File buttons and progress

Successful host writes offer **Open file** and **Open folder** in the corresponding
chat result, including after resuming a chat. Buttons come from successful host
approval receipts and stored proposals, never from model prose. Pending and
declined proposals have no buttons.

Opening is a direct Windows host action, not a model tool. The host checks the
chat/project, proposal integrity, path scope and approved bytes again. Files
changed after approval must use their latest reviewed result. **Open file** is
limited to `.txt`, `.md`, `.csv` and `.xlsx`; source-code results offer folder
opening only. No shell or model-provided launch command is accepted. Windows
uses the configured application for the selected file type.

During a task, the activity area shows actual coordinator, tool and host stages:
considering the request, reading evidence, preparing, waiting for permission and
saving. It does not show private reasoning or certify interpretation. Recent
activity is bounded and held in memory; run receipts and edit events remain
the durable audit evidence.

The offline suite covers denial, stale targets, scoped result actions and report
workflows using attachments and public-page fixtures. With Ollama running,
`python -m evaluations.file_report` checks a report from temporary attached notes
through review, approval and a persistent file result. It never accesses personal
project files or launches applications.
