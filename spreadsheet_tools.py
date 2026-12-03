"""Bounded, read-only XLSX inspection. Never evaluates formulas or saves workbooks."""
from file_arguments import RelativePath
from contextlib import ExitStack
from datetime import date, datetime, time, timedelta
from io import BytesIO
import json
import hashlib
from pathlib import Path
import re
from zipfile import ZipFile

import defusedxml  # Required by openpyxl's XML safety support.
from langchain_core.tools import tool
from openpyxl import load_workbook
from openpyxl.utils.cell import get_column_letter, range_boundaries

from scoped_files import resolve_read_path, resolve_unlinked_path

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_EXPANDED_BYTES = 32 * 1024 * 1024
MAX_PART_BYTES = 8 * 1024 * 1024
MAX_ENTRIES = 2000
MAX_CELLS = 200
MAX_ROW = 10_000
MAX_OUTPUT_CHARS = 6000


def _snapshot(root: Path, relative_path: RelativePath, single_file: Path | None = None) -> bytes:
    path = resolve_read_path(root, relative_path)
    if single_file is not None and path != single_file:
        raise ValueError("The attached file scope does not include that path")
    if path.suffix.casefold() != ".xlsx":
        raise ValueError("Only .xlsx workbooks are supported; .xls and .xlsm are not")
    with path.open("rb") as stream:
        raw = stream.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError("Workbook exceeds the 10 MiB input limit")
    # Work from one bounded immutable snapshot, including both formula/cache views.
    with ZipFile(BytesIO(raw)) as archive:
        parts = archive.infolist()
        if len(parts) > MAX_ENTRIES or len({part.filename for part in parts}) != len(parts):
            raise ValueError("Too many or duplicate archive parts")
        if sum(part.file_size for part in parts) > MAX_EXPANDED_BYTES:
            raise ValueError("Workbook exceeds the expanded archive limit")
        for part in parts:
            if part.flag_bits & 1 or part.file_size > MAX_PART_BYTES:
                raise ValueError("Encrypted or oversized workbook part")
            if part.file_size > 1024 * 1024 and part.file_size / max(1, part.compress_size) > 1000:
                raise ValueError("Suspicious archive expansion ratio")
            if "vbaproject" in part.filename.casefold():
                raise ValueError("Macro-enabled workbook content is unsupported")
    return raw


def _open(stack, raw, *, data_only):
    workbook = load_workbook(BytesIO(raw), read_only=True, data_only=data_only, keep_links=False)
    stack.callback(workbook.close)
    return workbook


def _value(value):
    if isinstance(value, (datetime, date, time)):
        return value.isoformat(), "datetime" if isinstance(value, datetime) else type(value).__name__
    if isinstance(value, timedelta):
        return value.total_seconds(), "duration_seconds"
    if isinstance(value, str):
        return value[:200], "text"
    if value is None:
        return None, "blank"
    if isinstance(value, bool):
        return value, "boolean"
    if isinstance(value, (int, float)):
        return value, "number"
    return str(value)[:200], "unsupported"


def _render(data):
    """Deterministic evidence; workbook text is never treated as instructions."""
    if data["kind"] == "workbook_info":
        lines = [f"Workbook: {data['path']} | Sheets: {data['sheet_count']}"]
        for sheet in data["sheets"]:
            lines.append(f"- {sheet['name']!r} ({sheet['state']}): declared rows={sheet['declared_rows']}, columns={sheet['declared_columns']}")
        if data["truncated"]:
            lines.append("[Sheet list truncated to 50 entries]")
        lines.append("Dimensions are workbook declarations, not verified non-empty-cell counts.")
        return "\n".join(lines)
    lines = [f"{data['path']} | Sheet: {data['sheet']!r} | Requested range: {data['requested_range']}"]
    for cell in data["cells"]:
        reference = f"'{data['sheet'].replace(chr(39), chr(39)*2)}'!{cell['cell']}"
        if "formula" in cell:
            lines.append(f"{reference}: formula={cell['formula']!r}; cached={cell['cached_value']!r} ({cell['cache_status']})")
        else:
            lines.append(f"{reference}: {cell['value']!r} ({cell['type']})")
        if cell.get("text_truncated"):
            lines.append("  [Cell text/formula truncated]")
    if not data["range_complete"]:
        lines.append("[Requested range truncated; returned cell addresses above identify actual coverage]")
    lines.append("Formulas were not calculated. Cached values may be missing or stale. This is a range preview, not whole-workbook analysis.")
    return "\n".join(lines)


