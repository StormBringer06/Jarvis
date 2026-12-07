from contextlib import redirect_stdout
from io import StringIO
import json
from datetime import datetime, timedelta
import os
from pathlib import Path
import re
import tempfile
import subprocess
import sys
import stat
import unittest
from unittest.mock import Mock, patch

from langchain_core.messages import AIMessage

from capabilities import Policy, Effect
from coordinator import run_task, choose_capability
from editing import (propose_edit, review_edit, approve_edit, propose_rollback,
                     reject_edit, edit_status)
import memory
import main
from sessions import ChatSession, command


class EditTests(unittest.TestCase):
    def setUp(self):
        # Existing fixtures isolate the edit lifecycle after candidate acceptance.
        review = patch("proposal_review.ProposalReviewer.check", return_value=dict(accepted=True, feedback="Fixture accepted"))
        review.start()
        self.addCleanup(review.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db_patch = patch.object(memory, "DB_PATH", self.root / "store.db")
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)
        memory.init_database()
        folder = self.root / "project"
        folder.mkdir()
        self.folder = folder
        self.project_id = memory.register_project("Example", "Edit fixture", folder)
        self.project = memory.get_project(self.project_id)
        self.path = folder / "notes.txt"
        self.path.write_bytes(b"Original text\r\nKeep this line\r\n")
        self.before = self.path.read_bytes()
        self.policy = Policy(project_read_roots=frozenset([str(folder)]))

    def propose(self, session_id=None):
        return propose_edit(self.project_id, "notes.txt", "Original text", "Changed text", session_id)

    def token(self, proposal_id, session_id=None):
        text = review_edit(proposal_id, self.project_id, session_id)
        return re.search(r"Approval token: ([0-9a-f]+)", text)[1]

    def test_proposal_and_review_do_not_modify_the_file(self):
        proposal = self.propose()
        review = review_edit(proposal, self.project_id)
        self.assertEqual(self.path.read_bytes(), self.before)
        self.assertIn("-Original text", review)
        self.assertIn("+Changed text", review)
        self.assertIn("No file has been changed", review)
        self.assertEqual(edit_status(proposal, self.project_id)["state"], "pending")

    def test_explicit_approval_writes_exact_bytes_and_preserves_backup(self):
        proposal = self.propose()
        result = approve_edit(proposal, self.token(proposal), self.project_id)
        self.assertEqual(result["state"], "applied")
        self.assertEqual(self.path.read_bytes(), b"Changed text\r\nKeep this line\r\n")
        with memory.connect() as conn:
            backup = conn.execute("SELECT before_data FROM edit_proposals WHERE id=?", (proposal,)).fetchone()[0]
            events = [row[0] for row in conn.execute("SELECT event FROM edit_events WHERE proposal_id=? ORDER BY id", (proposal,))]
        self.assertEqual(backup, self.before)
        self.assertIn("apply_started", events)
        self.assertIn("reconciled", events)
        self.assertEqual(list(self.folder.glob(".jarvis-edit-*.tmp")), [])

    def test_missing_wrong_old_and_replayed_tokens_are_refused(self):
        proposal = self.propose()
        with self.assertRaises(ValueError):
            approve_edit(proposal, "not-reviewed", self.project_id)
        old_token = self.token(proposal)
        current = self.token(proposal)
        for wrong in ("wrong", old_token):
            with self.assertRaises(ValueError):
                approve_edit(proposal, wrong, self.project_id)
        approve_edit(proposal, current, self.project_id)
        with self.assertRaises(ValueError):
            approve_edit(proposal, current, self.project_id)

    def test_stale_content_never_overwrites_external_changes(self):
        proposal = self.propose()
        token = self.token(proposal)
        self.path.write_text("Someone else's edit", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "changed"):
            approve_edit(proposal, token, self.project_id)
        self.assertEqual(self.path.read_text(), "Someone else's edit")

    def test_final_recheck_catches_changes_during_preparation(self):
        import editing
        original = editing._unchanged
        calls = []
        proposal = self.propose()
        token = self.token(proposal)
        def changed_on_second_check(row):
            calls.append(1)
            if len(calls) == 2:
                self.path.write_text("Concurrent content", encoding="utf-8")
            return original(row)
        with patch("editing._unchanged", side_effect=changed_on_second_check), self.assertRaises(ValueError):
            approve_edit(proposal, token, self.project_id)
        self.assertEqual(self.path.read_text(), "Concurrent content")

    def test_project_session_and_root_are_bound_to_the_proposal(self):
        session = memory.create_session(mode="project", project_id=self.project_id)
        proposal = self.propose(session)
        token = self.token(proposal, session)
        with self.assertRaises(ValueError):
            approve_edit(proposal, token, self.project_id, None)
        second = memory.register_project("Other", "", self.folder)
        with self.assertRaises(ValueError):
            approve_edit(proposal, token, second, session)
        with memory.connect() as conn:
            conn.execute("UPDATE projects SET root_path=? WHERE id=?", (str(self.root), self.project_id))
        with self.assertRaisesRegex(ValueError, "root changed"):
            approve_edit(proposal, token, self.project_id, session)

    def test_tampered_payload_and_backup_cannot_use_an_old_review(self):
        for column in ("after_data", "before_data"):
            proposal = self.propose()
            token = self.token(proposal)
            with memory.connect() as conn:
                conn.execute(f"UPDATE edit_proposals SET {column}=? WHERE id=?", (b"tampered", proposal))
            with self.assertRaisesRegex(ValueError, "changed"):
                approve_edit(proposal, token, self.project_id)
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_rollback_requires_its_own_review_and_restores_original_bytes(self):
        proposal = self.propose()
        approve_edit(proposal, self.token(proposal), self.project_id)
        rollback = propose_rollback(proposal, self.project_id)
        self.assertIn(b"Changed", self.path.read_bytes())
        with self.assertRaises(ValueError):
            approve_edit(rollback, "wrong", self.project_id)
        approve_edit(rollback, self.token(rollback), self.project_id)
        self.assertEqual(self.path.read_bytes(), self.before)
        self.assertEqual(edit_status(proposal, self.project_id)["state"], "rolled_back")

    def test_rollback_does_not_clobber_later_edits(self):
        proposal = self.propose()
        approve_edit(proposal, self.token(proposal), self.project_id)
        self.path.write_text("Later work", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "newer content"):
            propose_rollback(proposal, self.project_id)
        self.assertEqual(self.path.read_text(), "Later work")

    def test_rejection_expiry_and_ambiguous_matches_do_not_write(self):
        proposal = self.propose()
        token = self.token(proposal)
        reject_edit(proposal, self.project_id)
        with self.assertRaises(ValueError):
            approve_edit(proposal, token, self.project_id)
        proposal = self.propose()
        with patch("editing.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.now().astimezone() + timedelta(days=2)
            with self.assertRaisesRegex(ValueError, "expired"):
                review_edit(proposal, self.project_id)
        self.path.write_text("Repeat Repeat", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "exactly once"):
            propose_edit(self.project_id, "notes.txt", "Repeat", "New")
        self.path.write_text("aaa", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "exactly once"):
            propose_edit(self.project_id, "notes.txt", "aa", "b")

    def test_syntax_validation_does_not_execute_code(self):
        path = self.folder / "code.py"
        path.write_text("value = 1\n", encoding="utf-8")
        with self.assertRaises(SyntaxError):
            propose_edit(self.project_id, "code.py", "value = 1", "value =")
        proposal = propose_edit(self.project_id, "code.py", "value = 1", "raise RuntimeError('never execute')")
        approve_edit(proposal, self.token(proposal), self.project_id)
        self.assertIn("raise RuntimeError", path.read_text())

    def test_rollback_can_restore_an_original_work_in_progress_syntax_error(self):
        path = self.folder / "code.py"
        path.write_text("value =\n", encoding="utf-8")
        proposal = propose_edit(self.project_id, "code.py", "value =", "value = 1")
        approve_edit(proposal, self.token(proposal), self.project_id)
        rollback = propose_rollback(proposal, self.project_id)
        review = review_edit(rollback, self.project_id)
        self.assertIn("original syntax is not certified", review)
        token = re.search(r"Approval token: ([0-9a-f]+)", review)[1]
        approve_edit(rollback, token, self.project_id)
        self.assertEqual(path.read_text(), "value =\n")

    def test_json_and_toml_checks_and_utf8_bom_are_preserved(self):
        for name, original, invalid in [("config.json", '{"value": 1}', '{"value": }'), ("config.toml", 'value = 1', 'value =')]:
            path = self.folder / name
            path.write_text(original, encoding="utf-8")
            with self.assertRaises(ValueError):
                propose_edit(self.project_id, name, original, invalid)
        self.path.write_bytes(b"\xef\xbb\xbfOriginal text\r\n")
        proposal = self.propose()
        approve_edit(proposal, self.token(proposal), self.project_id)
        self.assertEqual(self.path.read_bytes(), b"\xef\xbb\xbfChanged text\r\n")

    def test_unsafe_paths_binary_large_files_and_hard_links_are_refused(self):
        for name in ("../notes.txt", str(self.path), ".git/config.txt", "notes.txt:stream", "credentials.txt", "missing.txt", "book.xlsx"):
            with self.subTest(name=name), self.assertRaises((ValueError, OSError)):
                propose_edit(self.project_id, name, "a", "b")
        for data in (b"a\x00b", b"\xff", b"a" * 100001):
            self.path.write_bytes(data)
            with self.assertRaises((ValueError, UnicodeError)):
                self.propose()
        self.path.write_bytes(self.before)
        link = self.folder / "linked.txt"
        os.link(self.path, link)
        with self.assertRaisesRegex(ValueError, "Hard-linked"):
            propose_edit(self.project_id, "linked.txt", "Original", "Changed")

    def test_control_characters_are_visible_in_the_diff(self):
        proposal = propose_edit(self.project_id, "notes.txt", "Original text", "New\x1b[2Jtext")
        review = review_edit(proposal, self.project_id)
        self.assertNotIn("\x1b", review)
        self.assertIn("\\u001b", review)

    def test_read_only_and_linked_paths_are_refused(self):
        os.chmod(self.path, stat.S_IREAD)
        try:
            with self.assertRaisesRegex(ValueError, "Read-only"):
                self.propose()
        finally:
            os.chmod(self.path, stat.S_IREAD | stat.S_IWRITE)
        with patch("scoped_files.Path.is_junction", return_value=True), self.assertRaises(ValueError):
            self.propose()

    def test_mixed_line_endings_and_oversized_reviews_are_refused(self):
        self.path.write_bytes(b"Original text\r\nSecond line\n")
        with self.assertRaisesRegex(ValueError, "Mixed line endings"):
            self.propose()
        self.path.write_bytes(b"a" * 30000 + b" UNIQUE " + b"z" * 30000)
        with self.assertRaisesRegex(ValueError, "complete-review limit"):
            propose_edit(self.project_id, "notes.txt", " UNIQUE ", " CHANGED ")

    def test_model_has_no_approval_tool_even_with_project_read_permission(self):
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.return_value = AIMessage(content="", tool_calls=[dict(name="approve_edit", id="bad",
            args={"proposal_id": "invented", "token": "invented"}, type="tool_call")])
        result = run_task("Edit notes.txt", model, project=self.project, policy=self.policy)
        self.assertEqual(result.receipts[0].status, "denied")
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_interrupted_before_and_after_replace_can_be_reconciled(self):
        proposal = self.propose()
        token = self.token(proposal)
        with patch("editing._replace_file", side_effect=OSError("blocked")), self.assertRaises(OSError):
            approve_edit(proposal, token, self.project_id)
        self.assertEqual(edit_status(proposal, self.project_id)["state"], "failed")
        self.assertEqual(self.path.read_bytes(), self.before)
        proposal = self.propose()
        with memory.connect() as conn:
            conn.execute("UPDATE edit_proposals SET state='applying' WHERE id=?", (proposal,))
        self.path.write_bytes(self.before.replace(b"Original", b"Changed"))
        self.assertEqual(edit_status(proposal, self.project_id)["state"], "applied")

    def test_coordinator_proposal_has_no_write_grant_and_uses_no_model(self):
        model = Mock()
        result = run_task("Make this exact change", model, project=self.project, policy=self.policy,
                          edit_file="notes.txt", old_text="Original text", new_text="Changed text")
        self.assertEqual((result.status, result.verification), ("needs_approval", "proposal"))
        self.assertIn("+Changed text", result.text)
        self.assertEqual(result.model_calls, 0)
        self.assertFalse(self.policy.permits(Effect.FILE_WRITE))
        self.assertEqual(self.path.read_bytes(), self.before)
        model.invoke.assert_not_called()
        denied = run_task("Propose edit", model, project=self.project, edit_file="notes.txt", old_text="a", new_text="b")
        self.assertEqual(denied.status, "needs_permission")

    def test_model_claim_of_success_is_replaced_by_the_real_review(self):
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.side_effect = [AIMessage(content="", tool_calls=[dict(name="propose_text_edit", id="edit1",
            args=dict(relative_path="notes.txt", old_text="Original text", new_text="Changed text"), type="tool_call")]),
            AIMessage(content="I have already changed the file.")]
        result = run_task("Edit notes.txt", model, project=self.project, policy=self.policy)
        self.assertEqual(result.status, "needs_approval")
        self.assertNotIn("already changed", result.text)
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_chat_cannot_approve_from_another_scope_or_from_model_output(self):
        session = ChatSession(Mock(), mode="project", project_id=self.project_id)
        session.allow_read()
        _, output = command(session, '/task --edit-file notes.txt --find "Original text" --replace "Changed text" -- Propose edit')
        proposal = re.search(r"Proposal: ([0-9a-f-]+)", output)[1]
        token = re.search(r"Approval token: ([0-9a-f]+)", output)[1]
        self.assertEqual(self.path.read_bytes(), self.before)
        _, applied = command(session, f"/approve {proposal} {token}")
        self.assertIn("completed", applied)
        self.assertIn(b"Changed", self.path.read_bytes())
        other_session = ChatSession(Mock(), mode="project", project_id=self.project_id)
        _, denied = command(other_session, f"/review {proposal}")
        self.assertIn("another project or chat session", denied)

    def test_cli_exact_proposal_and_approval(self):
        def invoke(args):
            output = StringIO()
            with patch("sys.argv", ["main.py", *args]), redirect_stdout(output):
                main.cli()
            return output.getvalue()
        review = invoke(["--project", "Example", "--allow-project-read", "--edit-file", "notes.txt", "--find", "Original text", "--replace", "Changed text"])
        proposal = re.search(r"Proposal: ([0-9a-f-]+)", review)[1]
        token = re.search(r"Approval token: ([0-9a-f]+)", review)[1]
        result = invoke(["--project", "Example", "--approve-edit", proposal, "--review-token", token])
        self.assertIn("file_write_evidence", result)
        self.assertIn(b"Changed", self.path.read_bytes())

    def test_separate_cli_processes_review_apply_and_rollback(self):
        bootstrap = "import sys; from pathlib import Path; import memory; memory.DB_PATH=Path(sys.argv[1]); sys.argv=[sys.argv[0]]+sys.argv[2:]; import main; main.cli()"
        def invoke(*args):
            process = subprocess.run([sys.executable, "-c", bootstrap, str(memory.DB_PATH), *args],
                cwd=Path(main.__file__).parent, capture_output=True, text=True, timeout=30)
            self.assertEqual(process.returncode, 0, process.stderr)
            return process.stdout
        review = invoke("--project", "Example", "--allow-project-read", "--edit-file", "notes.txt", "--find", "Original text", "--replace", "Changed text")
        proposal = re.search(r"Proposal: ([0-9a-f-]+)", review)[1]
        token = re.search(r"Approval token: ([0-9a-f]+)", review)[1]
        self.assertEqual(self.path.read_bytes(), self.before)
        self.assertIn("completed", invoke("--project", "Example", "--approve-edit", proposal, "--review-token", token))
        reverse = invoke("--project", "Example", "--rollback-edit", proposal)
        rollback = re.search(r"Proposal: ([0-9a-f-]+)", reverse)[1]
        reverse_token = re.search(r"Approval token: ([0-9a-f]+)", reverse)[1]
        invoke("--project", "Example", "--approve-edit", rollback, "--review-token", reverse_token)
        self.assertEqual(self.path.read_bytes(), self.before)


if __name__ == "__main__":
    unittest.main()
