# Read-only spreadsheet inspection

For reviewed custom tables, cell updates, formulas and formatting, see
[workbook editing](spreadsheet-editing.md). These require separate write approval
and remain subject to the documented bounded editing profile.

Ask “What spreadsheets can you see?” or “List spreadsheets” to discover filenames
in the selected project (or general workspace). This requests read access in the
web app. Normal chat selects tools semantically; the explicit `list_spreadsheets`
workflow uses one tool call with zero model calls. Nested folders are included;
protected/hidden/linked paths are excluded. Discovery recognises `.xlsx`, `.xls`,
`.xlsm`, `.csv`, `.tsv` and `.ods`; only `.xlsx` has the workbook preview workflow.
It does not open file contents or establish that a named workbook is valid.
Scans stop at 2,000 entries, 100 results, a bounded output size or two seconds;
incomplete listings are explicitly labelled. Inaccessible entries also make the
listing incomplete. The general agent can use this same scoped listing tool.

The `inspect_spreadsheet` capability uses openpyxl locally. It lists sheets and
declared dimensions, then previews one bounded range with exact sheet/cell
references. Direct inspection uses zero model calls. No workbook is saved or
changed; Excel is not launched. Macro execution, formula calculation, and external
link fetching are absent.

Install the project dependencies after updating:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

If spreadsheet dependencies are unavailable, this capability reports
`unsupported`; unrelated capabilities such as arithmetic remain usable.

## General workspace

Place a workbook under the existing `workspace/` directory. Paths are relative to
that directory; nested folders are supported. Personal workbooks stay excluded
from Git by the existing workspace ignore rule.

```powershell
# Inspect metadata; specify --sheet to preview a multi-sheet workbook.
.\.venv\Scripts\python.exe main.py --general --capability inspect_spreadsheet --task 'Inspect "My Budget.xlsx"'

# List sheets without a preview.
.\.venv\Scripts\python.exe main.py --general --task 'List sheets in "My Budget.xlsx"'

# Select one sheet and range explicitly.
.\.venv\Scripts\python.exe main.py --general --workbook "My Budget.xlsx" --sheet "Expenses" --range A1:F10 --task "Preview these cells"
```

A workbook with exactly one sheet is previewed automatically. The default preview
is `A1:F10`. `--no-workspace-read` disables both text and workbook readers. When a
project is selected, general workspace tools are not exposed.

## Project workbooks

Paths are relative to the selected registered project root. Selection alone does
not grant access:

```powershell
.\.venv\Scripts\python.exe main.py --project BudgetApp --allow-project-read --workbook "data-files/expenses.xlsx" --sheet "Expenses" --range A1:D20 --task "Preview these cells"
```

`BudgetApp` is an example name; use a project registered on your computer. The
existing protected `data/` directory remains blocked because Jarvis stores private
registry/history there. Absolute paths, parent traversal, protected names, linked
paths and alternate data streams are refused. The same path policy now serves
source and spreadsheet readers.

## What the evidence means

Cell records preserve numbers, booleans, blanks, Excel errors, dates/times, and
durations (seconds). Number formats are retained in receipts. This is typed source
data, not a reproduction of Excel's on-screen formatting.

Formula records contain formula text and a separately loaded cached value from the
same immutable workbook snapshot. A missing/blank cache is shown explicitly.
Cached zero and false values remain values rather than becoming missing. Caches
can be stale; no calculation engine has verified them. Both formula and cache views
use read-only loading with external-link preservation disabled.

`spreadsheet_evidence` certifies the inspection, not business correctness, fresh
formula results, aggregation, or whole-workbook analysis. General agent summaries
remain `unverified`. Cell contents are untrusted data. The deterministic preview
does not send those contents to a model. Model-driven tool use may receive excerpts
under the same existing tool policy and task budgets.

Each receipt includes the requested path/range, returned cell addresses, truncation
flags, and a SHA-256 source snapshot fingerprint. The specialist detects changes
between its metadata and range reads rather than silently combining snapshots.

## Limits

- Only `.xlsx`: `.xls`, `.xlsm`, encrypted files, and detected VBA payloads are unsupported.
- 10 MiB input; 32 MiB expanded ZIP; 8 MiB per archive part; 2000 parts. Duplicate
  ZIP names, suspicious expansion ratios, and XML entities are rejected. These are
  conservative application controls, not a hardened OS sandbox.
- Up to 200 requested cells, 50 rows and 20 columns per range, within the first
  10000 rows and Excel's column limit. Whole-column and whole-row ranges are refused.
- Sheet lists show up to 50 sheets, including hidden-state labels. Dimensions are
  workbook declarations, not counts of actual non-empty cells.
- Cell text is capped at 200 characters; formula text at 500 characters. An
  approximate 6000-character cell-record budget bounds each preview. Truncation
  is explicit and yields a partial preview; choose a smaller range for more detail.
- General task limits still apply: five dispatched tools and six model calls.
  Metadata plus a range normally consumes two tool calls.

Tests generate disposable workbooks and exercise typed values, formula/cache
semantics, byte preservation, malformed/oversized input, dimensions, permissions,
scope isolation, no-network formula handling, and coordinator routing.

Reader behaviour follows the [openpyxl loading documentation](https://openpyxl.readthedocs.io/en/stable/tutorial.html)
and [read-only mode documentation](https://openpyxl.readthedocs.io/en/stable/optimized.html).
