import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from capabilities import Budget, Effect, Policy, ToolRegistry
from coordinator import choose_capability, run_task
from main import resolve_project
import memory
from tools import calculator


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = dict(id=1, name="Example", description="A project", root_path=str(self.root))

    def test_calculation_needs_no_planner_reviewer_or_model(self):
        model = Mock()
        result = run_task("(125 * 48) + 375", model)
        self.assertEqual(result.text, "6375")
        self.assertEqual((result.status, result.verification), ("completed", "tool_result"))
        self.assertEqual((result.model_calls, result.tool_calls), (0, 1))
        model.invoke.assert_not_called()
        model.bind_tools.assert_not_called()

    def test_failed_calculation_is_not_verified(self):
        result = run_task("1 / 0", Mock())
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.verification, "unverified")
        self.assertFalse(result.receipts[0].artifact["ok"])

    def test_general_answer_has_one_model_call_and_no_truth_certificate(self):
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.return_value = AIMessage(content="Paris.")
        result = run_task("What is the capital of France?", model)
        self.assertEqual(result.text, "Paris.")
        self.assertEqual((result.model_calls, result.verification), (1, "unverified"))
        model.with_structured_output.assert_not_called()

    def test_final_answer_excludes_thinking_and_truncated_drafts(self):
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.return_value = AIMessage(content="internal draft</think>Paris.")
        self.assertEqual(run_task("Capital of France?", model).text, "Paris.")
        model.invoke.return_value = AIMessage(content="unfinished draft", response_metadata={"done_reason": "length"})
        result = run_task("Capital of France?", model)
        self.assertEqual(result.status, "partial")
        self.assertNotIn("unfinished draft", result.text)

    def test_argument_generation_consumes_the_shared_model_budget(self):
        model = Mock()
        model.bind_tools.return_value = model
        selected = AIMessage(content="", tool_calls=[dict(name="calculator", args={}, id="selected")],
                             additional_kwargs={"argument_generation_required": True})
        model.invoke.side_effect = [selected, AIMessage(content="4")]
        model.generate_arguments.return_value = AIMessage(content="", tool_calls=[
            dict(name="calculator", args={"expression": "2+2"}, id="selected")])
        result = run_task("Please work out a sum", model, capability="general", budget=Budget(max_models=3))
        self.assertEqual((result.model_calls, result.tool_calls), (3, 1))
        self.assertEqual(result.text, "4")
        model.invoke.side_effect = [selected]
        model.generate_arguments.reset_mock()
        result = run_task("Please work out a sum", model, capability="general", budget=Budget(max_models=1))
        self.assertEqual((result.model_calls, result.tool_calls), (1, 0))
        model.generate_arguments.assert_not_called()

    def test_generation_fallback_consumes_budget_and_cannot_reset_it(self):
        model = Mock()
        model.bind_tools.return_value = model
        incomplete = AIMessage(content="", response_metadata={"done_reason": "length"},
                               additional_kwargs={"retry_without_reasoning": True})
        model.invoke.side_effect = [incomplete, AIMessage(content="Hello.")]
        result = run_task("Hello", model, capability="general", budget=Budget(max_models=2))
        self.assertEqual((result.model_calls, result.tool_calls, result.text), (2, 0, "Hello."))
        self.assertFalse(model.invoke.call_args.kwargs["reasoning"])
        model.invoke.side_effect = [incomplete]
        result = run_task("Hello", model, capability="general", budget=Budget(max_models=1))
        self.assertEqual((result.model_calls, result.tool_calls, result.status), (1, 0, "partial"))

    def test_generic_spreadsheet_and_text_requests_are_not_source_tasks(self):
        for task in ("Inspect my spreadsheet", "Summarise notes.txt", "What is a Python dictionary?", "Research cats"):
            self.assertEqual(choose_capability(task), "general")
        self.assertEqual(choose_capability("Read main.py"), "general")
        self.assertEqual(choose_capability("Read coordinator.py. Explain the agent and execute functions."), "general")
        self.assertEqual(choose_capability("Write a poem about main.py"), "general")

    def test_mixed_request_is_not_silently_reduced_to_calculation(self):
        self.assertEqual(choose_capability("Calculate 2 + 2 and email it to Alice"), "general")

    def test_project_selection_does_not_grant_file_access(self):
        model = Mock()
        with patch("coordinator.create_project_tools") as factory:
            result = run_task("Inspect main.py", model, project=self.project, capability='inspect_source')
        self.assertEqual(result.status, "needs_permission")
        factory.assert_not_called()
        model.invoke.assert_not_called()
        self.assertEqual(result.tool_calls, 0)

    def test_missing_project_requests_clarification_without_model_call(self):
        result = run_task("Read main.py", Mock(), capability='inspect_source')
        self.assertEqual(result.status, "needs_input")
        self.assertEqual(result.model_calls, 0)

    def test_scope_grant_is_bound_to_one_root(self):
        other = self.root / "other"
        other.mkdir()
        policy = Policy(project_read_roots=frozenset([str(other)]))
        result = run_task("Read main.py", Mock(), project=self.project, policy=policy, capability='inspect_source')
        self.assertEqual(result.status, "needs_permission")

    def test_source_evidence_remains_distinct_from_verified_interpretation(self):
        from source_workflow import SourceAnswer, SourcePoint
        (self.root / "main.py").write_text("def route():\n    return 'executor'\n", encoding="utf-8")
        model = Mock()
        model.with_structured_output.return_value = model
        model.invoke.return_value = SourceAnswer(points=[
            SourcePoint(explanation="Returns executor", file="main.py", line=2)], limitations=[])
        result = run_task("Read main.py", model, project=self.project,
            policy=Policy(project_read_roots=frozenset([str(self.root)])), capability='inspect_source')
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.verification, "source_evidence")
        self.assertIn("[main.py:2]", result.text)
        self.assertIn("not been independently verified", result.text)
        self.assertEqual(result.model_calls, 1)

    def test_unknown_future_capability_does_not_fake_work(self):
        result = run_task("Edit my workbook", Mock(), capability="spreadsheet")
        self.assertEqual(result.status, "unsupported")
        self.assertEqual(result.tool_calls, 0)

    def test_general_agent_receives_real_calculator_receipt(self):
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.side_effect = [AIMessage(content="", tool_calls=[
            dict(name="calculator", args={"expression": "2 + 2"}, id="c1", type="tool_call")]),
            AIMessage(content="The calculation returned 4.")]
        result = run_task("Use the calculator for two plus two", model)
        self.assertEqual(result.receipts[0].artifact["value"], "4")
        tool_message = model.invoke.call_args.args[0][-1]
        self.assertEqual(tool_message.tool_call_id, "c1")
        self.assertEqual(result.verification, "unverified")

    def test_model_cannot_invoke_hidden_write_or_command_tools(self):
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.return_value = AIMessage(content="", tool_calls=[
            dict(name="run_shell", args={"command": "anything"}, id="bad", type="tool_call")])
        result = run_task("Help with a task", model)
        self.assertEqual(result.receipts[0].status, "denied")
        self.assertEqual(result.tool_calls, 0)
        self.assertEqual(result.status, "partial")

    def test_model_exception_preserves_executed_receipts(self):
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.side_effect = [AIMessage(content="", tool_calls=[
            dict(name="calculator", args={"expression": "1+1"}, id="c", type="tool_call")]), RuntimeError("offline")]
        result = run_task("Use calculator for one plus one", model)
        self.assertEqual(result.status, "failed")
        self.assertEqual(len(result.receipts), 1)
        self.assertEqual(result.receipts[0].content, "2")

    def test_model_budget_stops_loop(self):
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.return_value = AIMessage(content="", tool_calls=[
            dict(name="calculator", args={"expression": "1+1"}, id="c", type="tool_call")])
        result = run_task("Use calculator repeatedly", model, budget=Budget(max_models=2))
        self.assertEqual(result.model_calls, 2)
        self.assertEqual(result.status, "partial")

    def test_project_ambiguity_is_not_treated_as_general_or_active_project(self):
        second = dict(id=2, name="BudgetApp")
        selected, error = resolve_project("Compare Example and BudgetApp", [self.project, second])
        self.assertIsNone(selected)
        self.assertIsNone(error)
        self.assertEqual(resolve_project("capital of France", [self.project]), (None, None))
        self.assertEqual(resolve_project("", [self.project], explicit="Example")[0], self.project)

    def test_audit_history_does_not_become_verified_memory(self):
        database = self.root / "test.db"
        result = run_task("2 + 2", Mock())
        with patch.object(memory, "DB_PATH", database):
            memory.init_database()
            memory.save_task(1, "unsupported previous task", "invented", False)
            memory.save_run(None, "2+2", result)
            self.assertEqual(memory.get_recent_tasks(1), [])
            with closing(sqlite3.connect(database)) as conn:
                row = conn.execute("SELECT status, verification FROM task_runs").fetchone()
                receipt = json.loads(conn.execute("SELECT receipt_json FROM tool_events").fetchone()[0])
        self.assertEqual(row, ("completed", "tool_result"))
        self.assertEqual(receipt["artifact"]["value"], "4")
        self.assertEqual(receipt["arguments"]["expression"], "2 + 2")