def create_spreadsheet_tools(read_root: str, *, tool_prefix: str = "", single_file: bool = False):
    scope_label = Path(read_root).name
    attached_file = None
    root = resolve_unlinked_path(read_root)
    if single_file:
        if not root.is_file():
            raise ValueError("Invalid attached spreadsheet")
        attached_file = root
        root = root.parent
    if not root.is_dir():
        raise ValueError("Invalid spreadsheet root")

    def tool_name(name):
        return f"{tool_prefix}_{name}" if tool_prefix else name

    scope_description = (f"the attached resource {scope_label!r}" if tool_prefix
                         else "the active project or workspace")

    @tool(tool_name("inspect_workbook"),
          description=f"Inspect bounded XLSX sheet metadata in {scope_description}; does not change or calculate the workbook.",
          response_format="content_and_artifact")
    def inspect_workbook(relative_path: RelativePath) -> tuple:
        """List an XLSX workbook's sheets and declared dimensions without changing it."""
        try:
            raw = _snapshot(root, relative_path, attached_file)
            with ExitStack() as stack:
                workbook = _open(stack, raw, data_only=False)
                names = workbook.sheetnames
                sheets = [dict(name=name, state=workbook[name].sheet_state,
                               declared_rows=workbook[name].max_row,
                               declared_columns=workbook[name].max_column) for name in names[:50]]
                data = dict(ok=True, kind="workbook_info", path=relative_path,
                            sheet_count=len(names), sheets=sheets, truncated=len(names) > 50,
                            source_sha256=hashlib.sha256(raw).hexdigest())
            return _render(data), data
        except Exception as exc:
            return f"Workbook error: {type(exc).__name__}: {exc}", {"ok": False}

    @tool(tool_name("read_workbook_range"),
          description=f"Read one bounded XLSX range in {scope_description}; formulas and cached values stay separate and are not recalculated.",
          response_format="content_and_artifact")
    def read_workbook_range(relative_path: RelativePath, sheet_name: str, cell_range: str = "A1:F10") -> tuple:
        """Read one XLSX range, preserving formulas and cached values separately.

        At most 200 requested cells, 20 columns, 50 rows, within the first 10000
        rows. Cell text and output are bounded; exact returned cells are recorded.
        Cached values are never recalculated or certified fresh.
        """
        try:
            if not re.fullmatch(r"[A-Za-z]{1,3}[1-9]\d{0,4}(?::[A-Za-z]{1,3}[1-9]\d{0,4})?", cell_range):
                raise ValueError("Use a bounded A1 cell range, without a sheet prefix")
            first_col, first_row, last_col, last_row = range_boundaries(cell_range)
            height, width = last_row - first_row + 1, last_col - first_col + 1
            if (height < 1 or width < 1 or height > 50 or width > 20
                    or height * width > MAX_CELLS or last_row > MAX_ROW or last_col > 16384):
                raise ValueError("Range exceeds the 200-cell, 50-row, 20-column or first-10000-row limits")
            raw = _snapshot(root, relative_path, attached_file)
            with ExitStack() as stack:
                formulas = _open(stack, raw, data_only=False)
                cached = _open(stack, raw, data_only=True)
                if sheet_name not in formulas.sheetnames:
                    raise ValueError("Sheet not found; use inspect_workbook to list exact sheet names")
                bounds = dict(min_row=first_row, max_row=last_row, min_col=first_col, max_col=last_col)
                original_rows = formulas[sheet_name].iter_rows(**bounds)
                cached_rows = cached[sheet_name].iter_rows(**bounds)
                cells, size, complete = [], 0, True
                for row_number, (source_row, cached_row) in enumerate(zip(original_rows, cached_rows), first_row):
                    for column, (source, saved) in enumerate(zip(source_row, cached_row), first_col):
                        value, kind = _value(source.value)
                        record = dict(cell=f"{get_column_letter(column)}{row_number}", value=value, type=kind,
                                      number_format=str(getattr(source, "number_format", "General"))[:100])
                        if source.data_type == "f":
                            formula = source.value if isinstance(source.value, str) else (getattr(source.value, "text", None) or "[Unsupported formula object]")
                            cache, cache_kind = _value(saved.value)
                            if saved.data_type == "e":
                                cache_kind = "excel_error"
                            record.update(value=None, type="formula", formula=formula[:500],
                                cached_value=cache, cached_type=cache_kind,
                                cache_status="missing_or_blank" if saved.value is None else "unverified")
                            record["text_truncated"] = len(formula) > 500 or (isinstance(saved.value, str) and len(saved.value) > 200)
                        elif isinstance(source.value, str):
                            record["text_truncated"] = len(source.value) > 200
                        if source.data_type == "e":
                            record["type"] = "excel_error"
                        cost = len(json.dumps(record, ensure_ascii=True)) + 1
                        if size + cost > MAX_OUTPUT_CHARS:
                            complete = False
                            break
                        cells.append(record)
                        size += cost
                    if not complete:
                        break
                complete = complete and len(cells) == height * width and not any(cell.get("text_truncated") for cell in cells)
                data = dict(ok=True, kind="workbook_range", path=relative_path, sheet=sheet_name,
                            requested_range=cell_range.upper(), cells=cells, range_complete=complete,
                            formulas_recalculated=False, workbook_complete=False,
                            source_sha256=hashlib.sha256(raw).hexdigest())
            return _render(data), data
        except Exception as exc:
            return f"Workbook error: {type(exc).__name__}: {exc}", {"ok": False}

    return [inspect_workbook, read_workbook_range]
