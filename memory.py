
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

DB_PATH = DATA_DIR / "jarvis.db"


def connect():
    return sqlite3.connect(DB_PATH)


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


def register_project(name, description, root_path):
    root = Path(root_path).expanduser().resolve()

    if not root.is_dir():
        raise ValueError(
            f"Project directory does not exist: {root}"
        )

    with connect() as conn:
        conn.execute("""
            INSERT INTO projects
                (name, description, root_path, created_at)
            VALUES (?, ?, ?, ?)
        """, (
            name,
            description,
            str(root),
            datetime.now(timezone.utc).isoformat()
        ))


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
            WHERE project_id = ?
            ORDER BY id DESC
            LIMIT ?
        """, (project_id, limit)).fetchall()

    return [dict(row) for row in rows]