class PermissionTests(unittest.TestCase):
    def test_effectful_tool_is_denied_even_if_registered_and_requested(self):
        calls = []

        @tool
        def write_document(text: str) -> str:
            """Write a document (test double)."""
            calls.append(text)
            return "written"

        registry = ToolRegistry()
        registry.register(write_document, Effect.FILE_WRITE)
        receipt = registry.call("write_document", {"text": "untrusted"}, Policy(), Budget())
        self.assertEqual(receipt.status, "denied")
        self.assertEqual(calls, [])
        self.assertEqual(registry.available(Policy()), [])

    def test_oversized_batch_executes_nothing_and_resolves_ids(self):
        registry = ToolRegistry()
        registry.register(calculator, Effect.COMPUTE)
        budget = Budget(max_tools=1)
        calls = [dict(name="calculator", args={"expression": "1+1"}, id=str(index)) for index in range(2)]
        receipts = registry.call_batch(calls, Policy(), budget)
        self.assertEqual(budget.tools, 0)
        self.assertEqual([r.call_id for r in receipts], ["0", "1"])
        self.assertTrue(all(r.status == "denied" for r in receipts))

    def test_unknown_effect_classification_is_rejected(self):
        with self.assertRaises(ValueError):
            ToolRegistry().register(calculator, "harmless")


if __name__ == "__main__":
    unittest.main()
