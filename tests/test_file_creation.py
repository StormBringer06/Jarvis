"""Complete new-file reviews and host-derived launch actions using temporary data."""
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
from unittest.mock import Mock
from langchain_core.messages import AIMessage

import memory
from coordinator import TaskResult
from coordinator import run_task
from capabilities import Policy
from edit_actions import perform_edit_action
from editing import propose_file_creation, review_edit, approve_edit, reject_edit, propose_edit
from file_results import files_for_runs, open_result


class FileCreationTests(unittest.TestCase):
    def setUp(self):
        # These fixtures isolate creation and approval after candidate acceptance.
        review = patch("proposal_review.ProposalReviewer.check", return_value=dict(accepted=True, feedback="Fixture accepted"))
        review.start()
        self.addCleanup(review.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = patch.object(memory, "DB_PATH", self.root / "store.db")
        self.db.start()
        self.addCleanup(self.db.stop)
        memory.init_database()
        self.folder = self.root / "project"
        self.folder.mkdir()
        self.project_id = memory.register_project("Fixture", "File creation", self.folder)
        self.session_id = memory.create_session("Fixture chat", "project", self.project_id)

    def propose(self, name="report.md", content="# Report\n\nEvidence from notes.\n"):
        return propose_file_creation(self.project_id, name, content, self.session_id)

    def token(self, proposal):
        review = review_edit(proposal, self.project_id, self.session_id)
        return re.search(r"Approval token: ([0-9a-f]+)", review)[1]

    def deliver(self, proposal):
        result = perform_edit_action("approve", proposal, self.project_id, self.session_id, self.token(proposal))
        self.assertEqual(result.status, "completed", result.text)
        memory.save_session_turn(self.session_id, self.project_id, "File change decision", result)
        return result.run_id

    def test_full_review_precedes_creation_and_denial_never_creates(self):
        proposal = self.propose()
        review = review_edit(proposal, self.project_id, self.session_id)
        self.assertIn("CREATE new UTF-8 file", review)
        self.assertIn("+Evidence from notes.", review)
        self.assertFalse((self.folder / "report.md").exists())
        reject_edit(proposal, self.project_id, self.session_id)
        self.assertFalse((self.folder / "report.md").exists())
        with self.assertRaises(ValueError):
            approve_edit(proposal, "invalid", self.project_id, self.session_id)

    def test_text_markdown_and_csv_create_exact_reviewed_bytes(self):
        for name, content in [("notes.txt", "Notes\r\n"), ("report.md", "# Report\n"),
                              ("data.csv", 'Item,Amount\n"Paper, A4",-12.5\n')]:
            with self.subTest(name=name):
                proposal = self.propose(name, content)
                self.deliver(proposal)
                self.assertEqual((self.folder / name).read_bytes(), content.replace("\r\n", "\n").encode())

    def test_existing_and_late_targets_are_never_overwritten(self):
        target = self.folder / "report.md"
        target.write_text("Existing")
        with self.assertRaises(ValueError):
            self.propose()
        target.unlink()
        proposal = self.propose()
        token = self.token(proposal)
        target.write_text("Created since review")
        with self.assertRaises(ValueError):
            approve_edit(proposal, token, self.project_id, self.session_id)
        self.assertEqual(target.read_text(), "Created since review")

    def test_creation_rejects_unsupported_paths_binary_and_incomplete_reviews(self):
        for name, content in [("../outside.txt", "No"), (".git/config.txt", "No"),
                              ("script.py", "print('No')"), ("launch.cmd", "No"),
                              ("notes.txt", "\x00"), ("missing/report.md", "No"),
                              ("large.txt", "x" * 25000)]:
            with self.subTest(name=name), self.assertRaises((ValueError, OSError)):
                self.propose(name, content)

    def test_csv_rejects_ragged_data_formulas_and_separator_directives(self):
        for content in ("a,b\n1\n", "a\n=SUM(1)\n", "a\n\t@SUM(1)\n", "sep=;\na;b\n"):
            with self.subTest(content=content), self.assertRaises(ValueError):
                self.propose("data.csv", content)
        self.assertFalse((self.folder / "data.csv").exists())

    def test_result_buttons_require_a_successful_host_write(self):
        proposal = self.propose()
        fake = TaskResult("general", "answered", "unverified", "Saved report.md")
        memory.save_session_turn(self.session_id, self.project_id, "Pretend save", fake)
        self.assertEqual(files_for_runs(self.session_id, [fake.run_id]), {})
        with self.assertRaises(ValueError):
            open_result(proposal, "file", memory.get_session(self.session_id))
        run_id = self.deliver(proposal)
        files = files_for_runs(self.session_id, [run_id])[run_id]
        self.assertEqual(files[0]["filename"], "report.md")
        self.assertTrue(files[0]["can_open_file"])
        with patch("file_results.os.startfile") as start:
            open_result(proposal, "file", memory.get_session(self.session_id))
            start.assert_called_once_with(str(self.folder / "report.md"), "open")
        with patch("file_results.os.startfile") as start:
            open_result(proposal, "folder", memory.get_session(self.session_id))
            start.assert_called_once_with(str(self.folder), "open")

    def test_changed_files_other_chats_and_forged_actions_cannot_launch(self):
        proposal = self.propose()
        self.deliver(proposal)
        other = memory.create_session("Other", "project", self.project_id)
        with patch("file_results.os.startfile") as start:
            with self.assertRaises(ValueError):
                open_result(proposal, "file", memory.get_session(other))
            with self.assertRaises(ValueError):
                open_result(proposal, "execute", memory.get_session(self.session_id))
            (self.folder / "report.md").write_text("Changed")
            with self.assertRaises(ValueError):
                open_result(proposal, "file", memory.get_session(self.session_id))
            start.assert_not_called()

    def test_source_results_offer_folder_only_and_never_launch_code(self):
        path = self.folder / "example.py"
        path.write_text("VALUE = 1\n")
        proposal = propose_edit(self.project_id, "example.py", "1", "2", self.session_id)
        run_id = self.deliver(proposal)
        self.assertFalse(files_for_runs(self.session_id, [run_id])[run_id][0]["can_open_file"])
        with patch("file_results.os.startfile") as start:
            with self.assertRaises(ValueError):
                open_result(proposal, "file", memory.get_session(self.session_id))
            start.assert_not_called()

    def test_named_attachment_does_not_prescribe_a_read_sequence(self):
        notes = self.root / "meeting.txt"
        notes.write_text("Owner: Priya")
        resource = memory.add_project_resources(self.project_id, [notes])[0]
        model = Mock()
        catalogues = []
        def bind(tools):
            catalogues.append({tool.name for tool in tools})
            return model
        model.bind_tools.side_effect = bind
        read = AIMessage(content="", tool_calls=[dict(name=f"attached_{resource['id']}_read_project_file",
            args={"relative_path": "meeting.txt"}, id="read")])
        create = AIMessage(content="", tool_calls=[dict(name="propose_new_text_file",
            args={"relative_path": "report.md", "content_basis": "generated", "content": "# Notes template"}, id="create")])
        policy = Policy(project_read_roots=frozenset([str(self.folder), str(notes)]))
        model.invoke.side_effect = [read, create]
        result = run_task("Read meeting.txt and create report.md in this project", model,
            project=memory.get_project(self.project_id), policy=policy, capability="general", session_id=self.session_id)
        self.assertIn("propose_new_text_file", catalogues[0])
        self.assertIn("propose_new_text_file", catalogues[1])
        self.assertEqual(result.status, "needs_approval")
        model.invoke.side_effect = [create]
        template_result = run_task("Create a blank template mentioning meeting.txt", model,
            project=memory.get_project(self.project_id), policy=policy, capability="general", session_id=self.session_id)
        self.assertEqual(template_result.status, "needs_approval")
        self.assertEqual(template_result.receipts[0].status, "succeeded")
        self.assertFalse((self.folder / "report.md").exists())


if __name__ == "__main__":
    unittest.main()
