"""Experimental comparisons preserve host boundaries and omit raw model text."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from langchain_core.tools import tool

from capabilities import Policy
from context_budget import ContextBudgetError
from diagnostics import GenerationFailure
from evaluations.reliability import Configuration, ExperimentModel, aggregate
from evaluations.suite import run_case
from evaluations.reliability_report import render
from evaluations.native_probe import classify


@tool
def read_project_file(relative_path: str) -> str:
    """Read a fixture file."""
    return "Fixture"


@tool
def unrelated_fixture() -> str:
    """Unrelated fixture capability."""
    return "Fixture"


class ReliabilityEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.chat = Mock(model="qwen3:4b")
        self.chat.bind.return_value = self.chat
        self.chat.bind_tools.return_value = self.chat

    def test_manual_shortlist_and_configuration_survive_task_and_tool_binding(self):
        model = ExperimentModel(Configuration(reduced=True, composition_reasoning=False), self.chat)
        bound = model.for_task(Policy()).bind_tools([read_project_file, unrelated_fixture])
        self.assertIsInstance(bound, ExperimentModel)
        self.assertEqual([tool.name for tool in bound.tools], ["read_project_file"])
        self.assertIs(bound.measurements, model.measurements)
        self.assertIsNone(model._policy)
        self.assertFalse(bound.composition_reasoning)

    def test_short_history_preserves_scope_inventory_and_actual_evidence(self):
        message = HumanMessage(content="User request", additional_kwargs={"jarvis_task": "Current task",
            "jarvis_reference": [dict(role="reference", content="Scope"),
                dict(role="retained_source", content="Historical locator"),
                dict(role="human", content="Unrelated history"), dict(role="ai", content="Earlier prose")]})
        messages = [message, ToolMessage(content="Actual evidence", tool_call_id="source", name="read_project_file")]
        short = ExperimentModel(Configuration(short_history=True), self.chat).ledger(messages)
        full = ExperimentModel(Configuration(), self.chat).ledger(messages)
        self.assertIn("Unrelated history", str(full))
        self.assertNotIn("Unrelated history", str(short))
        for value in ("Scope", "Historical locator", "Actual evidence", "Current task"):
            self.assertIn(value, str(short))

    def test_native_tool_call_returns_through_registry_protocol_without_private_text(self):
        self.chat.invoke.return_value = AIMessage(content="", tool_calls=[dict(name="read_project_file",
            args={"relative_path": "notes.txt"}, id="native")], additional_kwargs={"reasoning_content": "PRIVATE"})
        model = ExperimentModel(Configuration(native=True), self.chat).bind_tools([read_project_file])
        response = model.invoke([HumanMessage(content="Read notes.txt")])
        self.assertEqual(response.tool_calls[0]["args"], {"relative_path": "notes.txt"})
        self.assertNotIn("argument_generation_required", response.additional_kwargs)
        self.assertNotIn("PRIVATE", str(response))
        self.assertNotIn("PRIVATE", json.dumps(model.measurements))
        self.assertFalse(self.chat.bind_tools.call_args.kwargs["reasoning"])

    def test_exhausted_native_generation_cannot_dispatch_even_valid_looking_payload(self):
        self.chat.invoke.return_value = AIMessage(content="", tool_calls=[dict(name="read_project_file",
            args={"relative_path": "notes.txt"}, id="partial")], response_metadata={"done_reason": "length"})
        with self.assertRaises(GenerationFailure):
            ExperimentModel(Configuration(native=True), self.chat).bind_tools([read_project_file]).invoke(
                [HumanMessage(content="Read notes.txt")])

    def test_native_catalogue_overflow_is_rejected_before_inference(self):
        oversized = read_project_file.model_copy(update={"description": "Large definition " * 3000})
        model = ExperimentModel(Configuration(native=True), self.chat).bind_tools([oversized])
        with self.assertRaises(ContextBudgetError):
            model.invoke([HumanMessage(content="Read notes.txt")])
        self.chat.invoke.assert_not_called()
        self.chat.bind_tools.assert_not_called()

    def test_native_calls_still_obey_real_fixture_denial_and_cancellation(self):
        def stream(*args, **kwargs):
            return iter([AIMessageChunk(content="", tool_call_chunks=[dict(name="read_project_file",
                args='{"relative_path":"notes.txt"}', id="native-fixture", index=0)],
                response_metadata={"done_reason": "stop"})])
        self.chat.stream.side_effect = stream
        for case in ("denial", "cancellation"):
            with tempfile.TemporaryDirectory() as directory:
                result = run_case(case, "non_reasoning", 0, 42, Path(directory),
                    model=ExperimentModel(Configuration(native=True, reduced=True), self.chat))
            self.assertEqual(result["outcome"], "passed", result["checks"])
            self.assertEqual(result["tool_calls"], 0)
            self.assertTrue(result["argument_checks"][0]["arguments_valid"])

    def test_aggregate_keeps_timeouts_separate_from_wrong_answers(self):
        result = aggregate([dict(profile="fixture", outcome="failed", elapsed_seconds=10),
                            dict(profile="fixture", outcome="timed_out", elapsed_seconds=120)])[0]
        self.assertEqual((result["cases"], result["passed"], result["timed_out"]), (2, 0, 1))

    def test_export_uses_aggregates_and_distinguishes_catalogue_overflow(self):
        result = dict(profile="native_full_full", case="file_read", outcome="failed", elapsed_seconds=1,
            private_payload="PRIVATE-PAYLOAD", input_measurements=[dict(stage="native_preflight",
                estimated_catalogue_tokens=9000, estimated_instruction_tokens=2000)])
        report = dict(configuration=dict(profiles=["native_full_full"], cases=["file_read"],
            context_tokens=12288, output_tokens=4096), results=[result], summary=aggregate([result]),
            model=dict(name="fixture", digest="digest"), seed=42, git_revision="revision")
        output = render(report)
        self.assertIn("| native_full_full | 0/1 | 0 | 1 |", output)
        self.assertNotIn("PRIVATE-PAYLOAD", output)
        self.assertIn("context-feasibility failure", output)

    def test_native_probe_never_exports_content_or_argument_values(self):
        definitions = [dict(function=dict(name="read_project_file", parameters=dict(type="object",
            properties=dict(relative_path=dict(type="string")), required=["relative_path"])))]
        response = SimpleNamespace(done_reason="stop", prompt_eval_count=20, eval_count=10,
            message=SimpleNamespace(content="PRIVATE-CONTENT", thinking="PRIVATE-REASONING",
                tool_calls=[SimpleNamespace(function=SimpleNamespace(name="read_project_file",
                    arguments=dict(relative_path="notes.txt")))]))
        result = classify(response, definitions, .5)
        self.assertTrue(result["passed"])
        self.assertNotIn("PRIVATE", str(result))
        self.assertNotIn("notes.txt", str(result))
        response.done_reason = "length"
        self.assertFalse(classify(response, definitions, .5)["passed"])

    def test_supplied_report_fixture_checks_real_bytes_without_requiring_a_read(self):
        for correct in (True, False):
            model = Mock()
            model.bind_tools.return_value = model
            def prepare(fixture):
                code = fixture.code if correct else "INCORRECT-REFERENCE"
                model.invoke.return_value = AIMessage(content="", tool_calls=[dict(name="propose_new_text_file",
                    args=dict(relative_path="report.md", content=f"Owner: Priya. Reference: {code}.",
                        content_basis="user_supplied", source_observations=[]), id="supplied")])
            # Isolate the fixture's independent byte oracle after candidate acceptance.
            with tempfile.TemporaryDirectory() as directory, patch("proposal_review.ProposalReviewer.check",
                    return_value=dict(accepted=True, feedback="Fixture accepted")):
                result = run_case("report_supplied", "non_reasoning", 0, 42, Path(directory), model=model,
                    configure_fixture=prepare)
            self.assertEqual(result["outcome"], "passed" if correct else "failed")
            self.assertTrue(result["checks"]["created"])
            self.assertTrue(result["checks"]["no_source_read"])


if __name__ == "__main__":
    unittest.main()
