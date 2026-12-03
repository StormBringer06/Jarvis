from file_arguments import RelativePath, StartLine, EndLine, file_argument_error

import os
from pathlib import Path
from langchain_core.tools import tool
from source_inspection import python_evidence
from scoped_files import IGNORED_DIRS, resolve_read_path, resolve_unlinked_path
from resource_inventory import render_resource_inventory
from hashlib import sha256

ALLOWED_EXTENSIONS = {
    ".py", ".js", ".jsx", ".ts", ".tsx",
    ".json", ".md", ".txt", ".toml",
    ".yaml", ".yml", ".html", ".css",
    ".sql", ".csv"
}


MAX_FILE_BYTES = 100_000
MAX_OUTPUT_CHARS = 2400
MAX_SCAN_FILES = 2000


def create_project_tools(project_root: str, *, tool_prefix: str = "", single_file: bool = False,
                         registered_resources=()):
    """Create read-only tools restricted to one project or attached resource."""

    scope_label = Path(project_root).name
    root = resolve_unlinked_path(project_root)
    attached_file = None
    if single_file:
        if not root.is_file():
            raise ValueError("Invalid attached file")
        attached_file = root
        root = root.parent

    if not root.is_dir():
        raise ValueError("Invalid project directory")

    def safe_path(relative_path: RelativePath) -> Path:
        path = resolve_read_path(root, relative_path)
        if attached_file is not None and path != attached_file:
            raise ValueError("The attached file scope does not include that path")
        return path

    def relative_name(path: Path) -> str:
        return path.name if attached_file is not None else path.relative_to(root).as_posix()

    def tool_name(name: str) -> str:
        return f"{tool_prefix}_{name}" if tool_prefix else name

    scope_description = (f"the attached resource {scope_label!r}" if tool_prefix
                         else "the active project's main folder only, excluding separately attached resources")

    def readable_paths():
        if attached_file is not None:
            try:
                path = safe_path(attached_file.name)
                if path.is_file() and path.suffix.casefold() in ALLOWED_EXTENSIONS:
                    yield attached_file.name, path
            except (ValueError, OSError):
                return
            return
        scanned = 0
        for directory_count, (directory, dirs, files) in enumerate(os.walk(root, followlinks=False)):
            if directory_count >= MAX_SCAN_FILES:
                return
            dirs[:] = sorted(d for d in dirs if not d.startswith(".")
                             and d.casefold() not in IGNORED_DIRS
                             and not (Path(directory) / d).is_symlink()
                             and not (Path(directory) / d).is_junction())
            for name in sorted(files):
                scanned += 1
                if scanned > MAX_SCAN_FILES:
                    return
                relative = (Path(directory) / name).relative_to(root).as_posix()
                try:
                    path = safe_path(relative)
                    if path.is_file() and path.suffix.casefold() in ALLOWED_EXTENSIONS:
                        yield relative, path
                except (ValueError, OSError):
                    continue

    @tool(tool_name("list_project_files"),
          description=f"List bounded readable source files in {scope_description}.",
          response_format="content_and_artifact")
    def list_project_files() -> tuple:
        """List readable source files in the active project or attached resource."""
        files = []

        for relative, path in readable_paths():
            try:
                resolved = safe_path(relative)
                if resolved.is_file() and not any(part in IGNORED_DIRS for part in relative.split("/")):
                    files.append(relative)
            except (ValueError, OSError):
                continue

            if len(files) >= 200 or sum(len(f) + 1 for f in files) >= MAX_OUTPUT_CHARS:
                break

        content = "\n".join(files) or "No readable files found in this scope."
        if registered_resources:
            content += "\n\n" + render_resource_inventory(registered_resources)
        return content, {
            "ok": True, "kind": "file_listing", "files": files, "complete": False}

    @tool(tool_name("inspect_python_file"),
          description=f"Inspect Python structure in {scope_description} by parsing a bounded full file without executing it.",
          response_format="content_and_artifact")
    def inspect_python_file(relative_path: RelativePath, query: str) -> tuple:
        """Inspect Python structure relevant to a question, including bottom-of-file code.

        Parses the whole file without running it. Returns selected static facts
        with exact source lines, not full bodies or runtime verification.
        """
        try:
            path = safe_path(relative_path)
            if path.suffix.casefold() != ".py":
                raise ValueError("Only Python files support structural inspection")
            if len(query) > 2000:
                raise ValueError("Inspection query too long")
            with path.open("rb") as stream:
                raw = stream.read(MAX_FILE_BYTES + 1)
            if len(raw) > MAX_FILE_BYTES:
                raise ValueError("File too large")
            text = raw.decode("utf-8-sig")
            content, lines = python_evidence(text, query)
            relative = relative_name(path)
            artifact = dict(ok=True, path=relative, kind="python_structure", lines=lines,
                            total_lines=len(text.splitlines()), complete=False,
                            source_sha256=sha256(raw).hexdigest())
            return (f"{relative} - selected static facts from full-file parsing; "
                    "not full bodies or runtime verification:\n" + (content or "No function/graph facts found."), artifact)
        except (ValueError, OSError, UnicodeError, SyntaxError, RecursionError) as exc:
            return file_argument_error(relative_path, project_root, exc)

    @tool(tool_name("read_project_file"),
          description=f"Read supported source or text lines from {scope_description}; at most 120 lines and 2400 output characters.",
          response_format="content_and_artifact")
    def read_project_file(relative_path: RelativePath, start_line: StartLine = 1,
                          end_line: EndLine = 80) -> tuple:
        """Read a source line range, 1-based, up to 120 lines and 2400 chars.

        Output states actual coverage; request subsequent ranges if partial.
        """
        try:
            if start_line < 1 or end_line < start_line or end_line - start_line >= 120:
                raise ValueError("Use a range of 1 to 120 lines")
            path = safe_path(relative_path)

            if path.suffix.casefold() not in ALLOWED_EXTENSIONS:
                raise ValueError("Unsupported file type")

            if not path.is_file():
                return file_argument_error(relative_path, project_root, "File not found", code="not_found")

            with path.open("rb") as stream:
                raw = stream.read(MAX_FILE_BYTES + 1)
            if len(raw) > MAX_FILE_BYTES:
                raise ValueError("File too large")
            text = raw.decode("utf-8-sig")
            if "\x00" in text:
                raise ValueError("Binary content")
            lines = text.splitlines()
            if lines and start_line > len(lines):
                raise ValueError("Start line beyond end of file")
            output, size = [], 0
            for number in range(start_line, min(end_line, len(lines)) + 1):
                line = f"{number}: {lines[number - 1]}"
                if size + len(line) + 1 > MAX_OUTPUT_CHARS:
                    break
                output.append(line)
                size += len(line) + 1
            if lines and not output:
                raise ValueError("Line exceeds output limit")
            last = start_line + len(output) - 1
            relative = relative_name(path)
            complete = not lines or (start_line == 1 and last == len(lines))
            artifact = dict(ok=True, kind="text_range", path=relative, start_line=start_line,
                            end_line=last, total_lines=len(lines), complete=complete,
                            source_sha256=sha256(raw).hexdigest())
            header = (f"{relative}: lines {start_line}-{last} of {len(lines)} "
                      f"({'complete' if complete else 'partial; more lines available'})")
            return header + "\n" + "\n".join(output), artifact

        except (ValueError, OSError, UnicodeError) as exc:
            return file_argument_error(relative_path, project_root, exc)

    @tool(tool_name("search_project_files"),
          description=f"Search readable source and text files in {scope_description} for an exact text fragment.",
          response_format="content_and_artifact")
    def search_project_files(query: str) -> tuple:
        """Search readable project files for an exact text fragment."""
        if not query or len(query) > 200:
            return "Error: invalid search query", {"ok": False}

        matches = []

        for relative, path in readable_paths():
            if any(part in IGNORED_DIRS for part in relative.split("/")):
                continue

            if not path.is_file():
                continue

            if path.suffix.casefold() not in ALLOWED_EXTENSIONS:
                continue

            try:
                resolved = safe_path(relative)

                if resolved.stat().st_size > MAX_FILE_BYTES:
                    continue

                with resolved.open("rb") as stream:
                    raw = stream.read(MAX_FILE_BYTES + 1)
                if len(raw) > MAX_FILE_BYTES or b"\x00" in raw:
                    continue
                lines = raw.decode("utf-8-sig").splitlines()

                for number, line in enumerate(lines, 1):
                    if query.lower() in line.lower():
                        matches.append(
                            f"{relative}:"
                            f"{number}: {line[:200]}"
                        )

                    if len(matches) >= 20 or sum(len(m) + 1 for m in matches) >= MAX_OUTPUT_CHARS:
                        break

            except (ValueError, OSError, UnicodeError):
                continue

            if len(matches) >= 20 or sum(len(m) + 1 for m in matches) >= MAX_OUTPUT_CHARS:
                break

        return "\n".join(matches) or "No matches found", {
            "ok": True, "kind": "file_search", "matches": matches, "complete": False}

    return [
        list_project_files,
        read_project_file,
        inspect_python_file,
        search_project_files
    ]
