"""Spreadsheet discovery is scoped, bounded and independent of model reasoning."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from capabilities import Budget, Policy
from coordinator import choose_capability, run_task
import file_discovery as discovery
from project_tools import create_project_tools


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.project = dict(id=1, name="Fixture", description="Test folder", root_path=str(self.root))
        self.policy = Policy(project_read_roots=frozenset([str(self.root)]))

    def test_explicit_discovery_uses_one_tool_and_no_model(self):
        (self.root / "test.xlsx").write_bytes(b"Not a workbook: discovery must not parse it")
        model = Mock()
        result = run_task("what spreadsheets can you see", model, project=self.project, policy=self.policy, capability='list_spreadsheets')
        self.assertEqual((result.status, result.verification), ("completed", "file_listing_evidence"))
        self.assertEqual((result.model_calls, result.tool_calls), (0, 1))
        self.assertIn("test.xlsx", result.text)
        model.invoke.assert_not_called()
        model.bind_tools.assert_not_called()

    def test_natural_listing_variants_and_mixed_requests(self):
        for task in ("What spreadsheets can you see?", "Which workbooks are available?", "List spreadsheets",
                     "Show me the excel files in this project", "Please find all spreadsheet files here."):
            self.assertEqual(choose_capability(task), "general", task)
        for task in ("What spreadsheets can you see and then delete them?", "List spreadsheets and edit them",
                     "What spreadsheets should I use?", "Explain spreadsheets", "List sheets in test.xlsx"):
            self.assertEqual(choose_capability(task), "general", task)

    def test_no_permission_means_no_directory_scan(self):
        with patch.object(discovery, "discover_spreadsheets") as scan:
            result = run_task("what spreadsheets can you see", Mock(), project=self.project, policy=Policy(), capability='list_spreadsheets')
        scan.assert_not_called()
        self.assertEqual(result.status, "needs_permission")
        self.assertEqual(result.tool_calls, 0)

    def test_nested_formats_protected_paths_and_contents_not_opened(self):
        (self.root / "reports").mkdir()
        for name in ("reports/Plan.XLSX", "legacy.xls", "macro.xlsm", "table.csv", "table.tsv", "other.ods",
                     "secret.xlsx", ".hidden.xlsx", "ordinary.txt"):
            (self.root / name).write_bytes(b"Invalid content")
        (self.root / "data").mkdir()
        (self.root / "data/private.xlsx").write_bytes(b"ignored")
        with patch.object(Path, "open", side_effect=AssertionError("Discovery must not open contents")):
            data = discovery.discover_spreadsheets(self.root)
        names = {item["path"] for item in data["files"]}
        self.assertEqual(names, {"reports/Plan.XLSX", "legacy.xls", "macro.xlsm", "table.csv", "table.tsv", "other.ods"})
        self.assertTrue(data["complete"])
        self.assertEqual(sum(item["xlsx_preview"] for item in data["files"]), 1)

    def test_caps_do_not_claim_a_complete_or_empty_inventory(self):
        (self.root / "a.xlsx").touch()
        (self.root / "b.xlsx").touch()
        with patch.object(discovery, "MAX_RESULTS", 1):
            data = discovery.discover_spreadsheets(self.root)
        self.assertEqual(len(data["files"]), 1)
        self.assertFalse(data["complete"])
        with patch.object(discovery, "MAX_ENTRIES", 0):
            result = run_task("List spreadsheets", Mock(), project=self.project, policy=self.policy, capability='list_spreadsheets')
        self.assertEqual(result.status, "partial")
        self.assertIn("scanned portion", result.text)
        self.assertIn("incomplete", result.text)

    def test_permission_errors_are_reported_as_incomplete(self):
        with patch.object(discovery.os, "scandir", side_effect=PermissionError("Denied")):
            data = discovery.discover_spreadsheets(self.root)
        self.assertFalse(data["complete"])

    def test_empty_folder_has_concrete_listing_evidence(self):
        result = run_task("List spreadsheets", Mock(), project=self.project, policy=self.policy, capability='list_spreadsheets')
        self.assertEqual(result.status, "completed")
        self.assertIn("No permitted spreadsheet filenames", result.text)

    def test_discovery_does_not_widen_source_file_readers(self):
        (self.root / "test.xlsx").touch()
        tool = next(t for t in create_project_tools(str(self.root)) if t.name == "list_project_files")
        result = tool.invoke(dict(name=tool.name, args={}, id="listing", type="tool_call"))
        self.assertNotIn("test.xlsx", result.artifact["files"])

    def test_general_workspace_discovery_and_disable_switch(self):
        (self.root / "workspace.xlsx").touch()
        with patch("coordinator.WORKSPACE", self.root):
            result = run_task("List spreadsheets", Mock(), policy=Policy(), capability='list_spreadsheets')
            denied = run_task("List spreadsheets", Mock(), policy=Policy(workspace_read=False), capability='list_spreadsheets')
        self.assertIn("workspace.xlsx", result.text)
        self.assertEqual(denied.status, "needs_permission")

    def test_budget_is_still_enforced(self):
        result = run_task("List spreadsheets", Mock(), project=self.project, policy=self.policy, budget=Budget(max_tools=0), capability='list_spreadsheets')
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.receipts[0].status, "denied")


if __name__ == "__main__":
    unittest.main()
