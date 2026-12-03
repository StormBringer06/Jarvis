"""Operational diagnostics never store model content, tokens or tool arguments."""
from dataclasses import asdict
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from langchain_core.messages import AIMessage

from capabilities import Budget, Policy
from coordinator import run_task
from diagnostics import model_step
from local_model import LocalAgentModel
import memory
from records import TaskResult
from sessions import ChatSession


class DiagnosticTests(unittest.TestCase):
    def model(self, *responses):
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.side_effect = list(responses)
        return model

    def test_argument_exhaustion_retains_selected_tool_and_earlier_receipt(self):
        read = AIMessage(content="", tool_calls=[dict(name="calculator", args={"expression": "2+2"}, id="read")])
        selected = AIMessage(content="", tool_calls=[dict(name="calculator", args={}, id="select")],
                             additional_kwargs={"argument_generation_required": True})
        model = self.model(read, selected)
        model.generate_arguments.return_value = AIMessage(content="", response_metadata={"done_reason": "length"})
        result = run_task("Calculate two examples", model)
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.model_calls, 3)
        self.assertEqual(result.receipts[0].content, "4")
        event = result.diagnostics[-1]
        self.assertEqual((event.stage, event.outcome, event.selected_tool),
                         ("argument_generation", "generation_exhausted", "calculator"))

    def test_argument_step_blocked_by_shared_budget_is_reported(self):
        selected = AIMessage(content="", tool_calls=[dict(name="calculator", args={}, id="select")],
                             additional_kwargs={"argument_generation_required": True})
        model = self.model(selected)
        result = run_task("Calculate an example", model, budget=Budget(max_models=1))
        self.assertEqual(result.model_calls, 1)
        model.generate_arguments.assert_not_called()
        self.assertEqual((result.diagnostics[-1].stage, result.diagnostics[-1].outcome),
                         ("argument_generation", "budget_exhausted"))

    def test_final_answer_exhaustion_and_retry_are_distinct(self):
        exhausted = AIMessage(content="", response_metadata={"done_reason": "length"},
                              additional_kwargs={"retry_without_reasoning": True})
        model = self.model(exhausted, AIMessage(content="Unfinished", response_metadata={"done_reason": "length"}))
        result = run_task("Explain a concept", model)
        self.assertEqual(result.model_calls, 2)
        self.assertEqual([e.stage for e in result.diagnostics], ["action_selection", "final_answer"])
        self.assertTrue(result.diagnostics[-1].retry)
        self.assertNotIn("Unfinished", result.text)

    def test_transport_failure_on_last_call_is_not_budget_exhaustion(self):
        events = []
        with self.assertRaises(RuntimeError):
            model_step(Budget(max_models=1), events, "action_selection",
                       Mock(side_effect=RuntimeError("private exception text")))
        self.assertEqual(events[0].outcome, "failed")
        self.assertNotIn("private", json.dumps(asdict(events[0])))

    def test_diagnostics_allowlist_metadata_and_exclude_content(self):
        reply = AIMessage(content="private answer", additional_kwargs={"reasoning_content": "private reasoning"},
                          response_metadata={"done_reason": "stop", "secret": "private metadata"},
                          usage_metadata={"input_tokens": 12, "output_tokens": 3, "total_tokens": 15})
        result = run_task("private request", self.model(reply))
        data = json.dumps([asdict(e) for e in result.diagnostics])
        self.assertNotIn("private", data)
        self.assertEqual((result.diagnostics[0].input_tokens, result.diagnostics[0].output_tokens), (12, 3))

    def test_adapter_preserves_usage_and_reports_invalid_action(self):
        chat = Mock(model="qwen3:4b")
        chat.bind.return_value = chat
        chat.invoke.return_value = AIMessage(content='{"action":"answer","arguments":{},"text":"Hello","objective":"greet"}',
            response_metadata={"done_reason": "stop"},
            usage_metadata={"input_tokens": 15, "output_tokens": 8, "total_tokens": 23})
        result = run_task("Hello", LocalAgentModel(chat), policy=Policy(workspace_read=False))
        self.assertEqual(result.diagnostics[0].output_tokens, 8)
        chat.invoke.return_value = AIMessage(content="invalid JSON with private content")
        result = run_task("Hello", LocalAgentModel(chat))
        self.assertEqual(result.diagnostics[0].outcome, "invalid_output")
        self.assertNotIn("private", json.dumps(asdict(result.diagnostics[0])))


class PersistentDiagnosticTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        database = patch.object(memory, "DB_PATH", self.root / "test.db")
        database.start()
        self.addCleanup(database.stop)
        memory.init_database()
        self.project_id = memory.register_project("Fixture", "Test", self.root)
        self.chat = Mock(model="qwen3:4b")
        self.chat.bind.return_value = self.chat
        self.session = ChatSession(LocalAgentModel(self.chat), workspace_read=False)

    def test_context_exhaustion_persists_without_tool_receipts(self):
        self.chat.invoke.return_value = AIMessage(content="private draft", response_metadata={"done_reason": "length"})
        result = self.session.run_turn("Work on my notes")
        self.assertEqual(result.status, "needs_input")
        self.assertFalse(result.receipts)
        events = memory.session_model_events(self.session.session_id)
        self.assertEqual((events[0]["stage"], events[0]["outcome"]), ("context_selection", "generation_exhausted"))
        self.assertNotIn("private", json.dumps(events))

    def test_invalid_registered_context_is_recorded_as_invalid(self):
        model = Mock()
        model.select_context.return_value = dict(action="project", project_id=9999, text="")
        session = ChatSession(model, workspace_read=False)
        result = session.run_turn("Use the project")
        self.assertEqual(result.diagnostics[0].outcome, "invalid_output")
        model.invoke.assert_not_called()

    def test_migration_preserves_old_runs_and_events_are_chat_scoped(self):
        memory.save_session_turn(self.session.session_id, None, "old", TaskResult("general", "answered", "unverified", "Old answer"))
        with memory.connect() as conn:
            conn.execute("DROP TABLE model_events")
        memory.init_database()
        self.assertEqual(memory.session_model_events(self.session.session_id), [])
        self.chat.invoke.return_value = AIMessage(content='{"context":"general","text":""}')
        # Invalid action JSON after context is sufficient to exercise persistence.
        result = self.session.run_turn("A general question")
        self.assertEqual(result.diagnostics[0].stage, "context_selection")
        other = ChatSession(Mock(), mode="general")
        self.assertEqual(memory.session_model_events(other.session_id), [])
        memory.delete_session(self.session.session_id)
        with memory.connect() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM model_events").fetchone()[0], 0)
        self.assertIsNotNone(memory.get_session(other.session_id))


if __name__ == "__main__":
    unittest.main()
