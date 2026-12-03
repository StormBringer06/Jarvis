"""Live Add files check with a file already covered by an attached folder.

Uses a temporary registry and native-picker fixtures; never reads personal files.
"""
from dataclasses import asdict
import json
from pathlib import Path
import secrets
import tempfile
from unittest.mock import patch

from records import TaskResult
from local_model import LocalAgentModel
import memory
from web_app import Application
from sessions import ChatSession


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        with patch.object(memory, "DB_PATH", root / "history.db"):
            memory.init_database()
            project_root = root / "project"
            project_root.mkdir()
            attached = root / "references"
            attached.mkdir()
            path = attached / "update.txt.txt"
            code = secrets.token_hex(6)
            path.write_text(f"The reference code is {code}.\n", encoding="utf-8")
            app = Application()
            project_id = memory.register_project("Fixture", "Attachment evaluation", project_root)
            memory.save_session_turn(app.session_id, project_id, "Can you read the update file?",
                TaskResult("general", "answered", "unverified", "There is no update file in this project."))
            with patch("windows_dialogs.choose_directory", return_value=str(attached)):
                app.add_resources("folder")
            with patch("windows_dialogs.choose_files", return_value=(str(path),)):
                state = app.add_resources("files")
            project = state["active_project"]
            assert state["session"]["selection_mode"] == "auto"
            assert any(item["kind"] == "file" and item["path"] == str(path) for item in project["resources"])
            session = ChatSession(LocalAgentModel(), app.session_id, workspace_read=False)
            session.allow_read()  # Simulated approval for temporary fixture scopes only.
            result = session.run_turn("Read the text file I just added and tell me its reference code.")
            reads = [r for r in result.receipts if r.status == "succeeded" and code in r.content]
            passed = bool(reads) and code in result.text and result.status == "answered"
            print(json.dumps(dict(passed=passed, status=result.status, model_calls=result.model_calls, diagnostics=[asdict(event) for event in result.diagnostics],
                mode=memory.get_session(app.session_id)["selection_mode"],
                tools=[r.name for r in result.receipts], detail=result.text[:700] if not passed else None)), flush=True)
            if not passed:
                raise SystemExit("Attachment read evaluation failed; inspect the inventory and model decision separately")


if __name__ == "__main__":
    main()
