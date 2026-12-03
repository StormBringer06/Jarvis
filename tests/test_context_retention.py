"""Offline recall, scope, freshness and complete-prompt budgeting regressions."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from capabilities import Budget, Effect, Policy, ToolRegistry
from context_budget import fit_reference, estimate_tokens, ContextBudgetError, FRAMING_RESERVE
import memory
from records import TaskResult
from retained_context import register_retained_tools
from sessions import ChatSession


class ContextPackingTests(unittest.TestCase):
    def test_whole_prompt_reserves_schema_instructions_request_and_output(self):
        records = [dict(role="human", content="old " * 2000), dict(role="tool", content="line\n" * 1000,
            source_observation={"kind": "web_page", "source_sha256": "version"})]
        original = json.dumps(records)
        packed = fit_reference("instructions" * 10, "current request", records, 1000, context_tokens=3000)
        self.assertLessEqual(estimate_tokens("instructions" * 10) + estimate_tokens(packed) + 1000 + FRAMING_RESERVE, 3000)
        self.assertIn("current request", packed)
        self.assertIn("excerpt_truncated", packed)
        self.assertIn("version", packed)
        self.assertTrue(packed.shortened_web)
        self.assertEqual(json.dumps(records), original)

    def test_unfit_request_is_not_silently_cut(self):
        with self.assertRaises(ContextBudgetError):
            fit_reference("instructions", "important " * 2000, [], 1000, context_tokens=3000)

    def test_old_and_recent_evidence_can_both_survive_without_equal_shrinking(self):
        packed = fit_reference("instructions", "question", [
            dict(role="tool", content="older facts"), dict(role="tool", content="recent facts")], 1000)
        self.assertIn("older facts", packed)
        self.assertIn("recent facts", packed)
        self.assertNotIn("Excerpt truncated", packed)

    def test_latest_tool_minimum_can_require_catalogue_compaction(self):
        records = [dict(role="tool", content="Important evidence " * 100)]
        with self.assertRaisesRegex(ContextBudgetError, "latest tool result"):
            fit_reference("x" * 1600, "question", records, 1000,
                          context_tokens=3000, minimum_tool_characters=1024)
        packed = fit_reference("brief catalogue", "question", records, 1000,
                               context_tokens=3000, minimum_tool_characters=1024)
        self.assertIn("Important evidence", packed)

    def test_evidence_reservation_does_not_require_a_tool_call(self):
        packed = fit_reference("instructions", "Write supplied text", [], 1000,
                               minimum_tool_characters=1024)
        self.assertIn("Write supplied text", packed)


class RetainedSourceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        database = patch.object(memory, "DB_PATH", self.root / "test.db")
        database.start()
        self.addCleanup(database.stop)
        memory.init_database()
        self.project_id = memory.register_project("Fixture", "Notes", self.root)
        self.path = self.root / "notes.txt"
        self.path.write_text("The reference is ORIGINAL-735.\n", encoding="utf-8")
        self.model = Mock()
        self.model.bind_tools.return_value = self.model
        self.session = ChatSession(self.model, mode="project", project_id=self.project_id, workspace_read=False)

    def initial_read(self):
        self.session.allow_read()
        self.model.invoke.side_effect = [AIMessage(content="", tool_calls=[dict(name="read_project_file",
            args={"relative_path": "notes.txt"}, id="original")]), AIMessage(content="An unverified interpretation.")]
        return self.session.run_turn("Read notes.txt")

    def recall(self):
        self.model.invoke.side_effect = [AIMessage(content="", tool_calls=[dict(name="recall_source_1",
            args={"observation_id": "original"}, id="recalled")]), AIMessage(content="The earlier reference was ORIGINAL-735.")]
        return self.session.run_turn("What did the earlier snapshot say?")

    def test_resumed_chat_recall_needs_a_new_grant_and_does_not_open_the_source(self):
        original = self.initial_read().receipts[0]
        self.path.unlink()
        self.session = ChatSession(self.model, self.session.session_id, workspace_read=False)
        denied = self.recall()
        self.assertEqual(denied.receipts[0].status, "denied")
        self.assertNotIn("ORIGINAL-735", denied.receipts[0].content)
        self.session.allow_read()
        recalled = self.recall().receipts[0]
        self.assertEqual(recalled.status, "succeeded")
        self.assertIn("ORIGINAL-735", recalled.content)
        self.assertEqual(recalled.artifact["source_sha256"], original.artifact["source_sha256"])
        self.assertEqual(recalled.artifact["retained_from"]["observed_at"], original.artifact["observation"]["observed_at"])
        self.assertIn("not a fresh read", recalled.content)

    def test_new_read_refreshes_version_without_rewriting_old_snapshot(self):
        original = self.initial_read().receipts[0]
        self.path.write_text("A new version.\n", encoding="utf-8")
        self.session.allow_read()
        recalled = self.recall().receipts[0]
        self.assertEqual(recalled.artifact["source_sha256"], original.artifact["source_sha256"])
        self.session.allow_read()
        self.model.invoke.side_effect = [AIMessage(content="", tool_calls=[dict(name="read_project_file",
            args={"relative_path": "notes.txt"}, id="fresh")]), AIMessage(content="A new version.")]
        refreshed = self.session.run_turn("Read its current contents").receipts[0]
        self.assertNotEqual(refreshed.artifact["source_sha256"], recalled.artifact["source_sha256"])
        self.assertEqual([r.call_id for r in memory.retained_sources(self.session.session_id, self.project_id)], ["fresh"])

    def test_other_chats_projects_and_assistant_prose_are_not_source_cache(self):
        self.initial_read()
        other = memory.create_session()
        memory.save_session_turn(other, self.project_id, "A claim", TaskResult("general", "answered", "unverified", "Invented source facts"))
        self.assertEqual(memory.retained_sources(other, self.project_id), [])
        self.assertEqual(memory.retained_sources(self.session.session_id, None), [])
        self.assertEqual(len(memory.retained_sources(self.session.session_id, self.project_id)), 1)
        memory.delete_session(self.session.session_id)
        self.assertEqual(memory.retained_sources(self.session.session_id, self.project_id), [])

    def test_retired_attachment_scope_is_not_recalled(self):
        self.initial_read()
        registry = ToolRegistry()  # No current registration for the former root.
        register_retained_tools(registry, self.session.session_id, memory.get_project(self.project_id), self.root)
        self.assertEqual(registry.retained_inventory(), [])

    def test_cached_web_evidence_requires_its_original_exact_url_without_fetching(self):
        url = "https://example.com/"
        @tool(response_format="content_and_artifact")
        def fixture_page() -> tuple:
            """Temporary public page fixture."""
            return "Historical page facts", dict(ok=True, kind="web_page", requested_url=url, final_url=url,
                captured_bytes_sha256=sha256(b"Historical page facts").hexdigest())
        registry = ToolRegistry()
        registry.register(fixture_page, Effect.NETWORK, permission_url=url)
        receipt = registry.call("fixture_page", {}, Policy(web_read_urls=frozenset([url])), Budget())
        session_id = memory.create_session(mode="general")
        memory.save_session_turn(session_id, None, "Read page", TaskResult("general", "answered", "unverified", "Read", [receipt]))
        recalled = ToolRegistry()
        register_retained_tools(recalled, session_id, None, self.root)
        with patch("web_tools.fetch_page", side_effect=AssertionError("Recall must not fetch")):
            denied = recalled.call("recall_source_1", {"observation_id": receipt.call_id, "url": "https://other.example/"},
                Policy(web_read_urls=frozenset(["https://other.example/"])), Budget())
            self.assertEqual(denied.status, "denied")
            allowed = recalled.call("recall_source_1", {"observation_id": receipt.call_id},
                Policy(web_read_urls=frozenset([url])), Budget())
        self.assertEqual(allowed.status, "succeeded")
        self.assertIn("Historical page facts", allowed.content)


if __name__ == "__main__":
    unittest.main()
