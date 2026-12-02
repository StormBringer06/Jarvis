# Reviewed workbook changes

Normal chat can propose custom tables, cell values, formulas and basic formatting
in an existing `.xlsx` file, or prepare a new workbook inside a project. No
particular wording is required. For example:

```text
In book.xlsx on Data, put Product, Quantity and Price in A1:C1,
then Pens, 3 and 2.50 in row 2. Make this an Excel table named Sales.
Make the header bold and format C2 as £#,##0.00.
```

Follow-up requests can update individual cells or ranges. Name the worksheet
when it is ambiguous. A new worksheet is supported when explicitly requested.
The model selects `propose_workbook_changes` and constructs a typed plan from
the request and actual tool evidence. Discovery and previews remain available
to establish filenames, sheets and existing contents. The simpler fixed
demonstration-table tool also remains available in normal chat; the model can
choose it for a basic example, without wording-based routing. The explicit CLI
`propose_spreadsheet_table` workflow retains the same demonstration.

For a substantial new workbook request, the web app can ask permission to create
a project, then opens a native parent-folder picker and creates a named child
folder. The model can propose a new `.xlsx` in that project's main folder. It
starts from a clean workbook with the requested first worksheet; it cannot
overwrite an existing target. See [web app usage](web-app.md).

Project reads require permission. The host then presents a separate write
pop-up containing every proposed cell change, before/after values and formats,
table or worksheet additions, widths and calculation-cache changes. Review the
whole proposal: the local model can misunderstand a request. It cannot approve
or save its own changes. Rejection leaves the file untouched.

Approval is bound to the exact stored bytes, project, session, file identity and
original content hash. Existing files changed since the review are refused;
new workbook creation rechecks that the destination remains absent and refuses
to overwrite a file created after review. Original-byte backups, verified
replacement and separately reviewed rollback use the existing edit lifecycle.
CLI rollback restores the exact original bytes; the temporary
web UI does not yet have a rollback button. Close Excel if it locks the file.

## Supported plan

`changes` contains an exact `sheet_name`, optional `create_sheet`, `start_cell`
and a rectangular `values` matrix. Strings are literal, including strings that
start with `=`. Intentional formulas go in the separate `formulas` address map.
`formats` applies bold and one of the supported number formats to an A1 range;
`column_widths` maps column letters to widths. `as_table` and an optional
`table_name` create a native Excel table with unique text headers and data rows.

Formats include General, integer/decimal, grouped integer/decimal, percentages,
GBP currency and `yyyy-mm-dd`. Formula syntax supports bounded local A1
references, arithmetic and an allowlist including SUM, IF, ROUND, COUNT and
lookup/text functions. No formula is evaluated by Jarvis. Data changes clear
formula caches throughout the workbook and request full recalculation when
opened in Excel; the review lists every cleared cache. Formatting alone does
not request recalculation. Cycles and unsupported formulas are refused.

## Preservation and limits

`workbook_changes.py` patches OOXML directly, retaining namespace declarations
and unknown nodes. Untouched ZIP parts retain their exact uncompressed contents;
the file is not saved through a workbook converter. Existing comments, charts,
other worksheets and unrelated styles are covered by preservation tests.
The changed parts and calculation settings appear in the review.

The initial general editing profile is intentionally bounded:

- Existing transitional XLSX, or a new clean workbook, at most 2 MiB compressed,
  8 MiB expanded and
  2,000 package parts; at most 50 worksheets and 100,000 indexed source cells.
- At most 200 affected cells per proposal, matrices/ranges of at most 50 rows
  and 20 columns, within the first 10,000 rows. Strings are at most 1,000
  characters. Complete reviews over 24,000 characters are refused, never hidden.
- New tables cannot overlap existing ones. Existing table headers, calculated
  columns and totals, merged-cell edits, rich-cell overwrites and shared/array
  formula-group overwrites are refused. Existing ordinary table body values
  can be edited.
- Protected worksheets, macro-enabled, encrypted and signed packages are
  unsupported. Data edits requiring recalculation refuse external-data links,
  connections and unsupported existing formulas. Chartsheets are unsupported.
  Path, read-only and hard-link restrictions remain in force.

Unsupported workbooks fail without saving. This does not cover every Excel
feature. Workbook reopening and package comparisons verify the stored result;
Excel application rendering, chart refresh and calculation are not certified.

Run `python -m evaluations.workbook_conversation` with Ollama for the live local
model conversation check. It uses temporary workbooks/databases and simulated
approvals to test custom data, formulas, formatting, rejection, approval,
follow-up editing and exact rollback, separate from offline regression tests.
