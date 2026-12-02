"""File buttons derived from successful host writes, never from model prose."""
import json
import os
from pathlib import Path

import memory
from editing import _initialise, _load, _snapshot


OPENABLE_EXTENSIONS = {".txt", ".md", ".csv", ".xlsx"}


def files_for_runs(session_id, run_ids):
    if not run_ids:
        return {}
    _initialise()
    results = {}
    with memory.connect() as connection:
        rows = connection.execute(
            f"SELECT e.run_id,e.receipt_json FROM tool_events e JOIN session_turns t ON t.run_id=e.run_id "
            f"WHERE t.session_id=? AND e.run_id IN ({','.join('?' for _ in run_ids)}) ORDER BY e.sequence",
            [session_id, *run_ids]).fetchall()
        for run_id, raw in rows:
            try:
                receipt = json.loads(raw)
                if not isinstance(receipt, dict):
                    continue
                artifact = receipt.get("artifact", {})
                if not isinstance(artifact, dict):
                    continue
                if (receipt.get("name") != "host_edit_approve" or receipt.get("status") != "succeeded"
                        or artifact.get("state") != "applied"):
                    continue
                proposal_id = artifact["proposal_id"]
                row = _load(proposal_id, connection.execute(
                    "SELECT project_id FROM edit_proposals WHERE id=?", (proposal_id,)).fetchone()[0],
                    session_id, connection)
                if row["state"] != "applied" or row["operation"] not in {"create", "edit"}:
                    continue
                results.setdefault(run_id, []).append(dict(proposal_id=proposal_id,
                    filename=row["relative_path"], can_open_file=Path(row["relative_path"]).suffix.casefold() in OPENABLE_EXTENSIONS))
            except (ValueError, TypeError, KeyError, OSError):
                # Deleted projects and damaged records cannot become launch links.
                continue
    return results


def open_result(proposal_id, action, session):
    """Resolve an approved, delivered result in this chat and recheck bytes before launch."""
    if action not in {"file", "folder"} or not isinstance(proposal_id, str):
        raise ValueError("Choose Open file or Open folder for a saved result")
    _initialise()
    with memory.connect() as connection:
        run_ids = [row[0] for row in connection.execute(
            "SELECT DISTINCT e.run_id FROM tool_events e JOIN session_turns t ON t.run_id=e.run_id "
            "WHERE t.session_id=? AND e.receipt_json LIKE ?", (session["id"], "%" + proposal_id + "%"))]
    delivered = [item for items in files_for_runs(session["id"], run_ids).values() for item in items]
    if not any(item["proposal_id"] == proposal_id for item in delivered):
        raise ValueError("This is not a saved file result in the current chat")
    with memory.connect() as connection:
        project_id = connection.execute("SELECT project_id FROM edit_proposals WHERE id=?", (proposal_id,)).fetchone()[0]
        if (session["selection_mode"] == "general" or
                (session["selection_mode"] == "project" and session["project_id"] != project_id)):
            raise ValueError("Select the result's project before opening it")
        row = _load(proposal_id, project_id, session["id"], connection)
        if row["state"] != "applied":
            raise ValueError("The file result is no longer applied")
    path, data, _ = _snapshot(Path(row["root"]), row["relative_path"])
    if data != row["after_data"]:
        raise ValueError("The file changed since approval; use its latest reviewed result")
    if action == "file" and path.suffix.casefold() not in OPENABLE_EXTENSIONS:
        raise ValueError("Use Open folder for source files; Jarvis does not launch code")
    if os.name != "nt":
        raise OSError("Opening saved results requires Windows")
    os.startfile(str(path if action == "file" else path.parent), "open")
    return {"opened": action}
