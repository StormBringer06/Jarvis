"""Host-controlled edit proposals, explicit approval, verified replacement and rollback.

No approval/apply operation is exposed as a model tool. Backups and events remain
in the private application database. These controls are not an OS sandbox.
"""
from records import EditReview
import ast
import codecs
import csv
import ctypes
from ctypes import wintypes
from datetime import datetime, timedelta, timezone
import difflib
from hashlib import sha256
import hmac
from io import BytesIO, StringIO
import json
import os
import re
from pathlib import Path
import secrets
import stat
import sqlite3
import tempfile
import tokenize
import tomllib
from uuid import uuid4

from memory import connect, get_project
from project_tools import ALLOWED_EXTENSIONS
from scoped_files import resolve_read_path, resolve_unlinked_path

MAX_BYTES = 100_000
MAX_OPERAND = 8000
MAX_DIFF = 24_000
CREATABLE_TEXT_EXTENSIONS = {".txt", ".md", ".csv"}


def _initialise():
    with connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS edit_proposals (
            id TEXT PRIMARY KEY, project_id INTEGER NOT NULL, session_id TEXT,
            root TEXT NOT NULL, relative_path TEXT NOT NULL, operation TEXT NOT NULL,
            parent_id TEXT, before_data BLOB NOT NULL, after_data BLOB NOT NULL,
            fingerprint TEXT NOT NULL, identity_json TEXT NOT NULL, checks_json TEXT NOT NULL,
            state TEXT NOT NULL, review_hash TEXT, reviewed_fingerprint TEXT,
            created_at TEXT NOT NULL, expires_at TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS edit_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, proposal_id TEXT NOT NULL,
            event TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL)""")
        if "plan_json" not in {row[1] for row in conn.execute("PRAGMA table_info(edit_proposals)")}:
            conn.execute("ALTER TABLE edit_proposals ADD COLUMN plan_json TEXT")
        if "evidence_json" not in {row[1] for row in conn.execute("PRAGMA table_info(edit_proposals)")}:
            conn.execute("ALTER TABLE edit_proposals ADD COLUMN evidence_json TEXT")


def _event(conn, proposal_id, event, detail=""):
    conn.execute("INSERT INTO edit_events (proposal_id,event,detail,created_at) VALUES (?,?,?,?)",
                 (proposal_id, event, detail, datetime.now(timezone.utc).isoformat()))


def _project(project_id):
    project = get_project(project_id)
    if project is None:
        raise ValueError("Select a registered project")
    return resolve_unlinked_path(project["root_path"])


def _snapshot(root, relative_path):
    path = resolve_read_path(root, relative_path)
    workbook = path.suffix.casefold() == ".xlsx"
    if path.suffix.casefold() not in ALLOWED_EXTENSIONS | {".xlsx"} or not path.is_file():
        raise ValueError("Only existing supported text/source files and XLSX workbooks can be edited")
    if not relative_path.isprintable():
        raise ValueError("Use a printable relative filename")
    with path.open("rb") as stream:
        metadata = os.fstat(stream.fileno())
        limit = 2 * 1024 * 1024 if workbook else MAX_BYTES
        data = stream.read(limit + 1)
    if metadata.st_nlink != 1:
        raise ValueError("Hard-linked files are not supported for editing")
    if not metadata.st_mode & stat.S_IWRITE:
        raise ValueError("Read-only files are not supported for editing")
    if len(data) > limit:
        raise ValueError(f"File exceeds the {limit}-byte edit limit")
    if workbook:
        return path, data, metadata
    text = data.decode("utf-8-sig")
    if "\x00" in text:
        raise ValueError("Binary content is unsupported")
    remainder = text.replace("\r\n", "")
    if ("\r\n" in text and ("\r" in remainder or "\n" in remainder)) or ("\r" in remainder and "\n" in remainder):
        raise ValueError("Mixed line endings are unsupported for editing")
    return path, data, metadata


def _checks(path, data, syntax=True):
    if path.suffix.casefold() == ".xlsx":
        from spreadsheet_editing import package
        package(data)
        return ["Bounded XLSX package and metadata XML validation", "Exact reviewed workbook plan/backup bytes",
                "Unrelated workbook content retained; Excel calculation/rendering is not certified"]
    if len(data) > MAX_BYTES or b"\x00" in data:
        raise ValueError("Replacement is too large or contains binary content")
    text = data.decode("utf-8-sig")
    checks = ["UTF-8 decoding"]
    if not syntax:
        return checks + ["Restore original backup bytes; original syntax is not certified"]
    if path.suffix.casefold() == ".py":
        encoding, _ = tokenize.detect_encoding(BytesIO(data).readline)
        if codecs.lookup(encoding).name not in {"utf-8", "utf-8-sig"}:
            raise ValueError("Only UTF-8 Python source is supported")
        ast.parse(data, filename=path.name)
        checks.append("Python syntax (no execution)")
    elif path.suffix.casefold() == ".json":
        json.loads(data)
        checks.append("JSON parsing")
    elif path.suffix.casefold() == ".toml":
        tomllib.loads(data.decode("utf-8"))
        checks.append("TOML parsing")
    elif path.suffix.casefold() == ".csv":
        if text.lstrip().casefold().startswith("sep="):
            raise ValueError("CSV separator directives are unsupported; use comma-separated data")
        rows = list(csv.reader(StringIO(text, newline=""), strict=True))
        if rows and any(len(row) != len(rows[0]) for row in rows):
            raise ValueError("CSV rows must have the same number of columns")
        for row in rows:
            for cell in row:
                value = cell.lstrip()
                if value.startswith(("=", "+", "-", "@")) and not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", value):
                    raise ValueError("CSV formula cells are unsupported; prefix literal text with an apostrophe")
        checks.append("CSV parsing, consistent columns and no spreadsheet formula cells")
    return checks


def _fingerprint(row):
    fields = {key: row[key] for key in ("id", "project_id", "session_id", "root", "relative_path",
              "operation", "parent_id", "identity_json", "checks_json", "created_at", "expires_at")}
    fields.update(before=sha256(row["before_data"]).hexdigest(), after=sha256(row["after_data"]).hexdigest())
    if row.get("plan_json") is not None:
        fields["plan_json"] = row["plan_json"]
    if row.get("evidence_json") is not None:
        fields["evidence_json"] = row["evidence_json"]
    return sha256(json.dumps(fields, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def _display(text):
    return "".join(char if char.isprintable() or char in "\n\t" else
                   f"\\u{ord(char):04x}" for char in text.replace("\r\n", "\n").replace("\r", "\n"))


def _diff(row):
    if Path(row["relative_path"]).suffix.casefold() == ".xlsx":
        if row.get("plan_json"):
            from workbook_changes import review_plan
            heading = "CREATE new XLSX workbook\n" if row["operation"] == "create" else ""
            return heading + review_plan(row["before_data"], row["after_data"], json.loads(row["plan_json"]))
        from spreadsheet_editing import review_change
        return review_change(row["before_data"], row["after_data"])
    before = _display(row["before_data"].decode("utf-8-sig"))
    after = _display(row["after_data"].decode("utf-8-sig"))
    lines = difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile="a/" + row["relative_path"], tofile="b/" + row["relative_path"], lineterm="\n")
    heading = "CREATE new UTF-8 file\n" if row["operation"] == "create" else ""
    return heading + "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines)


def _store(project_id, session_id, relative_path, before, after, metadata, operation="edit", parent_id=None, workbook_plan=None,
           source_observations=None, content_basis=None):
    _initialise()
    root = _project(project_id)
    path = resolve_read_path(root, relative_path)
    if operation == "create":
        if path.exists() or not path.parent.is_dir():
            raise ValueError("New file target already exists or its parent folder is missing")
        metadata = path.parent.stat()
    now = datetime.now(timezone.utc)
    row = dict(id=str(uuid4()), project_id=project_id, session_id=session_id, root=str(root),
        relative_path=path.relative_to(root).as_posix(), operation=operation, parent_id=parent_id,
        before_data=before, after_data=after,
        identity_json=json.dumps([metadata.st_dev, metadata.st_ino, "create"] if operation == "create"
                                 else [metadata.st_dev, metadata.st_ino]),
        checks_json=json.dumps(_checks(path, after, syntax=operation != "rollback")), created_at=now.isoformat(),
        expires_at=(now + timedelta(hours=24)).isoformat(),
        plan_json=json.dumps(workbook_plan, sort_keys=True, ensure_ascii=True) if workbook_plan is not None else None,
        evidence_json=json.dumps(dict(content_basis=content_basis or "unspecified", observations=source_observations),
                                 sort_keys=True, ensure_ascii=True) if source_observations is not None else None)
    if before == after and operation != "create":
        raise ValueError("The proposed change would leave the file unchanged")
    if len(_diff(row)) > MAX_DIFF:
        raise ValueError("Diff exceeds the complete-review limit; split the edit into smaller changes")
    row["fingerprint"] = _fingerprint(row)
    with connect() as conn:
        keys = list(row)
        conn.execute(f"INSERT INTO edit_proposals ({','.join(keys)},state) VALUES ({','.join('?' for _ in keys)},'pending')",
                     tuple(row[key] for key in keys))
        _event(conn, row["id"], "proposed", row["fingerprint"])
    return row["id"]


def propose_edit(project_id, relative_path, old_text, new_text, session_id=None):
    if not old_text or len(old_text) > MAX_OPERAND or len(new_text) > MAX_OPERAND:
        raise ValueError("Use a non-empty exact match and edit operands of at most 8000 characters")
    root = _project(project_id)
    _, before, metadata = _snapshot(root, relative_path)
    text = before.decode("utf-8-sig")
    newline = "\r\n" if "\r\n" in text and "\n" not in text.replace("\r\n", "") else "\r" if "\r" in text and "\n" not in text else "\n"
    def normalise(value):
        return value.replace("\r\n", "\n").replace("\r", "\n").replace("\n", newline)
    old_text, new_text = normalise(old_text), normalise(new_text)
    first = text.find(old_text)
    if first < 0 or text.find(old_text, first + 1) != -1:
        raise ValueError("The old text must match exactly once; include more surrounding context")
    after = (b"\xef\xbb\xbf" if before.startswith(b"\xef\xbb\xbf") else b"") + text.replace(old_text, new_text, 1).encode("utf-8")
    return _store(project_id, session_id, relative_path, before, after, metadata)


def propose_file_creation(project_id, relative_path, content, session_id=None, *, source_observations=None, content_basis=None):
    """Prepare a complete new text artefact without creating or overwriting a file."""
    if not relative_path.isprintable():
        raise ValueError("Use a printable relative filename")
    root = _project(project_id)
    path = resolve_read_path(root, relative_path)
    if path.suffix.casefold() not in CREATABLE_TEXT_EXTENSIONS:
        raise ValueError("New text files must use .txt, .md or .csv")
    after = content.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    return _store(project_id, session_id, relative_path, b"", after, None, operation="create",
                  source_observations=source_observations, content_basis=content_basis)


def _load(proposal_id, project_id, session_id, conn):
    conn.row_factory = sqlite3.Row
    found = conn.execute("SELECT * FROM edit_proposals WHERE id=?", (proposal_id,)).fetchone()
    if found is None:
        raise ValueError("Unknown edit proposal")
    row = dict(found)
    if row["project_id"] != project_id or row["session_id"] != session_id:
        raise ValueError("Proposal belongs to another project or chat session")
    if str(_project(project_id)).casefold() != row["root"].casefold():
        raise ValueError("Project root changed; create a new proposal")
    if not hmac.compare_digest(_fingerprint(row), row["fingerprint"]):
        raise ValueError("Proposal contents or backup changed; approval refused")
    return row


def _pending(row):
    if row["state"] != "pending":
        raise ValueError(f"Proposal is {row['state']}; it cannot be approved again")
    if datetime.now(timezone.utc) >= datetime.fromisoformat(row["expires_at"]):
        raise ValueError("Proposal expired; create a fresh proposal")


def _unchanged(row):
    if row["operation"] == "create":
        path = resolve_read_path(Path(row["root"]), row["relative_path"])
        if path.exists() or not path.parent.is_dir():
            raise ValueError("New file target or its parent folder changed; no write was made")
        metadata = path.parent.stat()
        if [metadata.st_dev, metadata.st_ino, "create"] != json.loads(row["identity_json"]):
            raise ValueError("New file parent folder changed; no write was made")
        return path, metadata
    path, data, metadata = _snapshot(Path(row["root"]), row["relative_path"])
    if (data != row["before_data"] or [metadata.st_dev, metadata.st_ino] != json.loads(row["identity_json"])):
        raise ValueError("File changed since the proposal; no write was made")
    return path, metadata


def inspect_proposal(proposal_id, project_id, session_id=None):
    """Host-only candidate inspection; never mint a human approval token."""
    _initialise()
    with connect() as conn:
        row = _load(proposal_id, project_id, session_id, conn)
        _pending(row)
        _unchanged(row)
    return row


def withhold_proposal(proposal_id, project_id, session_id=None):
    """Retire an unsuitable candidate without recording a human rejection."""
    _initialise()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _load(proposal_id, project_id, session_id, conn)
        _pending(row)
        conn.execute("UPDATE edit_proposals SET state='withheld',review_hash=NULL,reviewed_fingerprint=NULL WHERE id=?", (proposal_id,))
        _event(conn, proposal_id, "withheld", "Pre-approval requirement review did not pass")


def create_review(proposal_id, project_id, session_id=None):
    _initialise()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _load(proposal_id, project_id, session_id, conn)
        _pending(row)
        _unchanged(row)
        token = secrets.token_hex(16)
        conn.execute("UPDATE edit_proposals SET review_hash=?,reviewed_fingerprint=? WHERE id=?",
                     (sha256(token.encode()).hexdigest(), row["fingerprint"], proposal_id))
        _event(conn, proposal_id, "reviewed", row["fingerprint"])
    format_data = row["after_data"] if row["operation"] == "create" else row["before_data"]
    newline = "CRLF" if b"\r\n" in format_data else "CR" if b"\r" in format_data else "LF"
    format_note = ("Format: XLSX (OOXML); review all cell, table and calculation changes below.\n" if Path(row["relative_path"]).suffix.casefold() == ".xlsx" else
                   f"Encoding: UTF-8{' with BOM' if format_data.startswith(bytes.fromhex('efbbbf')) else ''}; {'new' if row['operation'] == 'create' else 'original'} line endings: {newline}\n")
    evidence_note = ""
    if row.get("evidence_json") is not None:
        from evidence import render_source_review
        evidence = json.loads(row["evidence_json"])
        evidence_note = f"Declared content basis: {evidence['content_basis'].replace('_', ' ')} (model declaration, not independently verified)\n"
        evidence_note += ("Declared source observations (snapshots, not verified factual support):\n"
                         + _display(render_source_review(evidence["observations"])) + "\n"
                         if evidence["observations"] else
                         "No tool-source references declared. Factual support has not been verified.\n")
    text = (f"Proposal: {proposal_id}\nOperation: {row['operation']}\nTarget: {_display(row['root'])} / {row['relative_path']}\n"
            + format_note +
            f"Before SHA-256: {sha256(row['before_data']).hexdigest()}\nAfter SHA-256: {sha256(row['after_data']).hexdigest()}\n"
            f"Checks: {', '.join(json.loads(row['checks_json']))}\nExpires: {row['expires_at']}\n\n"
            + evidence_note + _diff(row) + "\nNo file has been changed. "
            "Approval authorises only this exact diff. No runtime tests have been executed.")

    return EditReview(proposal_id=proposal_id, project_id=project_id, session_id=session_id,
        root=row["root"], relative_path=row["relative_path"], operation=row["operation"],
        before_sha256=sha256(row["before_data"]).hexdigest(), after_sha256=sha256(row["after_data"]).hexdigest(),
        checks=tuple(json.loads(row["checks_json"])), expires_at=row["expires_at"], text=text, token=token)


def review_edit(proposal_id, project_id, session_id=None):
    """Compatibility renderer for explicit human CLI review."""
    return create_review(proposal_id, project_id, session_id).as_cli_text()


def _replace_file(temporary, target):
    if os.name == "nt":
        # ReplaceFile preserves the destination's ACLs/attributes; do not fall back
        # to a move which can silently replace a restricted ACL with inherited one.
        replace = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
        replace.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                            wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID]
        replace.restype = wintypes.BOOL
        if not replace(str(target), str(temporary), None, 0, None, None):
            raise ctypes.WinError(ctypes.get_last_error())
    else:
        os.replace(temporary, target)


def _create_file(temporary, target):
    if os.name == "nt":
        os.rename(temporary, target)
    else:
        os.link(temporary, target)
        temporary.unlink()


def approve_edit(proposal_id, token, project_id, session_id=None):
    _initialise()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _load(proposal_id, project_id, session_id, conn)
        _pending(row)
        if (not row["review_hash"] or row["reviewed_fingerprint"] != row["fingerprint"]
                or not hmac.compare_digest(sha256(token.encode()).hexdigest(), row["review_hash"])):
            raise ValueError("Review the exact proposal and supply its current approval token")
        path, metadata = _unchanged(row)
        _checks(path, row["after_data"], syntax=row["operation"] != "rollback")
        conn.execute("UPDATE edit_proposals SET state='applying',review_hash=NULL WHERE id=?", (proposal_id,))
        _event(conn, proposal_id, "apply_started", row["fingerprint"])
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".jarvis-edit-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(row["after_data"])
            stream.flush()
            os.fsync(stream.fileno())
        if row["operation"] != "create":
            os.chmod(temporary, stat.S_IMODE(metadata.st_mode))
            if os.name != "nt":
                os.chown(temporary, metadata.st_uid, metadata.st_gid)
        _unchanged(row)  # Recheck path, identity and bytes immediately before replacement.
        if row["operation"] == "create":
            _create_file(temporary, path)
        else:
            _replace_file(temporary, path)
        _, actual, _ = _snapshot(Path(row["root"]), row["relative_path"])
        if actual != row["after_data"]:
            raise ValueError("Post-write verification failed; inspect the file before further action")
    except BaseException:
        with connect() as conn:
            conn.execute("UPDATE edit_proposals SET state='needs_attention' WHERE id=?", (proposal_id,))
            _event(conn, proposal_id, "write_interrupted_or_failed", "Backup retained; use edit status to reconcile")
        raise
    finally:
        if temporary is not None and temporary.parent == path.parent and temporary.name.startswith(".jarvis-edit-"):
            temporary.unlink(missing_ok=True)
    return edit_status(proposal_id, project_id, session_id)


def edit_status(proposal_id, project_id, session_id=None):
    _initialise()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _load(proposal_id, project_id, session_id, conn)
        if row["state"] in {"applying", "needs_attention"}:
            if row["operation"] == "create":
                path = resolve_read_path(Path(row["root"]), row["relative_path"])
                if path.exists():
                    _, actual, _ = _snapshot(Path(row["root"]), row["relative_path"])
                    state = "applied" if actual == row["after_data"] else "needs_attention"
                else:
                    state = "failed"
            else:
                _, actual, _ = _snapshot(Path(row["root"]), row["relative_path"])
                state = "applied" if actual == row["after_data"] else "failed" if actual == row["before_data"] else "needs_attention"
            conn.execute("UPDATE edit_proposals SET state=? WHERE id=?", (state, proposal_id))
            _event(conn, proposal_id, "reconciled", state)
            if state == "applied" and row["operation"] == "rollback":
                conn.execute("UPDATE edit_proposals SET state='rolled_back' WHERE id=?", (row["parent_id"],))
            row["state"] = state
    details = {}
    if Path(row["relative_path"]).suffix.casefold() == ".xlsx" and row["operation"] in {"edit", "create"}:
        if row.get("plan_json"):
            from workbook_changes import plan_request, build_changes
            plan = json.loads(row["plan_json"])
            request = plan_request(plan)
            _, summary = build_changes(row["before_data"], request)
            details = dict(worksheet=summary["sheet"], new_worksheet=summary["create_sheet"],
                           table=summary["table"]["name"] if summary["table"] else "none",
                           cell_range=summary["table"]["range"] if summary["table"] else ", ".join(item["cell"] for item in summary["cells"]),
                           recalculated=False)
        else:
            from spreadsheet_editing import build_example_table
            _, plan = build_example_table(row["before_data"])
            details = dict(worksheet=plan["sheet"], table=plan["table"], cell_range=plan["range"], new_worksheet=True)
    return dict(proposal_id=proposal_id, state=row["state"], path=row["relative_path"], **details,
                operation=row["operation"], before_sha256=sha256(row["before_data"]).hexdigest(),
                after_sha256=sha256(row["after_data"]).hexdigest())


def propose_rollback(proposal_id, project_id, session_id=None):
    edit_status(proposal_id, project_id, session_id)
    with connect() as conn:
        row = _load(proposal_id, project_id, session_id, conn)
    if row["state"] != "applied" or row["operation"] != "edit":
        raise ValueError("Rollback requires an applied original edit")
    _, before, metadata = _snapshot(Path(row["root"]), row["relative_path"])
    if before != row["after_data"]:
        raise ValueError("File changed after the edit; rollback would overwrite newer content")
    return _store(project_id, session_id, row["relative_path"], before, row["before_data"], metadata,
                  operation="rollback", parent_id=proposal_id,
                  workbook_plan={"reverse_of": json.loads(row["plan_json"])} if row.get("plan_json") else None)


def reject_edit(proposal_id, project_id, session_id=None):
    _initialise()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _load(proposal_id, project_id, session_id, conn)
        _pending(row)
        conn.execute("UPDATE edit_proposals SET state='rejected',review_hash=NULL WHERE id=?", (proposal_id,))
        _event(conn, proposal_id, "rejected")
    return dict(proposal_id=proposal_id, state="rejected")
