"""Offline regressions: no Ollama requests and no production database writes."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from langchain_core.messages import AIMessage, ToolMessage

import source_workflow as main
from project_tools import create_project_tools


class InspectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "main.py").write_text("def route():\n    return 'planner'\n", encoding="utf-8")
        (self.root / "memory.py").write_text("# SQLite project memory\n", encoding="utf-8")
        self.project = dict(id=1, name="Example", description="test", summary="", root_path=str(self.root))
        self.tools = {tool.name: tool for tool in create_project_tools(str(self.root))}
        self.get_project = patch.object(main, "get_project", return_value=self.project)
        self.get_project.start()
        self.addCleanup(self.get_project.stop)

    def state(self, task="Read main.py and memory.py"):
        state = main.initial_state(task, 1, inspect_sources=True)
        state["project_id"] = 1
        return state

    def call(self, name="read_project_file", args=None, ident="read-1"):
        return dict(name=name, args=args or {"relative_path": "main.py"},
                    id=ident, type="tool_call")

    def read(self, path, **kwargs):
        return self.tools["read_project_file"].invoke(self.call(args={"relative_path": path, **kwargs}))

    def test_deterministic_reads_do_not_depend_on_model_tool_selection(self):
        state = self.state()
        state.update(main.inspect_requested_files(state))
        self.assertEqual(state["tool_calls"], 2)
        self.assertEqual({r["path"] for r in main.successful_project_reads(state["messages"])},
                         {"main.py", "memory.py"})

    def test_listing_and_fabricated_text_do_not_count_as_reads(self):
        call = self.call("list_project_files", {})
        messages = [AIMessage(content="", tool_calls=[call]),
                    ToolMessage(content="main.py", tool_call_id=call["id"])]
        self.assertEqual(main.successful_project_reads(messages), [])
        messages[0] = AIMessage(content="", tool_calls=[self.call()])
        messages[1] = ToolMessage(content="Successfully read main.py", tool_call_id="read-1")
        self.assertEqual(main.successful_project_reads(messages), [])

    def test_every_named_file_required_before_model_review(self):
        state = self.state("Read main.py and missing.py")
        state.update(main.inspect_requested_files(state))
        with patch.object(main, "review_llm") as review:
            update = main.reviewer(state)
        review.invoke.assert_not_called()
        self.assertFalse(update["approved"])
        self.assertIn("missing.py", update["feedback"])

    def test_budget_rejects_entire_batch_and_resolves_every_id(self):
        state = self.state()
        calls = [self.call(ident=str(i)) for i in range(2)]
        state.update(tool_calls=main.MAX_TOOL_CALLS - 1,
                     messages=[AIMessage(content="", tool_calls=calls)])
        with patch.object(main, "get_tools_for_state") as get_tools:
            update = main.run_tools(state)
        get_tools.assert_not_called()
        self.assertEqual(update["tool_calls"], main.MAX_TOOL_CALLS - 1)
        self.assertEqual(update["rejected_tool_calls"], 2)
        self.assertTrue(update["budget_exhausted"])
        self.assertEqual({m.tool_call_id for m in update["messages"][1:]}, {"0", "1"})
        self.assertTrue(all(m.status == "error" for m in update["messages"][1:]))

    def test_bad_arguments_and_unknown_tools_still_resolve_ids(self):
        state = self.state()
        state["messages"] = [AIMessage(content="", tool_calls=[
            self.call(args={"wrong_argument": True}), self.call("nonexistent", ident="unknown")])]
        update = main.run_tools(state)
        self.assertEqual(update["tool_calls"], 1)
        self.assertEqual(update["rejected_tool_calls"], 1)
        self.assertTrue(all(m.status == "error" for m in update["messages"][1:]))

    def test_retry_keeps_read_evidence(self):
        state = self.state()
        state.update(main.inspect_requested_files(state))
        before = main.successful_project_reads(state["messages"])
        state["messages"].append(AIMessage(content="Needs improvement"))
        state["feedback"] = "Give line references"
        state.update(main.reset_attempt(state))
        self.assertEqual(main.successful_project_reads(state["messages"]), before)

    def test_general_task_and_unselected_project_do_not_read_files(self):
        state = main.initial_state("What is the capital of France?")
        with patch.object(main, "get_tools_for_state") as tools:
            self.assertEqual(main.inspect_requested_files(state), {})
            self.assertFalse(main.needs_project_inspection(state))
            state["user_request"] = "Inspect main.py"
            state["inspect_sources"] = True
            self.assertEqual(main.inspect_requested_files(state), {})
        tools.assert_not_called()
        with patch.object(main, "review_llm") as review:
            self.assertFalse(main.reviewer(state)["approved"])
        review.invoke.assert_not_called()

    def test_explicit_project_bypasses_classifier(self):
        with patch.object(main, "select_project") as classifier:
            self.assertEqual(main.context_router(self.state())["project_id"], 1)
        classifier.assert_not_called()

    def test_general_workspace_reader_does_not_require_project_source_reads(self):
        state = main.initial_state("Read notes.txt using the read_file tool and summarise it")
        self.assertFalse(main.needs_project_inspection(state))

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
        self.assertNotIn("read_file", {t.name for t in main.get_tools_for_state(self.state())})

    def test_line_ranges_and_truncation_are_explicit(self):
        (self.root / "long.py").write_text("# " + "x" * 100 + "\n" + "line\n" * 200, encoding="utf-8")
        result = self.read("long.py", start_line=50, end_line=60)
        self.assertEqual(result.artifact["start_line"], 50)
        self.assertEqual(result.artifact["end_line"], 60)
        self.assertFalse(result.artifact["complete"])
        self.assertIn("partial", result.content)
        self.assertFalse(self.read("long.py", end_line=121).artifact["ok"])
        state = self.state("Read long.py")
        state["messages"] = [AIMessage(content="", tool_calls=[self.call(args={"relative_path": "long.py"})]), result]
        self.assertIn("(partial)", main.finalize(state)["result"])

    def test_graph_reads_even_when_executor_never_requests_tools(self):
        model = Mock()
        model.with_structured_output.return_value = model
        model.invoke.side_effect = [main.SourceAnswer(points=[point], limitations=["Static evidence only."])
            for point in [main.SourcePoint(explanation="Routing returns planner", file="main.py", line=2),
                          main.SourcePoint(explanation="Memory module comment", file="memory.py", line=1)]]
        model.bind_tools.return_value = model
        with patch.object(main, "llm", model), patch.object(main, "get_recent_tasks", return_value=[]), \
             patch.object(main, "review_llm") as review:
            review.invoke.return_value = main.ReviewDecision(approved=True, feedback="Supported")
            result = main.app.invoke(main.initial_state("Read main.py and memory.py", 1, inspect_sources=True))
        self.assertEqual(result["tool_calls"], 2)
        self.assertTrue(result["approved"])
        self.assertIn("Source coverage:", result["result"])
        self.assertIn("route", str(review.invoke.call_args))

    def test_exhausted_model_cannot_restart_tool_loop(self):
        state = self.state()
        state["budget_exhausted"] = True
        model = Mock()
        model.invoke.return_value = AIMessage(content="", tool_calls=[self.call()])
        with patch.object(main, "llm", model):
            update = main.executor(state)
        self.assertFalse(update["messages"][-1].tool_calls)


if __name__ == "__main__":
    unittest.main()
