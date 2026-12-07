"""Real XLSX additions, exact-byte backups, stale checks and reviewed rollback."""
from io import BytesIO
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table

from capabilities import Policy
from coordinator import choose_capability, run_task
from editing import review_edit, approve_edit, propose_rollback, edit_status, reject_edit
import memory
from spreadsheet_editing import build_example_table, create_spreadsheet_edit_tools, ROWS, HEADERS, package


class WorkbookEditTests(unittest.TestCase):
    def setUp(self):
        # These fixtures isolate workbook execution after candidate acceptance.
        review = patch("proposal_review.ProposalReviewer.check", return_value=dict(accepted=True, feedback="Fixture accepted"))
        review.start()
        self.addCleanup(review.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.db_patch = patch.object(memory, "DB_PATH", self.root / "store.db")
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)
        memory.init_database()
        self.folder = self.root / "project"
        self.folder.mkdir()
        self.project_id = memory.register_project("Fixture", "Workbook fixture", self.folder)
        self.project = memory.get_project(self.project_id)
        self.path = self.folder / "test.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Original"
        sheet["A1"], sheet["B1"] = "Keep", "Formula"
        sheet["A2"], sheet["B2"] = 42, "=A2*2"
        sheet["A2"].number_format = '0.00'
        sheet.add_table(Table(displayName="ExistingTable", ref="A1:B2"))
        workbook.create_sheet("Hidden").sheet_state = "hidden"
        workbook.save(self.path)
        workbook.close()
        self.before = self.path.read_bytes()
        self.policy = Policy(project_read_roots=frozenset([str(self.folder)]))

    def propose(self, session=None):
        tool = create_spreadsheet_edit_tools(self.project_id, session)[0]
        result = tool.invoke(dict(name=tool.name, args={"relative_path": "test.xlsx"}, id="proposal", type="tool_call"))
        self.assertTrue(result.artifact.get("ok"), result.content)
        return result.artifact["proposal_id"]

    def token(self, proposal, session=None):
        return re.search(r"(?m)^Approval token: ([0-9a-f]+)$", review_edit(proposal, self.project_id, session))[1]

    def test_addition_reopens_with_native_table_and_original_parts_unchanged(self):
        after, plan = build_example_table(self.before)
        original, result = package(self.before), package(after)
        modified = {"xl/workbook.xml", "xl/_rels/workbook.xml.rels", "[Content_Types].xml"}
        for name in set(original) - modified:
            self.assertEqual(original[name], result[name], name)
        workbook = load_workbook(BytesIO(after))
        self.addCleanup(workbook.close)
        self.assertEqual(workbook["Original"]["B2"].value, "=A2*2")
        self.assertEqual(workbook["Hidden"].sheet_state, "hidden")
        sheet = workbook[plan["sheet"]]
        self.assertEqual(tuple(row for row in sheet.iter_rows(values_only=True)), (HEADERS, *ROWS))
        self.assertEqual(sheet.tables[plan["table"]].ref, "A1:D6")
        self.assertEqual(sheet.freeze_panes, "A2")

    def test_full_review_and_exact_backup_restore(self):
        proposal = self.propose("session-a")
        self.assertEqual(self.path.read_bytes(), self.before)
        review = review_edit(proposal, self.project_id, "session-a")
        self.assertIn("ADD worksheet: Example data", review)
        self.assertIn("Example data!D6", review)
        token = re.search(r"Approval token: ([0-9a-f]+)", review)[1]
        self.assertEqual(approve_edit(proposal, token, self.project_id, "session-a")["state"], "applied")
        rollback = propose_rollback(proposal, self.project_id, "session-a")
        self.assertIn("REMOVE worksheet", review_edit(rollback, self.project_id, "session-a"))
        approve_edit(rollback, self.token(rollback, "session-a"), self.project_id, "session-a")
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_wrong_session_replay_and_stale_workbook_are_refused(self):
        proposal = self.propose("session-a")
        with self.assertRaises(ValueError):
            review_edit(proposal, self.project_id, "other")
        token = self.token(proposal, "session-a")
        workbook = load_workbook(self.path)
        workbook["Original"]["A2"] = 99
        workbook.save(self.path)
        workbook.close()
        changed = self.path.read_bytes()
        with self.assertRaises(ValueError):
            approve_edit(proposal, token, self.project_id, "session-a")
        self.assertEqual(self.path.read_bytes(), changed)

    def test_rejection_never_changes_original(self):
        proposal = self.propose()
        reject_edit(proposal, self.project_id)
        self.assertEqual(self.path.read_bytes(), self.before)
        self.assertEqual(edit_status(proposal, self.project_id)["state"], "rejected")

    def test_repeat_addition_uses_new_sheet_and_table_names(self):
        after, first = build_example_table(self.before)
        twice, second = build_example_table(after)
        self.assertNotEqual(first["sheet"], second["sheet"])
        self.assertNotEqual(first["table"], second["table"])
        workbook = load_workbook(BytesIO(twice))
        self.addCleanup(workbook.close)
        self.assertEqual(len(workbook.sheetnames), 4)

    def test_protected_workbook_fails_without_changing_file(self):
        workbook = load_workbook(self.path)
        workbook.security.lockStructure = True
        workbook.save(self.path)
        workbook.close()
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            build_example_table(before)
        self.assertEqual(self.path.read_bytes(), before)

    def test_reported_request_proposes_using_zero_model_calls(self):
        task = "can you make a table in it with some example data"
        self.assertEqual(choose_capability(task), "general")
        model = Mock()
        result = run_task(task, model, project=self.project, policy=self.policy, session_id="chat", capability="propose_spreadsheet_table")
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual((result.model_calls, result.tool_calls), (0, 2))
        model.invoke.assert_not_called()
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_explicit_filename_needs_only_one_tool(self):
        result = run_task("Add an example table in test.xlsx", Mock(), project=self.project, policy=self.policy, capability="propose_spreadsheet_table")
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual(result.tool_calls, 1)

    def test_sample_table_variations_use_model_selected_proposal_tool(self):
        from langchain_core.messages import AIMessage
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.return_value = AIMessage(content="", tool_calls=[dict(name="propose_workbook_changes", args={"relative_path": "test.xlsx",
            "changes": {"sheet_name": "Custom demo", "create_sheet": True, "values": [["Item", "Count"], ["Custom item", 3]], "as_table": True}}, id="proposal")])
        for task in ("make an example table in it with some test data",
                     "Create a simple example table containing sample data in test.xlsx",
                     "Add a table with test data in it",
                     "Could you make a demo Excel table in it with dummy data please?",
                     "Make a test table in it"):
            with self.subTest(task=task):
                result = run_task(task, model, project=self.project, policy=self.policy)
                self.assertEqual(result.status, "needs_approval", result.text)
                self.assertEqual(result.model_calls, 1)
                self.assertEqual(self.path.read_bytes(), self.before)
        self.assertEqual(model.invoke.call_count, 5)

    def test_model_can_report_an_unsupported_table_request(self):
        from langchain_core.messages import AIMessage
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.return_value = AIMessage(content="Custom tables are not supported yet.", additional_kwargs={"jarvis_action": "unsupported"})
        result = run_task("Create a table of 300 people in test.xlsx", model,
                          project=self.project, policy=self.policy)
        self.assertEqual(result.status, "unsupported")
        self.assertIn("not supported", result.text)
        self.assertEqual((result.model_calls, result.tool_calls), (1, 0))
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_old_workbook_discussion_does_not_block_unrelated_writing(self):
        from langchain_core.messages import AIMessage
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.return_value = AIMessage(content="Cats and dogs compared.")
        history = [dict(task="List workbooks", result="test.xlsx", status="completed", verification="file_listing_evidence")]
        result = run_task("Create a table comparing cats and dogs", model, project=self.project,
                          policy=self.policy, conversation=history)
        self.assertEqual(result.status, "answered")
        self.assertEqual(result.model_calls, 1)

    def test_ambiguous_workbooks_require_a_filename(self):
        (self.folder / "other.xlsx").write_bytes(self.before)
        result = run_task("Make an example table in it", Mock(), project=self.project, policy=self.policy, capability="propose_spreadsheet_table")
        self.assertEqual(result.status, "needs_input")
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_permission_denial_does_not_open_workbook(self):
        with patch("spreadsheet_editing.build_example_table") as build:
            result = run_task("Make an example table in it", Mock(), project=self.project, policy=Policy(), capability="propose_spreadsheet_table")
        self.assertEqual(result.status, "needs_permission")
        build.assert_not_called()

    def test_mixed_or_custom_requests_are_not_silently_replaced_by_fixed_sample(self):
        for task in ("Make an example table in it then delete the original", "Make an example table of 300 people",
                     "Write a table with my actual expenses", "Make an example table in it and email it"):
            self.assertNotEqual(choose_capability(task), "propose_spreadsheet_table", task)

    def test_oversized_signed_and_entity_packages_are_refused(self):
        with self.assertRaises(ValueError):
            package(b"x" * (2 * 1024 * 1024 + 1))
        for name, raw in (("_xmlsignatures/sig.xml", b"signed"),
                          ("xl/workbook.xml", b'<!DOCTYPE x [<!ENTITY x "bad">]><x>&x;</x>')):
            stream = BytesIO()
            with ZipFile(BytesIO(self.before)) as original, ZipFile(stream, "w") as modified:
                for info in original.infolist():
                    if info.filename != name:
                        modified.writestr(info, original.read(info))
                modified.writestr(name, raw)
            with self.assertRaises(Exception):
                package(stream.getvalue())


if __name__ == "__main__":
    unittest.main()
