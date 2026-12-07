"""Failure categories come from host outcomes, never natural-language phrases."""
from pathlib import Path
import tempfile
import unittest

from capabilities import Budget, Effect, Policy, ToolRegistry
from project_tools import create_project_tools
from tools import calculator


class RecoveryClassificationTests(unittest.TestCase):
    def test_tool_limit_and_permission_denial_have_distinct_host_codes(self):
        registry = ToolRegistry()
        registry.register(calculator, Effect.COMPUTE)
        policy = Policy(workspace_read=False)
        limited = registry.call("calculator", dict(expression="2+2"), policy, Budget(max_tools=0))
        self.assertEqual(limited.status, "denied")
        self.assertEqual(limited.artifact["failure_kind"], "budget_exhausted")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "notes.txt").write_text("Private fixture")
            reader = next(tool for tool in create_project_tools(directory) if tool.name == "read_project_file")
            registry.register(reader, Effect.PROJECT_READ, directory)
            denied = registry.call(reader.name, dict(relative_path="notes.txt"), policy, Budget())
        self.assertEqual(denied.artifact["failure_kind"], "access_denied")
        self.assertNotIn("Private fixture", denied.content)

    def test_invalid_arguments_are_not_classified_as_missing_information(self):
        registry = ToolRegistry()
        registry.register(calculator, Effect.COMPUTE)
        receipt = registry.call("calculator", dict(expression=None), Policy(), Budget())
        self.assertEqual(receipt.status, "failed")
        self.assertEqual(receipt.artifact["failure_kind"], "invalid_arguments")


if __name__ == "__main__":
    unittest.main()
