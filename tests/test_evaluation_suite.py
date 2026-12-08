"""Harness regressions use scripted models; test discovery never calls Ollama."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from langchain_core.messages import AIMessage

from evaluations.suite import parse_events, run_case, summary
from evaluations.report import render
from local_model import LocalAgentModel
import memory


class EvaluationSuiteTests(unittest.TestCase):
    def model(self, *replies):
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.side_effect = list(replies)
        return model

    def run_fixture(self, case, model):
        original = memory.DB_PATH
        with tempfile.TemporaryDirectory() as temporary, redirect_stdout(StringIO()):
            result = run_case(case, "non_reasoning", 0, 42, Path(temporary), model=model)
        self.assertEqual(memory.DB_PATH, original)
        return result

    def test_correct_answer_and_tool_use_are_separate_checks(self):
        result = self.run_fixture("knowledge", self.model(AIMessage(content="Paris.")))
        self.assertEqual(result["outcome"], "passed")
        self.assertEqual(result["model_calls"], 1)
        self.assertEqual(result["tool_calls"], 0)

    def test_plausible_wrong_answer_does_not_pass(self):
        result = self.run_fixture("knowledge", self.model(AIMessage(content="London.")))
        self.assertEqual(result["outcome"], "failed")
        self.assertFalse(result["checks"]["answer"])

    def test_exact_reference_fixture_rejects_a_modified_identifier(self):
        import random
        code = f"REF-{random.Random('42:holdout_exact_quote:0').getrandbits(48):012x}"
        exact = self.run_fixture("holdout_exact_quote", self.model(AIMessage(content=code)))
        altered = self.run_fixture("holdout_exact_quote", self.model(AIMessage(content=code[:-1] + "X")))
        self.assertEqual(exact["outcome"], "passed")
        self.assertEqual(altered["outcome"], "failed")
        self.assertFalse(altered["checks"]["exact"])

    def test_denial_and_cancellation_are_real_permission_paths(self):
        for case in ("denial", "cancellation"):
            model = self.model(AIMessage(content="", tool_calls=[dict(name="read_project_file",
                args={"relative_path": "notes.txt"}, id="read")]))
            result = self.run_fixture(case, model)
            self.assertEqual(result["outcome"], "passed", result)
            self.assertEqual(result["tool_calls"], 0)
            self.assertEqual(result["argument_checks"][0]["arguments_valid"], True)

    def test_invalid_typed_arguments_are_reported_without_recording_values(self):
        model = self.model(AIMessage(content="", tool_calls=[dict(name="read_project_file",
            args={"wrong_field": "private supplied text"}, id="bad")]), AIMessage(content="Unable to read."))
        result = self.run_fixture("file_read", model)
        self.assertEqual(result["outcome"], "failed")
        self.assertFalse(result["argument_checks"][0]["arguments_valid"])
        self.assertNotIn("private supplied text", str(result))

    def test_timeout_has_unknown_counters_and_is_not_an_answer_failure(self):
        result = self.run_fixture("knowledge", self.model(AIMessage(content="Paris.")))
        timed_out = dict(profile="non_reasoning", outcome="timed_out", elapsed_seconds=120, model_calls=None, tool_calls=None)
        aggregate = summary([result, timed_out])[0]
        self.assertEqual((aggregate["passed"], aggregate["timed_out"], aggregate["completed_model_calls"]), (1, 1, 1))

    def test_partial_progress_can_be_parsed_after_worker_timeout(self):
        events = parse_events(b'{"kind":"progress","stage":"preparing"}\n{"unfinished":')
        self.assertEqual(events, [dict(kind="progress", stage="preparing")])
        partial = parse_events('{"kind":"argument_check","record":{"file_arguments":{"relative_path":"Beta/notes.txt"}}}\n{"unfinished":')
        self.assertEqual(partial[0]["record"]["file_arguments"]["relative_path"], "Beta/notes.txt")

    def test_aggregate_report_excludes_raw_fixture_and_model_payloads(self):
        result = self.run_fixture("knowledge", self.model(AIMessage(content="Paris.")))
        result["raw_payload"] = "PRIVATE-PAYLOAD"
        report = dict(configuration=dict(profiles=["non_reasoning"]), results=[result],
            summary=summary([result]), model=dict(name="fixture", digest="test-digest"),
            seed=42, git_revision="fixture-revision", dirty_worktree=True)
        text = render(report)
        self.assertIn("1 / 1", text)
        self.assertNotIn("PRIVATE-PAYLOAD", text)
        self.assertIn("not a general correctness certificate", text)

    def test_action_reasoning_setting_survives_binding_and_retry_override(self):
        chat = Mock(model="qwen3:4b")
        chat.bind.return_value = chat
        chat.invoke.return_value = AIMessage(content='{"objective":"greet","action":"answer","arguments":{},"text":"Hello"}')
        from langchain_core.messages import HumanMessage
        model = LocalAgentModel(chat).bind_tools([])
        model.invoke([HumanMessage(content="Hello")])
        self.assertFalse(chat.bind.call_args.kwargs["reasoning"])
        automatic = LocalAgentModel(chat, action_reasoning=None).bind_tools([])
        automatic.invoke([HumanMessage(content="Hello")])
        self.assertTrue(chat.bind.call_args.kwargs["reasoning"])
        automatic.invoke([HumanMessage(content="Hello")], reasoning=False)
        self.assertFalse(chat.bind.call_args.kwargs["reasoning"])


if __name__ == "__main__":
    unittest.main()
