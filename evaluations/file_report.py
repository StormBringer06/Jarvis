"""Live local-model report creation from attached notes, using temporary data only."""
from dataclasses import asdict
import json
from hashlib import sha256
from pathlib import Path
import tempfile
from unittest.mock import patch

from capabilities import Policy
from coordinator import run_task
from edit_actions import perform_edit_action
from file_results import files_for_runs
from local_model import LocalAgentModel
import memory


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        with patch.object(memory, "DB_PATH", root / "history.db"):
            memory.init_database()
            folder = root / "project"
            folder.mkdir()
            notes = root / "meeting.txt"
            notes.write_text("Meeting facts: Priya owns the launch. The launch date is 14 March. "
                             "The agreed budget is GBP 1250. No other dates were agreed.", encoding="utf-8")
            original = notes.read_bytes()
            project_id = memory.register_project("Fixture", "Report evaluation", folder)
            memory.add_project_resources(project_id, [notes])
            session_id = memory.create_session("Report evaluation", "project", project_id)
            policy = Policy(project_read_roots=frozenset([str(folder), str(notes)]))
            result = run_task("Read the attached meeting.txt, then create report.md in this project. "
                "Write a short Markdown report stating the owner, launch date and budget from the notes, "
                "and name meeting.txt as the source. Do not invent facts.", LocalAgentModel(),
                project=memory.get_project(project_id), policy=policy, capability="general", session_id=session_id)
            print(json.dumps(dict(status=result.status, tools=[r.name for r in result.receipts],
                                  model_calls=result.model_calls, diagnostics=[asdict(event) for event in result.diagnostics], detail=result.text[:800] if result.status != "needs_approval" else None)), flush=True)
            assert result.status == "needs_approval", "No complete file proposal was prepared"
            assert any(r.status == "succeeded" and r.artifact.get("observation")
                       and r.artifact.get("source_sha256") == sha256(original).hexdigest()
                       for r in result.receipts), "No observation of the actual source version was returned"
            proposal = next(r.artifact["proposal_id"] for r in result.receipts if r.artifact.get("kind") == "edit_proposal")
            assert not (folder / "report.md").exists()
            review = next(item for item in result.reviews if item.proposal_id == proposal)
            token = review.token
            saved = perform_edit_action("approve", proposal, project_id, session_id, token)
            assert saved.status == "completed", saved.text
            memory.save_session_turn(session_id, project_id, "File change decision", saved)
            text = (folder / "report.md").read_text(encoding="utf-8")
            assert all(value in text for value in ("Priya", "14 March", "meeting.txt")) and "1250" in text.replace(",", ""), text
            assert notes.read_bytes() == original
            assert files_for_runs(session_id, [saved.run_id])[saved.run_id][0]["filename"] == "report.md"
            print("PASS: actual source read, complete report review, approval, exact saved facts and persistent file result", flush=True)


if __name__ == "__main__":
    main()
