"""Supported source specialist regressions; no Ollama or personal registry."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from capabilities import Budget, Policy, ToolRegistry, Effect
from coordinator import run_task
from project_tools import create_project_tools
from source_helpers import SourceAnswer, SourcePoint


class InspectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "main.py").write_text("def route():\n    return 'planner'\n", encoding="utf-8")
        (self.root / "memory.py").write_text("# SQLite project memory\n", encoding="utf-8")
        self.project = dict(id=1, name="Example", description="test", summary="", resources=[], root_path=str(self.root))
        self.tools = {tool.name: tool for tool in create_project_tools(str(self.root))}
        self.policy = Policy(project_read_roots=frozenset([str(self.root)]))

    def call(self, name="read_project_file", args=None, ident="read-1"):
        return dict(name=name, args=args or {"relative_path": "main.py"}, id=ident, type="tool_call")

    def read(self, path, **kwargs):
        return self.tools["read_project_file"].invoke(self.call(args={"relative_path": path, **kwargs}))

    def run_source(self, task, model=None, **options):
        return run_task(task, model or Mock(), project=self.project, policy=self.policy,
                        capability="inspect_source", **options)

    def test_explicit_specialist_reads_named_files_without_model_tool_selection(self):
        model = Mock()
        model.with_structured_output.return_value = model
        model.invoke.side_effect = [SourceAnswer(points=[point], limitations=[]) for point in [
            SourcePoint(explanation="Routing returns planner", file="main.py", line=2),
            SourcePoint(explanation="Memory comment", file="memory.py", line=1)]]
        result = self.run_source("Read main.py and memory.py", model)
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.verification, "source_evidence")
        self.assertEqual(result.tool_calls, 2)
        self.assertEqual({r.artifact["path"] for r in result.receipts}, {"main.py", "memory.py"})
        model.bind_tools.assert_not_called()

    def test_missing_source_returns_partial_evidence_without_truth_approval(self):
        result = self.run_source("Read missing.py")
        self.assertEqual(result.status, "partial")
        self.assertIn("missing.py", result.text)
        self.assertNotEqual(result.verification, "approved")

    def test_unsupported_explanation_falls_back_to_actual_source(self):
        model = Mock()
        model.with_structured_output.return_value = model
        model.invoke.return_value = SourceAnswer(points=[SourcePoint(
            explanation="Invented architecture claim", file="other.py", line=999)], limitations=[])
        result = self.run_source("Read main.py", model)
        self.assertEqual(result.status, "partial")
        self.assertIn("return 'planner'", result.text)
        self.assertNotIn("Invented architecture claim", result.text)

    def test_registry_rejects_entire_oversized_batch_and_resolves_ids(self):
        registry = ToolRegistry()
        registry.register(self.tools["read_project_file"], Effect.PROJECT_READ, str(self.root))
        budget = Budget(max_tools=1)
        receipts = registry.call_batch([self.call(ident=str(i)) for i in range(2)], self.policy, budget)
        self.assertEqual(budget.tools, 0)
        self.assertEqual({r.call_id for r in receipts}, {"0", "1"})
        self.assertTrue(all(r.status != "succeeded" for r in receipts))

    def test_bad_arguments_and_unknown_tools_resolve_ids(self):
        registry = ToolRegistry()
        registry.register(self.tools["read_project_file"], Effect.PROJECT_READ, str(self.root))
        receipts = registry.call_batch([self.call(args={"wrong": True}), self.call("unknown", ident="unknown")],
                                      self.policy, Budget())
        self.assertEqual({r.call_id for r in receipts}, {"read-1", "unknown"})
        self.assertTrue(all(r.status != "succeeded" for r in receipts))

    def test_unselected_or_unapproved_specialist_does_not_read(self):
        for project, policy in [(None, self.policy), (self.project, Policy())]:
            result = run_task("Read main.py", Mock(), project=project, policy=policy, capability="inspect_source")
            self.assertEqual(result.tool_calls, 0)
            self.assertFalse(result.receipts)

    def test_traversal_secrets_ignored_dirs_binary_and_missing_files(self):
        (self.root / "credentials.json").write_text("private", encoding="utf-8")
        (self.root / ".env.txt").write_text("private", encoding="utf-8")
        (self.root / ".VENV").mkdir()
        (self.root / ".VENV" / "hidden.py").write_text("private", encoding="utf-8")
        (self.root / "binary.py").write_bytes(b"a\x00b")
        for path in ("../outside.py", str(self.root / "main.py"), "credentials.json",
                     ".env.txt", ".VENV/hidden.py", "binary.py", "missing.py", "main.py:stream"):
            with self.subTest(path=path):
                self.assertFalse(self.read(path).artifact["ok"])
                result = self.tools["inspect_python_file"].invoke(
                    self.call("inspect_python_file", {"relative_path": path, "query": "routing"}))
                self.assertFalse(result.artifact["ok"])
        listing = self.tools["list_project_files"].invoke({})
        self.assertNotIn("hidden.py", listing)
        self.assertNotIn("credentials.json", listing)

    def test_project_isolation_and_general_workspace_reader(self):
        second = self.root / "second"
        second.mkdir()
        (second / "main.py").write_text("# second project", encoding="utf-8")
        read = {t.name: t for t in create_project_tools(str(second))}["read_project_file"]
        result = read.invoke(self.call())
        self.assertIn("second project", result.content)
        self.assertFalse(read.invoke(self.call(args={"relative_path": "../memory.py"})).artifact["ok"])


    def test_line_ranges_and_truncation_are_explicit(self):
        (self.root / "long.py").write_text("# " + "x" * 100 + "\n" + "line\n" * 200, encoding="utf-8")
        result = self.read("long.py", start_line=50, end_line=60)
        self.assertEqual(result.artifact["start_line"], 50)
        self.assertEqual(result.artifact["end_line"], 60)
        self.assertFalse(result.artifact["complete"])
        self.assertIn("partial", result.content)
        self.assertFalse(self.read("long.py", end_line=121).artifact["ok"])
