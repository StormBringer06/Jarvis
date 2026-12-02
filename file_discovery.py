"""Bounded filename discovery; no workbook contents are opened or evaluated."""
from collections import deque
import json
import os
from pathlib import Path
import time

from langchain_core.tools import tool
from scoped_files import resolve_read_path, resolve_unlinked_path
from resource_inventory import render_resource_inventory

SPREADSHEET_EXTENSIONS = {".xlsx", ".xls", ".xlsm", ".csv", ".tsv", ".ods"}
MAX_ENTRIES = 2000
MAX_RESULTS = 100
MAX_TEXT = 6000
MAX_SECONDS = 2


def discover_spreadsheets(root):
    root = resolve_unlinked_path(root)
    if not root.is_dir():
        raise ValueError("Invalid discovery directory")
    directories = deque([root])
    files, scanned, text_size, incomplete = [], 0, 0, False
    deadline = time.monotonic() + MAX_SECONDS
    while directories and not incomplete:
        directory = directories.popleft()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    if scanned >= MAX_ENTRIES or time.monotonic() >= deadline:
                        incomplete = True
                        break
                    scanned += 1
                    relative = (directory / entry.name).relative_to(root).as_posix()
                    try:
                        path = resolve_read_path(root, relative)
                        if entry.is_symlink() or path.is_junction():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            directories.append(path)
                        elif entry.is_file(follow_symlinks=False) and path.suffix.casefold() in SPREADSHEET_EXTENSIONS:
                            rendered = json.dumps(relative, ensure_ascii=False)
                            if len(files) >= MAX_RESULTS or text_size + len(rendered) + 100 > MAX_TEXT:
                                incomplete = True
                                break
                            files.append(dict(path=relative, format=path.suffix.casefold(),
                                              xlsx_preview=path.suffix.casefold() == ".xlsx"))
                            text_size += len(rendered) + 100
                    except ValueError:
                        # Hidden/protected/linked paths are outside the readable scope.
                        continue
                    except OSError:
                        incomplete = True
                        break
        except OSError:
            incomplete = True
    return dict(ok=True, kind="spreadsheet_listing", root=str(root), files=sorted(files, key=lambda f: f["path"].casefold()),
                complete=not incomplete, scanned_entries=scanned)


def render_listing(data):
    lines = [f"Spreadsheet files in the selected folder (relative paths):"]
    for item in data["files"]:
        support = "XLSX preview available" if item["xlsx_preview"] else "filename discovery only; XLSX preview unavailable"
        lines.append(f"- {json.dumps(item['path'], ensure_ascii=False)} ({support})")
    if not data["files"]:
        lines.append("No permitted spreadsheet filenames were found" + (" in the scanned portion." if not data["complete"] else "."))
    if not data["complete"]:
        lines.append("Listing is incomplete: a scan/output/time limit or inaccessible entry stopped discovery.")
    lines.append("Filenames only. Workbook contents were not opened or verified; protected and linked paths are excluded.")
    return "\n".join(lines)


def create_discovery_tools(root, *, tool_prefix: str = "", single_file=False, registered_resources=()):
    root = resolve_unlinked_path(root)
    attached_file = root if single_file else None
    if single_file:
        if not attached_file.is_file():
            raise ValueError("Invalid attached spreadsheet file")
        root = root.parent
    if not root.is_dir():
        raise ValueError("Invalid discovery directory")

    name = f"{tool_prefix}_list_spreadsheets" if tool_prefix else "list_spreadsheets"
    scope_description = (f"the single attached file {attached_file.name!r}" if attached_file else
                         f"the attached folder {root.name!r}" if tool_prefix else
                         "the project's main folder only, excluding separately attached resources")

    @tool(name, description=f"List bounded .xlsx, .xls, .xlsm, .csv, .tsv and .ods filenames in {scope_description}; never opens workbook contents.",
          response_format="content_and_artifact")
    def list_spreadsheets() -> tuple:
        """List spreadsheet filenames in the selected root, including nested folders.

        Returns bounded .xlsx/.xls/.xlsm/.csv/.tsv/.ods discovery, not cell contents.
        XLSX previews require the separate workbook tools. Never opens workbooks.
        """
        if attached_file is not None:
            path = resolve_read_path(root, attached_file.name)
            if not path.is_file():
                raise ValueError("Attached file no longer exists")
            files = [dict(path=path.name, format=path.suffix.casefold(),
                          xlsx_preview=path.suffix.casefold() == ".xlsx")] if path.suffix.casefold() in SPREADSHEET_EXTENSIONS else []
            data = dict(ok=True, kind="spreadsheet_listing", root=str(attached_file), files=files,
                        complete=True, scanned_entries=1)
        else:
            data = discover_spreadsheets(root)
        content = f"Scope: {scope_description}\n" + render_listing(data)
        if registered_resources:
            content += "\n\n" + render_resource_inventory(registered_resources)
        return content, data

    return [list_spreadsheets]
