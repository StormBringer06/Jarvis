# Reviewed example tables in existing workbooks

Jarvis can now add a fixed synthetic example table to a **new worksheet** inside
an existing `.xlsx` workbook. This is a deliberately small first write capability,
not general spreadsheet editing. Existing cells are never overwritten.

Select the workbook's project in the web app and ask:

```text
Can you make a table in it with some example data?
Make an example table in it with some test data
Add an example table in test.xlsx
```

If no filename is supplied, Jarvis performs fresh scoped discovery and proceeds
only when it finds exactly one XLSX and the listing is complete. Otherwise name
the workbook in your message or the workbook field in Task details. This does
not rely on a model remembering or guessing a filename. Leave worksheet/range
fields blank: this operation always adds a new sheet.

The workflow requests project reads, prepares the entire proposed workbook in
memory/private SQLite, and displays a separate write pop-up showing its target,
hashes, new worksheet/table names and all 24 new cell values. Approval applies
only the exact stored bytes. Denial leaves the file untouched. The existing
host edit approval interface, stale-file and identity checks, original-byte
backups and byte-verified replacement are reused. No model can approve a write.

The result reports the new worksheet name so you can find it in Excel. It is
`Example data`, or a unique numbered variation. The table covers `A1:D6` with
Item, Quantity, Unit price (GBP) and Status columns, five example stationery
rows, filter buttons, banded rows and a frozen header. All data is synthetic.
The original active worksheet/view is retained; select the new tab to see the
table. No formulas are added, evaluated or recalculated.

Normal web chat uses semantic model decisions to discover filenames, select the
proposal tool and check its scope. No particular wording is required. The explicit
CLI `propose_spreadsheet_table` capability remains a zero-model testing workflow:
one proposal tool with a filename, or discovery plus proposal without one.
Existing project grants and budgets apply in both workflows.

## Preservation and limits

`spreadsheet_editing.py` adds native worksheet/table OOXML parts and appends only
the required workbook, relationship and content-type metadata. It preserves
every other existing package part's uncompressed contents, including worksheet
formulas, cached values, styles and charts. Existing XML namespace declarations
and compatibility attributes are retained. It does not round-trip the existing
file through a workbook converter.

The first profile accepts ordinary transitional OOXML XLSX packages up to 2 MiB,
with at most 2,000 parts and 32 MiB expanded data. Individual parts are capped at
8 MiB and suspicious compression ratios are refused. Encrypted, signed,
macro-enabled and structure-protected workbooks are refused. Workbooks already
containing 50 sheets are refused. Existing path, read-only and hard-link
restrictions apply. Unsupported layouts fail without writing.

The CLI host review/approval/rollback commands also work with these proposals.
Rollback requires a separate reviewed reverse operation, refuses newer file
changes and restores the exact original bytes. The temporary web UI still has
no rollback button. Windows replacement may fail if Excel locks the workbook;
close it and prepare a fresh proposal if necessary.

Tests reopen generated workbooks with openpyxl, inspect native table definitions,
compare existing part contents, exercise actual writes/rollback and verify both
approval and denial through the web worker. Excel application rendering and
calculation behaviour are not certified by these checks.
