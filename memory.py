
import sqlite3
import json
from dataclasses import asdict
from contextlib import contextmanager
from pathlib import Path
import re
from datetime import datetime, timezone
from uuid import uuid4
from scoped_files import resolve_read_path, resolve_unlinked_path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_PROJECTS_DIR = BASE_DIR / "projects"
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

DB_PATH = DATA_DIR / "jarvis.db"


@contextmanager
def connect():
    connection = sqlite3.connect(DB_PATH)
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def init_database():
    with connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                description TEXT NOT NULL,
                root_path TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS project_resources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL,
                path TEXT NOT NULL,
                kind TEXT NOT NULL CHECK(kind IN ('file', 'folder')),
                added_at TEXT NOT NULL,
                FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
                UNIQUE(project_id, path)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS task_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER,
                task TEXT NOT NULL,
                result TEXT NOT NULL,
                approved INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(project_id)
                    REFERENCES projects(id)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS task_runs (
                id TEXT PRIMARY KEY,
                project_id INTEGER,
                task TEXT NOT NULL,
                capability TEXT NOT NULL,
                status TEXT NOT NULL,
                verification TEXT NOT NULL,
                result TEXT NOT NULL,
                model_calls INTEGER NOT NULL,
                tool_calls INTEGER NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tool_events (
                run_id TEXT NOT NULL,
                sequence INTEGER NOT NULL,
                receipt_json TEXT NOT NULL,
                PRIMARY KEY (run_id, sequence),
                FOREIGN KEY (run_id) REFERENCES task_runs(id)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS model_events (
                run_id TEXT NOT NULL,
                sequence INTEGER NOT NULL,
                event_json TEXT NOT NULL,
                PRIMARY KEY (run_id, sequence),
                FOREIGN KEY (run_id) REFERENCES task_runs(id)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS chat_sessions (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                selection_mode TEXT NOT NULL CHECK(selection_mode IN ('auto', 'project', 'general')),
                project_id INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("""CREATE TABLE IF NOT EXISTS ui_permissions (
            job_id TEXT, session_id TEXT, request_id TEXT, effect TEXT,
            scope TEXT, decision TEXT, created_at TEXT)""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS session_turns (
                session_id TEXT NOT NULL,
                sequence INTEGER NOT NULL,
                project_id INTEGER,
                run_id TEXT NOT NULL UNIQUE,
                PRIMARY KEY (session_id, sequence),
                FOREIGN KEY (session_id) REFERENCES chat_sessions(id),
                FOREIGN KEY (run_id) REFERENCES task_runs(id)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS session_scope ON session_turns(session_id, project_id, sequence)")
        conn.execute("""CREATE TABLE IF NOT EXISTS task_plans (
            run_id TEXT PRIMARY KEY, plan_json TEXT NOT NULL,
            FOREIGN KEY (run_id) REFERENCES task_runs(id))""")


def register_project(name, description, root_path):
    name = name.strip()
    if not name or len(name) > 80 or not name.isprintable():
        raise ValueError("Use a printable project name of 1 to 80 characters")
    selected_root = Path(root_path).expanduser()
    if not selected_root.is_absolute() or not selected_root.exists():
        raise ValueError(f"Project directory does not exist: {selected_root}")
    root = resolve_unlinked_path(selected_root)

    if not root.is_dir():
        raise ValueError(
            f"Project directory does not exist: {root}"
        )

    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if any(row[0].casefold() == name.casefold() for row in conn.execute("SELECT name FROM projects")):
            raise ValueError("A project with that name already exists")
        cursor = conn.execute("""
            INSERT INTO projects
                (name, description, root_path, created_at)
            VALUES (?, ?, ?, ?)
        """, (
            name,
            description,
            str(root),
            datetime.now(timezone.utc).isoformat()
        ))
        return cursor.lastrowid


def validate_project_name(name):
    name = name.strip()
    reserved = {"con", "prn", "aux", "nul"} | {
        f"{prefix}{number}" for prefix in ("com", "lpt") for number in range(1, 10)
    }
    if (not name or len(name) > 80 or name in {".", ".."}
            or name.rstrip(" .") != name
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            or name.split(".", 1)[0].casefold() in reserved):
        raise ValueError("Use a valid Windows folder name of 1 to 80 characters")
    return name


def project_parent_path(parent_path=None):
    """Resolve an explicit parent or the private, application-local default."""
    if parent_path:
        parent = resolve_unlinked_path(parent_path)
    else:
        parent = resolve_unlinked_path(DEFAULT_PROJECTS_DIR.parent) / DEFAULT_PROJECTS_DIR.name
        if parent.exists():
            parent = resolve_unlinked_path(parent)
    if (parent.exists() and not parent.is_dir()) or parent == Path(parent.anchor):
        raise ValueError("Choose an existing parent folder, not a drive root")
    return parent


def create_project_folder(name, description, parent_path=None):
    name = validate_project_name(name)
    parent = project_parent_path(parent_path)
    if not parent_path:
        parent.mkdir(exist_ok=True)
    parent = resolve_unlinked_path(parent)
    root = parent / name
    root.mkdir()
    try:
        project_id = register_project(name, description, root)
    except (ValueError, sqlite3.Error, OSError):
        root.rmdir()
        raise
    return get_project(project_id)


def _validate_project_resource(path, project_root):
    from project_tools import ALLOWED_EXTENSIONS

    selected = Path(path).expanduser()
    if not selected.is_absolute() or not selected.exists():
        raise ValueError("Choose an existing file or folder")
    resolved = resolve_unlinked_path(selected)
    if not resolved.is_file() and not resolved.is_dir():
        raise ValueError("Choose a regular file or folder")
    anchor = Path(resolved.anchor)
    checked = resolve_read_path(anchor, resolved.relative_to(anchor).as_posix())
    if checked != resolved:
        raise ValueError("Selected path changed while it was being checked")
    if resolved.is_file() and resolved.suffix.casefold() not in ALLOWED_EXTENSIONS | {".xlsx"}:
        raise ValueError("Choose a supported source, text or XLSX file")
    project_root = resolve_unlinked_path(project_root)
    if resolved == project_root or project_root.is_relative_to(resolved):
        raise ValueError("A resource folder cannot include the project's main folder")
    if resolved.is_dir() and resolved.is_relative_to(project_root):
        raise ValueError("That folder is already inside the project's main folder")
    return resolved, "file" if resolved.is_file() else "folder"


def add_project_resources(project_id, paths):
    project = get_project(project_id)
    if project is None:
        raise ValueError("Unknown project")
    existing = list_project_resources(project_id)
    known = [Path(resource["path"]) for resource in existing]
    prepared = []
    for path in paths:
        resolved, kind = _validate_project_resource(path, project["root_path"])
        # An explicit file selection is useful context even when a registered
        # folder already covers it. Deduplicating access must not erase that choice.
        if any(resolved == item or (kind == "folder" and item.is_dir() and resolved.is_relative_to(item))
               for item in known + [item[0] for item in prepared]):
            continue
        if any(kind == "folder" and item.is_dir() and item.is_relative_to(resolved)
               for item in known + [item[0] for item in prepared]):
            raise ValueError("A selected folder overlaps an existing attached folder")
        prepared.append((resolved, kind))
    with connect() as conn:
        conn.executemany("""INSERT OR IGNORE INTO project_resources
            (project_id, path, kind, added_at) VALUES (?, ?, ?, ?)""",
            [(project_id, str(path), kind, datetime.now(timezone.utc).isoformat())
             for path, kind in prepared])
    return list_project_resources(project_id)


def list_project_resources(project_id):
    init_database()
    with connect() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""SELECT id, project_id, path, kind, added_at
            FROM project_resources WHERE project_id=? ORDER BY id""", (project_id,)).fetchall()
    return [dict(row) for row in rows]


def remove_project_resource(project_id, resource_id):
    with connect() as conn:
        cursor = conn.execute("DELETE FROM project_resources WHERE id=? AND project_id=?",
                              (resource_id, project_id))
        if cursor.rowcount != 1:
            raise ValueError("Unknown project resource")


def list_projects():
    with connect() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT id, name, description, root_path, summary
            FROM projects
            ORDER BY name
        """).fetchall()

    return [dict(row) for row in rows]


def get_project(project_id):
    with connect() as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("""
            SELECT * FROM projects WHERE id = ?
        """, (project_id,)).fetchone()

    return dict(row) if row else None


def delete_project(project_id):
    if type(project_id) is not int or project_id < 1:
        raise ValueError("Choose a valid project")
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone() is None:
            raise ValueError("Unknown project")
        conn.execute("DELETE FROM project_resources WHERE project_id=?", (project_id,))
        conn.execute("""UPDATE chat_sessions SET selection_mode='auto', project_id=NULL, updated_at=?
            WHERE project_id=?""", (now, project_id))
        conn.execute("DELETE FROM settings WHERE key='active_project' AND value=?", (str(project_id),))
        conn.execute("DELETE FROM projects WHERE id=?", (project_id,))


def set_active_project(project_id):
    if get_project(project_id) is None:
        raise ValueError("Unknown project")

    with connect() as conn:
        conn.execute("""
            INSERT INTO settings (key, value)
            VALUES ('active_project', ?)
            ON CONFLICT(key)
            DO UPDATE SET value = excluded.value
        """, (str(project_id),))


def get_active_project():
    with connect() as conn:
        row = conn.execute("""
            SELECT value FROM settings
            WHERE key = 'active_project'
        """).fetchone()

    return get_project(int(row[0])) if row else None


def save_task(project_id, task, result, approved):
    with connect() as conn:
        conn.execute("""
            INSERT INTO task_history
                (project_id, task, result,
                 approved, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (
            project_id,
            task,
            result,
            int(approved),
            datetime.now(timezone.utc).isoformat()
        ))


def get_recent_tasks(project_id, limit=5):
    with connect() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT task, result, approved, created_at
            FROM task_history
            WHERE project_id = ? AND approved = 1
            ORDER BY id DESC
            LIMIT ?
        """, (project_id, limit)).fetchall()

    return [dict(row) for row in rows]


def save_run(project_id, task, result):
    """Audit log only. Model answers are not automatically promoted to durable knowledge."""
    with connect() as conn:
        _insert_run(conn, project_id, task, result)


def _insert_run(conn, project_id, task, result):
    conn.execute("""
            INSERT INTO task_runs
                (id, project_id, task, capability, status, verification, result,
                 model_calls, tool_calls, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (result.run_id, project_id, task, result.capability, result.status,
              result.verification, result.text, result.model_calls, result.tool_calls,
              datetime.now(timezone.utc).isoformat()))
    conn.executemany("INSERT INTO tool_events (run_id, sequence, receipt_json) VALUES (?, ?, ?)",
                         [(result.run_id, index, json.dumps(asdict(receipt)))
                          for index, receipt in enumerate(result.receipts)])
    conn.executemany("INSERT INTO model_events (run_id, sequence, event_json) VALUES (?, ?, ?)",
                     [(result.run_id, index, json.dumps(asdict(event)))
                      for index, event in enumerate(result.diagnostics)])
    if result.plan:
        conn.execute("INSERT INTO task_plans (run_id, plan_json) VALUES (?, ?)",
                     (result.run_id, json.dumps(result.plan)))


def session_task_plans(session_id):
    """Chat-scoped plan audit views, reconciled only with actual host edit states."""
    with connect() as conn:
        rows = conn.execute("""SELECT p.run_id, p.plan_json, t.project_id FROM task_plans p
            JOIN session_turns t ON t.run_id=p.run_id WHERE t.session_id=?""", (session_id,)).fetchall()
        has_edits = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='edit_proposals'").fetchone()
        result = {}
        for run_id, payload, project_id in rows:
            plan = json.loads(payload)
            receipt_rows = conn.execute("SELECT receipt_json FROM tool_events WHERE run_id=?", (run_id,)).fetchall()
            proposal_ids = {receipt["call_id"]: receipt["artifact"]["proposal_id"] for row in receipt_rows
                for receipt in [json.loads(row[0])] if receipt["status"] == "succeeded"
                and receipt.get("artifact", {}).get("kind") == "edit_proposal"}
            for goal in plan.get("goals", []):
                if goal["status"] != "awaiting_approval" or not has_edits:
                    continue
                identifiers = {proposal_ids[identifier] for node in plan.get("nodes", []) if goal["id"] in node.get("goal_ids", node.get("produces", []))
                               for identifier in node.get("goal_receipts", {}).get(goal["id"],
                                   [] if "goal_receipts" in node else node["receipt_ids"]) if identifier in proposal_ids}
                states = [row[0] if row else "missing" for identifier in identifiers for row in [conn.execute(
                    "SELECT state FROM edit_proposals WHERE id=? AND session_id IS ? AND project_id IS ?",
                    (identifier, session_id, plan.get("project_id", project_id))).fetchone()]]
                if states and all(state == "applied" for state in states):
                    goal["status"] = "written_unverified"
                elif "rejected" in states:
                    goal["status"] = "declined"
            goals = plan.get("goals", [])
            if goals and plan.get("status") in {"awaiting_approval", "finished_unverified"} and all(goal["status"] in {"satisfied_unverified", "written_unverified"} for goal in goals):
                plan["status"] = "finished_unverified"
            elif any(goal["status"] == "declined" for goal in goals):
                plan["status"] = "declined"
            result[run_id] = plan
        return result


def session_model_events(session_id):
    """Operational diagnostics belonging only to this chat, in turn/call order."""
    with connect() as conn:
        rows = conn.execute("""SELECT e.run_id, e.sequence, e.event_json FROM model_events e
            JOIN session_turns t ON t.run_id=e.run_id WHERE t.session_id=?
            ORDER BY t.sequence, e.sequence""", (session_id,)).fetchall()
    return [dict(run_id=row[0], sequence=row[1], **json.loads(row[2])) for row in rows]


def create_session(title="Chat session", mode="auto", project_id=None):
    _validate_selection(mode, project_id)
    session_id, now = str(uuid4()), datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute("INSERT INTO chat_sessions VALUES (?, ?, ?, ?, ?, ?)",
                     (session_id, title.strip()[:80] or "Chat session", mode, project_id, now, now))
    return session_id


def get_session(session_id):
    with connect() as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM chat_sessions WHERE id = ?", (session_id,)).fetchone()
    return dict(row) if row else None


def list_sessions(limit=20):
    with connect() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""SELECT s.*, p.name AS project_name FROM chat_sessions s
            LEFT JOIN projects p ON p.id = s.project_id ORDER BY s.updated_at DESC LIMIT ?""", (limit,)).fetchall()
    return [dict(row) for row in rows]


def delete_session(session_id):
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM chat_sessions WHERE id=?", (session_id,)).fetchone() is None:
            raise ValueError("Unknown chat")
        run_ids = [row[0] for row in conn.execute(
            "SELECT run_id FROM session_turns WHERE session_id=?", (session_id,))]
        if run_ids:
            conn.executemany("DELETE FROM task_plans WHERE run_id=?", [(run_id,) for run_id in run_ids])
            conn.executemany("DELETE FROM model_events WHERE run_id=?", [(run_id,) for run_id in run_ids])
            conn.executemany("DELETE FROM tool_events WHERE run_id=?", [(run_id,) for run_id in run_ids])
        conn.execute("DELETE FROM session_turns WHERE session_id=?", (session_id,))
        if run_ids:
            conn.executemany("DELETE FROM task_runs WHERE id=?", [(run_id,) for run_id in run_ids])
        conn.execute("DELETE FROM ui_permissions WHERE session_id=?", (session_id,))
        conn.execute("DELETE FROM chat_sessions WHERE id=?", (session_id,))


def _validate_selection(mode, project_id):
    if mode not in {"auto", "project", "general"}:
        raise ValueError("Unknown project selection mode")
    if mode == "project":
        if project_id is None or get_project(project_id) is None:
            raise ValueError("Select a registered project")
    elif project_id is not None:
        raise ValueError("Only explicit project mode can retain a selected project")


def select_session_project(session_id, mode, project_id=None):
    _validate_selection(mode, project_id)
    with connect() as conn:
        cursor = conn.execute("UPDATE chat_sessions SET selection_mode=?, project_id=?, updated_at=? WHERE id=?",
                              (mode, project_id, datetime.now(timezone.utc).isoformat(), session_id))
        if cursor.rowcount != 1:
            raise ValueError("Unknown session")


def save_session_turn(session_id, project_id, task, result):
    """Commit the run, receipts and turn link atomically; permissions are never stored."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM chat_sessions WHERE id=?", (session_id,)).fetchone() is None:
            raise ValueError("Unknown session")
        sequence = conn.execute("SELECT COALESCE(MAX(sequence), 0)+1 FROM session_turns WHERE session_id=?",
                                (session_id,)).fetchone()[0]
        _insert_run(conn, project_id, task, result)
        conn.execute("INSERT INTO session_turns VALUES (?, ?, ?, ?)", (session_id, sequence, project_id, result.run_id))
        conn.execute("UPDATE chat_sessions SET updated_at=? WHERE id=?", (datetime.now(timezone.utc).isoformat(), session_id))


def session_history(session_id, project_id, limit=12):
    """Return up to twelve selected-scope turns; prompt packing controls admission."""
    with connect() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""SELECT r.task, r.result, r.status, r.verification
            FROM session_turns t JOIN task_runs r ON r.id=t.run_id
            WHERE t.session_id=? AND t.project_id IS ? ORDER BY t.sequence DESC LIMIT ?""",
            (session_id, project_id, min(max(limit, 0), 12))).fetchall()
    return [dict(task=row["task"][:2000], result=row["result"][:4000], status=row["status"],
                 verification=row["verification"]) for row in reversed(rows)]


def last_session_project_id(session_id):
    with connect() as conn:
        row = conn.execute("""SELECT project_id FROM session_turns
            WHERE session_id=? AND project_id IS NOT NULL
            ORDER BY sequence DESC LIMIT 1""", (session_id,)).fetchone()
    return row[0] if row else None


def context_history(session_id):
    """Only prior user requests and context IDs; never other projects' read results."""
    with connect() as conn:
        rows = conn.execute("""SELECT r.task,t.project_id FROM session_turns t
            JOIN task_runs r ON r.id=t.run_id WHERE t.session_id=?
            AND r.capability NOT IN ('apply_edit', 'edit_review')
            ORDER BY t.sequence DESC LIMIT 2""", (session_id,)).fetchall()
    return [dict(request=task[:300], project_id=project_id) for task, project_id in reversed(rows)]


def recent_project_id():
    with connect() as conn:
        row = conn.execute("""SELECT t.project_id FROM session_turns t
            JOIN task_runs r ON r.id=t.run_id WHERE t.project_id IS NOT NULL
            ORDER BY r.created_at DESC LIMIT 1""").fetchone()
    return row[0] if row else None


def retained_sources(session_id, project_id):
    """Bounded, same-chat/scope original observations from the existing audit log.

    No assistant replies, proposal tokens or recalled copies become cache entries.
    Only original source receipts qualify; their versions and partial coverage stay.
    """
    from records import Receipt
    with connect() as conn:
        rows = conn.execute("""SELECT e.receipt_json FROM tool_events e
            JOIN session_turns t ON t.run_id=e.run_id
            WHERE t.session_id=? AND t.project_id IS ? AND length(e.receipt_json)<=128000
            ORDER BY t.sequence DESC, e.sequence DESC LIMIT 60""", (session_id, project_id)).fetchall()
    records, seen = [], set()
    for (raw,) in rows:
        data = json.loads(raw)
        artifact = data.get("artifact", {})
        if (data.get("status") != "succeeded" or not artifact.get("ok")
                or not artifact.get("observation") or artifact.get("retained_from")):
            continue
        identity = (data["name"], json.dumps(data.get("arguments", {}), sort_keys=True))
        if identity in seen:
            continue
        seen.add(identity)
        records.append(Receipt(**data))
        if len(records) == 20:
            break
    return records
