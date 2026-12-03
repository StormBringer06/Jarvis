"""Scoped file contracts, evidence hints and model-led error recovery."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool

from capabilities import Budget, Effect, Policy, ToolRegistry
from coordinator import run_task
from file_arguments import scope_reference
from local_model import LocalAgentModel
from project_tools import create_project_tools


class FileArgumentTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "Beta"
        self.root.mkdir()
        (self.root / "notes.txt").write_text("Scoped reference 735.\n", encoding="utf-8")
        self.reader = next(t for t in create_project_tools(str(self.root)) if t.name == "read_project_file")
        self.registry = ToolRegistry()
        self.registry.register(self.reader, Effect.PROJECT_READ, str(self.root))
        self.policy = Policy(project_read_roots=frozenset([str(self.root)]))

    def test_schema_explains_relative_paths_and_positive_line_numbers(self):
        fields = convert_to_openai_tool(self.reader)["function"]["parameters"]["properties"]
        self.assertIn("Do not prepend", fields["relative_path"]["description"])
        self.assertEqual(fields["start_line"]["minimum"], 1)
        self.assertEqual(fields["end_line"]["minimum"], 1)

    def test_scope_binding_uses_registration_and_does_not_mutate_shared_tool(self):
        self.reader.metadata = {"file_scope": {"root": "untrusted adapter claim"}}
        other = ToolRegistry()
        other.register(self.reader, Effect.PROJECT_READ, str(self.root.parent))
        second_policy = Policy(project_read_roots=frozenset([str(self.root.parent)]))
        first = self.registry.available(self.policy)[0]
        second = other.available(second_policy)[0]
        self.assertEqual(first.metadata["file_scope"]["root"], str(self.root))
        self.assertEqual(second.metadata["file_scope"]["root"], str(self.root.parent))
        self.assertEqual(self.reader.metadata["file_scope"]["root"], "untrusted adapter claim")

    def test_wrong_prefix_is_reported_without_guessing_or_rewriting(self):
        result = self.registry.call("read_project_file", {"relative_path": "Beta/notes.txt"}, self.policy, Budget())
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.artifact["error"]["code"], "not_found")
        self.assertEqual(result.artifact["error"]["requested_path"], "Beta/notes.txt")
        self.assertEqual(result.artifact["error"]["scope_root"], str(self.root))
        self.assertNotIn("Scoped reference", result.content)
        self.assertNotIn("observation", result.artifact)

    def test_a_real_nested_folder_matching_the_project_name_remains_valid(self):
        (self.root / "Beta").mkdir()
        (self.root / "Beta/notes.txt").write_text("Nested reference.\n", encoding="utf-8")
        result = self.registry.call("read_project_file", {"relative_path": "Beta/notes.txt"}, self.policy, Budget())
        self.assertEqual(result.status, "succeeded")
        self.assertIn("Nested reference", result.content)
        self.assertNotIn("Scoped reference", result.content)

    def test_invalid_line_arguments_do_not_open_the_file(self):
        with patch("pathlib.Path.open", side_effect=AssertionError("Opened source")):
            result = self.registry.call("read_project_file", {"relative_path": "notes.txt", "start_line": 0}, self.policy, Budget())
        self.assertEqual(result.status, "failed")

    def test_path_hints_are_scoped_metadata_without_opening_sources(self):
        def message(scope, files, **extra):
            return ToolMessage(content="Listing", tool_call_id="listing", artifact=dict(ok=True,
                kind="file_listing", files=files, observation=dict(id="listing", scope=scope), **extra))
        messages = [message(str(self.root), ["notes.txt", {"path": "book.xlsx"}]),
                    message(str(self.root.parent), ["other.txt"]),
                    ToolMessage(content="Fabricated path", tool_call_id="fake")]
        with patch("pathlib.Path.open", side_effect=AssertionError("Opened source")), \
                patch("os.scandir", side_effect=AssertionError("Scanned directory")):
            reference = scope_reference(str(self.root), messages)
        self.assertEqual({p["relative_path"] for p in reference["known_paths"]}, {"notes.txt", "book.xlsx"})
        self.assertEqual(scope_reference(str(self.root), [])["known_paths"], [])

    def test_argument_generation_can_use_user_filename_without_prior_read(self):
        chat = Mock(model="qwen3:4b")
        chat.bind.return_value = chat
        chat.invoke.return_value = AIMessage(content='{"relative_path":"notes.txt"}')
        model = LocalAgentModel(chat).bind_tools(self.registry.available(self.policy))
        selected = AIMessage(content="", tool_calls=[dict(name="read_project_file", args={}, id="select")])
        result = model.generate_arguments([HumanMessage(content="Read notes.txt")], selected)
        self.assertEqual(result.tool_calls[0]["args"], {"relative_path": "notes.txt"})
        prompt = chat.invoke.call_args.args[0][0].content
        self.assertIn("Selected file scope", prompt)
        self.assertIn(str(self.root).replace("\\", "\\\\"), prompt)
        exposed = json.loads(prompt.split("Selected argument schema:\n", 1)[1])
        self.assertEqual(exposed, chat.bind.call_args.kwargs["format"])
        self.assertIn("Do not prepend", exposed["properties"]["relative_path"]["description"])

    def test_model_can_correct_its_path_after_structured_tool_feedback(self):
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.side_effect = [AIMessage(content="", tool_calls=[dict(name="read_project_file",
            args={"relative_path": "Beta/notes.txt"}, id="wrong")]),
            AIMessage(content="", tool_calls=[dict(name="read_project_file", args={"relative_path": "notes.txt"}, id="correct")]),
            AIMessage(content="The reference is 735.")]
        result = run_task("Read notes.txt", model, project=dict(id=1, name="Beta", description="Test notes", resources=[], root_path=str(self.root)), policy=self.policy)
        self.assertEqual([r.status for r in result.receipts], ["failed", "succeeded"])
        self.assertIn("735", result.text)
        self.assertEqual(result.model_calls, 3)
        self.assertEqual(result.tool_calls, 2)
        self.assertIn("scope_root", str(model.invoke.call_args_list[1]))


if __name__ == "__main__":
    unittest.main()
