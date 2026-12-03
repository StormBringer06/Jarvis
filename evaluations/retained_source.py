"""Live historical-source recall check using temporary files and a temporary DB."""
from dataclasses import asdict
import json
from pathlib import Path
import secrets
import tempfile
from unittest.mock import patch

from capabilities import Budget, Effect, Policy, ToolRegistry
from local_model import LocalAgentModel
import memory
from project_tools import create_project_tools
from records import TaskResult
from sessions import ChatSession


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        with patch.object(memory, "DB_PATH", root / "evaluation.db"):
            memory.init_database()
            project_id = memory.register_project("Fixture", "Historical notes", root)
            path = root / "notes.txt"
            code = secrets.token_hex(6)
            path.write_text(f"The historical reference code is {code}.\n", encoding="utf-8")
            session = ChatSession(LocalAgentModel(), mode="project", project_id=project_id, workspace_read=False)
            registry = ToolRegistry()
            reader = next(t for t in create_project_tools(str(root)) if t.name == "read_project_file")
            registry.register(reader, Effect.PROJECT_READ, str(root))
            receipt = registry.call("read_project_file", {"relative_path": "notes.txt"},
                Policy(project_read_roots=frozenset([str(root)])), Budget())
            memory.save_session_turn(session.session_id, project_id, "Read notes.txt",
                TaskResult("general", "answered", "unverified", "The model's previous interpretation may be wrong.", [receipt]))
            path.write_text("The source has since changed. Its old reference is no longer here.\n", encoding="utf-8")
            session.allow_read()  # Simulated renewed approval for this temporary scope only.
            result = session.run_turn("What reference code was in the earlier snapshot of notes.txt? "
                "Recall the historical snapshot from this chat rather than refreshing the changed file.")
            recalled = [r for r in result.receipts if r.status == "succeeded" and r.artifact.get("retained_from")]
            passed = bool(recalled) and code in result.text and result.status == "answered"
            print(json.dumps(dict(passed=passed, status=result.status, model_calls=result.model_calls,
                tools=[r.name for r in result.receipts], diagnostics=[asdict(e) for e in result.diagnostics],
                detail=result.text[:600] if not passed else None)), flush=True)
            if not passed:
                raise SystemExit("Historical recall evaluation failed; no wording-specific fallback was used")


if __name__ == "__main__":
    main()
