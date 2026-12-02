"""Attachment names are context; actual reads remain separately scoped."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from capabilities import Policy
from coordinator import run_task
from file_discovery import create_discovery_tools
from langchain_core.messages import AIMessage
from resource_inventory import resource_inventory, render_resource_inventory


class ResourceInventoryTests(unittest.TestCase):
    def test_inventory_uses_registration_metadata_without_opening_files(self):
        resources = [dict(id=7, path="C:/private/reports/test.xlsx", kind="file")]
        with patch("pathlib.Path.open", side_effect=AssertionError("Opened contents")), \
                patch("pathlib.Path.stat", side_effect=AssertionError("Accessed a file")):
            data = resource_inventory(resources)
            text = render_resource_inventory(resources)
        self.assertEqual(data["resources"][0]["relative_path"], "test.xlsx")
        self.assertEqual(data["resources"][0]["tool_prefix"], "attached_7")
        self.assertNotIn("private", text)
        self.assertFalse(data["contents_opened"])

    def test_large_inventory_marks_truncation(self):
        resources = [dict(id=i, path=f"C:/files/report{i}.xlsx", kind="file") for i in range(100)]
        self.assertFalse(resource_inventory(resources)["complete"])
        self.assertIn("incomplete", render_resource_inventory(resources))

    def test_single_file_discovery_never_scans_or_includes_siblings(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "chosen.xlsx"
            path.write_bytes(b"Filename discovery does not parse workbook contents")
            (root / "sibling.xlsx").write_bytes(b"Must not be exposed")
            selected = create_discovery_tools(str(path), tool_prefix="attached_7", single_file=True)[0]
            with patch("file_discovery.os.scandir", side_effect=AssertionError("Scanned sibling files")):
                result = selected.invoke(dict(name=selected.name, args={}, id="single", type="tool_call"))
            self.assertEqual([item["path"] for item in result.artifact["files"]], ["chosen.xlsx"])
            self.assertNotIn("sibling", result.content)
            path.unlink()
            with self.assertRaises(ValueError):
                selected.invoke({})

    def test_attachment_read_does_not_require_main_folder_permission(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            main = root / "project"
            main.mkdir()
            path = root / "reference.txt"
            path.write_text("Scoped evidence", encoding="utf-8")
            project = dict(name="Fixture", description="Fixture", root_path=str(main),
                           resources=[dict(id=7, path=str(path), kind="file")])
            model = Mock()
            model.bind_tools.return_value = model
            model.invoke.side_effect = [AIMessage(content="", tool_calls=[dict(
                name="attached_7_read_project_file", args={"relative_path": path.name}, id="read")]),
                AIMessage(content="Scoped evidence")]
            result = run_task("Read the attachment", model, project=project,
                policy=Policy(project_read_roots=frozenset([str(path)])), capability="general")
            self.assertEqual(result.receipts[0].status, "succeeded")
            self.assertEqual(result.receipts[0].name, "attached_7_read_project_file")


if __name__ == "__main__":
    unittest.main()
