"""Progress and cancellation never expose generated drafts/private reasoning."""
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.tools import tool

from capabilities import Budget, Policy
from diagnostics import ModelCancelled, model_step
from local_model import LocalAgentModel


@tool
def compose_fixture(content: str) -> str:
    """Compose a complete fixture output."""
    return content


class ModelStreamingTests(unittest.TestCase):
    def setUp(self):
        self.chat = Mock(model="qwen3:4b")
        self.chat.bind.return_value = self.chat
        self.gate = SimpleNamespace(cancelled=False, progress=Mock())
        self.policy = Policy(permission_gate=self.gate)
        self.model = LocalAgentModel(self.chat).for_task(self.policy).bind_tools([compose_fixture])
        self.selected = AIMessage(content="", tool_calls=[dict(name="compose_fixture", args={}, id="selected")])

    def test_complete_content_is_assembled_and_only_host_progress_is_reported(self):
        self.chat.stream.return_value = iter([
            AIMessageChunk(content='{"content":', additional_kwargs={"reasoning_content": "PRIVATE-DRAFT"}),
            AIMessageChunk(content='"Complete report."}', response_metadata={"done_reason": "stop"},
                usage_metadata=dict(input_tokens=10, output_tokens=20, total_tokens=30))])
        with patch.object(compose_fixture, "metadata", {"requires_composition": True}), \
                patch("local_model.monotonic", side_effect=[0, 0, 3, 6]):
            result = self.model.generate_arguments([HumanMessage(content="Create the full report")], self.selected)
        self.assertEqual(result.tool_calls[0]["args"], {"content": "Complete report."})
        self.assertEqual(result.usage_metadata["output_tokens"], 20)
        progress = str(self.gate.progress.call_args_list)
        self.assertIn("composing", progress)
        self.assertIn("seconds elapsed", progress)
        self.assertNotIn("PRIVATE-DRAFT", progress)
        self.assertNotIn("Complete report.", progress)
        self.assertNotIn("reasoning_content", result.additional_kwargs)

    def test_cancel_closes_stream_and_is_a_distinct_diagnostic_outcome(self):
        closed = Event()
        def chunks():
            try:
                yield AIMessageChunk(content='{"content":')
                self.gate.cancelled = True
                yield AIMessageChunk(content='"UNFINISHED"}')
            finally:
                closed.set()
        self.chat.stream.return_value = chunks()
        events = []
        with self.assertRaises(ModelCancelled):
            model_step(Budget(), events, "argument_generation",
                lambda: self.model.generate_arguments([HumanMessage(content="Create a report")], self.selected),
                selected_tool="compose_fixture")
        self.assertTrue(closed.is_set())
        self.assertEqual(events[0].outcome, "cancelled")
        self.assertEqual(events[0].selected_tool, "compose_fixture")
        self.assertNotIn("UNFINISHED", str(events))

    def test_length_exhaustion_never_returns_a_partial_tool_payload(self):
        self.chat.stream.return_value = iter([AIMessageChunk(content='{"content":"partial',
            response_metadata={"done_reason": "length"})])
        result = self.model.generate_arguments([HumanMessage(content="Create a report")], self.selected)
        self.assertFalse(result.tool_calls)
        self.assertEqual(result.content, "")
        self.assertEqual(result.response_metadata["done_reason"], "length")

    def test_task_callbacks_are_isolated_when_binding_tools(self):
        shared = LocalAgentModel(self.chat, composition_reasoning=False)
        other_gate = SimpleNamespace(cancelled=False, progress=Mock())
        first = shared.for_task(self.policy).bind_tools([compose_fixture])
        second = shared.for_task(Policy(permission_gate=other_gate)).bind_tools([compose_fixture])
        self.assertIsNone(shared._policy)
        self.assertIs(first._policy.permission_gate, self.gate)
        self.assertIs(second._policy.permission_gate, other_gate)
        self.assertFalse(first.composition_reasoning)

    def test_valid_json_without_stream_completion_is_not_dispatchable(self):
        self.chat.stream.return_value = iter([AIMessageChunk(content='{"content":"Draft"}')])
        with self.assertRaisesRegex(ValueError, "completion marker"):
            self.model.generate_arguments([HumanMessage(content="Create a report")], self.selected)

    def test_already_cancelled_task_never_starts_generation(self):
        self.gate.cancelled = True
        with self.assertRaises(ModelCancelled):
            self.model.generate_arguments([HumanMessage(content="Create a report")], self.selected)
        self.chat.stream.assert_not_called()


if __name__ == "__main__":
    unittest.main()
