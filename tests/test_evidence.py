"""Source coverage, flexible tool choice and review provenance, entirely offline."""
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from langchain_core.messages import AIMessage, HumanMessage

from capabilities import Budget, Effect, Policy, ToolRegistry
from coordinator import run_task
from editing import review_edit
from evidence import model_tool_message, observation
from local_model import LocalAgentModel
import memory
from project_tools import create_project_tools


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        # Existing fixtures isolate source provenance after candidate acceptance.
        review = patch("proposal_review.ProposalReviewer.check", return_value=dict(accepted=True, feedback="Fixture accepted"))
        review.start()
        self.addCleanup(review.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        database = patch.object(memory, "DB_PATH", self.root / "history.db")
        database.start()
        self.addCleanup(database.stop)
        memory.init_database()
        self.project_id = memory.register_project("Fixture", "Evidence tests", self.root)
        self.project = memory.get_project(self.project_id)
        self.policy = Policy(project_read_roots=frozenset([str(self.root)]))
        self.notes = self.root / "notes.txt"
        self.notes.write_text("Owner: Priya\nBudget: GBP 1250\n", encoding="utf-8")
        self.registry = ToolRegistry()
        for tool in create_project_tools(str(self.root)):
            self.registry.register(tool, Effect.PROJECT_READ, str(self.root))
        self.model = Mock()
        self.model.bind_tools.return_value = self.model

    def call(self, name="read_project_file", **args):
        return self.registry.call(name, args, self.policy, Budget())

    def action(self, name, args, identifier):
        return AIMessage(content="", tool_calls=[dict(name=name, args=args, id=identifier)])

    def run_agent(self):
        return run_task("Prepare a report using the relevant budget information", self.model,
                        project=self.project, policy=self.policy, capability="general")

    def test_partial_text_has_exact_version_and_returned_coverage(self):
        receipt = self.call(relative_path="notes.txt", start_line=2, end_line=2)
        record = observation(receipt)
        self.assertEqual(record["source_sha256"], sha256(self.notes.read_bytes()).hexdigest())
        self.assertEqual((record["start_line"], record["end_line"]), (2, 2))
        self.assertFalse(record["complete"])
        self.assertEqual(record["scope"], str(self.root))
        self.assertEqual(record["id"], receipt.call_id)
        self.assertIn("not been rechecked", record["freshness"])

    def test_listing_and_failed_read_are_not_promoted_to_file_contents(self):
        listing = self.call("list_project_files")
        self.assertEqual(observation(listing)["kind"], "file_listing")
        self.assertNotIn("source_sha256", observation(listing))
        failed = self.call(relative_path="missing.txt")
        self.assertNotIn("observation", failed.artifact)
        with self.assertRaises(ValueError):
            self.registry.source_observations([failed.call_id])

    def test_argument_source_ids_are_task_local_and_shared_tools_stay_unchanged(self):
        from edit_tools import create_edit_tools
        proposal = create_edit_tools(self.project_id)[1]
        self.registry.register(proposal, Effect.COMPUTE)
        failed = self.call(relative_path="missing.txt")
        source = self.call(relative_path="notes.txt")
        view = next(t for t in self.registry.available(self.policy) if t.name == proposal.name)
        self.assertEqual(view.metadata["source_observation_ids"], [source.call_id])
        self.assertEqual(view.metadata["source_references"][0]["id"], source.call_id)
        self.assertNotIn(failed.call_id, view.metadata["source_observation_ids"])
        self.assertNotIn("source_references", proposal.metadata)
        other = ToolRegistry()
        other.register(proposal, Effect.COMPUTE)
        self.assertEqual(other.available(self.policy)[0].metadata["source_observation_ids"], [])

        chat = Mock(model="qwen3:4b")
        chat.bind.return_value = chat
        chat.invoke.return_value = AIMessage(content='{"relative_path":"report.md","content":"Report",'
            '"content_basis":"source_based","source_observations":["' + source.call_id + '"]}')
        model = LocalAgentModel(chat).bind_tools([view])
        model.generate_arguments([HumanMessage(content="Create a report")],
            self.action(proposal.name, {}, "selected"))
        fields = chat.bind.call_args.kwargs["format"]["properties"]
        self.assertEqual(list(fields)[-1], "content")
        array = next(option for option in fields["source_observations"]["anyOf"] if option.get("type") == "array")
        self.assertEqual(array["items"]["enum"], [source.call_id])
        self.assertNotIn("enum", proposal.args["source_observations"]["anyOf"][0]["items"])

    def test_visible_excerpt_does_not_claim_complete_source_coverage(self):
        receipt = self.call(relative_path="notes.txt")
        message = model_tool_message(receipt.message(), 15)
        ledger = LocalAgentModel(chat=Mock(model="fixture")).ledger([message])
        record = ledger["conversation_and_tool_evidence"][0]
        self.assertTrue(record["source_observation"]["complete"])
        self.assertTrue(record["evidence_visibility"]["excerpt_truncated"])
        self.assertEqual(record["evidence_visibility"]["visible_characters"], 15)
        # Timestamps/IDs in the provenance header may coincidentally contain
        # these digits. The assertion concerns the visible document body.
        self.assertNotIn("1250", record["content"].split("\n", 1)[1])
        self.assertEqual(receipt.content, receipt.message().content)

    def test_repeated_read_can_refresh_changed_source(self):
        calls = 0
        def respond(messages):
            nonlocal calls
            calls += 1
            if calls == 2:
                self.notes.write_text("Budget: GBP 1500\n", encoding="utf-8")
            if calls < 3:
                return self.action("read_project_file", {"relative_path": "notes.txt"}, str(calls))
            return AIMessage(content="The refreshed budget is GBP 1500.")
        self.model.invoke.side_effect = respond
        result = self.run_agent()
        self.assertEqual(result.status, "answered")
        self.assertEqual(result.tool_calls, 2)
        self.assertNotEqual(result.receipts[0].artifact["source_sha256"], result.receipts[1].artifact["source_sha256"])

    def test_invalid_reference_returns_feedback_then_agent_can_choose_a_read(self):
        proposal_args = dict(relative_path="report.md", content="Budget: GBP 1250",
                             content_basis="source_based", source_observations=["invented"])
        self.model.invoke.side_effect = [
            self.action("propose_new_text_file", proposal_args, "bad"),
            self.action("read_project_file", dict(relative_path="notes.txt", start_line=2, end_line=2), "budget"),
            self.action("propose_new_text_file", {**proposal_args, "source_observations": ["budget"]}, "good")]
        result = self.run_agent()
        self.assertEqual(result.status, "needs_approval")
        self.assertEqual([r.status for r in result.receipts], ["failed", "succeeded", "succeeded"])
        self.assertIn("Unknown source observation", result.receipts[0].content)
        proposal = result.receipts[-1].artifact["proposal_id"]
        review = review_edit(proposal, self.project_id)
        self.assertIn("Observation: budget", review)
        self.assertIn("Returned lines: 2-2 of 2; partial file", review)
        self.assertIn("not verified factual support", review)
        self.assertFalse((self.root / "report.md").exists())
        # Stored provenance participates in the immutable approval fingerprint.
        with memory.connect() as connection:
            connection.execute("UPDATE edit_proposals SET evidence_json='[]' WHERE id=?", (proposal,))
        with self.assertRaises(ValueError):
            review_edit(proposal, self.project_id)

    def test_evidence_cannot_restore_access_or_cross_task_boundaries(self):
        read = self.call(relative_path="notes.txt")
        other = ToolRegistry()
        with self.assertRaises(ValueError):
            other.source_observations([read.call_id])
        refused = self.registry.call("read_project_file", {"relative_path": "notes.txt"}, Policy(), Budget())
        self.assertEqual(refused.status, "denied")
        self.assertNotIn("observation", refused.artifact)

    def test_user_supplied_content_needs_no_source_read(self):
        self.model.invoke.return_value = self.action("propose_new_text_file",
            dict(relative_path="template.md", content_basis="generated", content="# Notes\n\nAdd notes here.\n"), "template")
        result = run_task("Create a blank template called template.md; mention notes.txt as a suggested filename",
            self.model, project=self.project, policy=self.policy, capability="general")
        self.assertEqual(result.status, "needs_approval")
        self.assertEqual(result.tool_calls, 1)
        review = review_edit(result.receipts[0].artifact["proposal_id"], self.project_id)
        self.assertIn("No tool-source references declared", review)

    def test_source_based_proposal_requires_observations_without_prescribing_tools(self):
        self.model.invoke.side_effect = [self.action("propose_new_text_file",
            dict(relative_path="report.md", content_basis="source_based", content="Unknown budget"), "unfounded"),
            AIMessage(content="I need the relevant source information.", additional_kwargs={"jarvis_action": "clarify"})]
        result = self.run_agent()
        self.assertEqual(result.status, "needs_input")
        self.assertIn("Source-based content needs source observation IDs", result.receipts[0].content)
        with memory.connect() as connection:
            table = connection.execute("SELECT name FROM sqlite_master WHERE name='edit_proposals'").fetchone()
            if table:
                self.assertEqual(connection.execute("SELECT count(*) FROM edit_proposals").fetchone()[0], 0)

    def test_sequential_batch_can_reference_an_earlier_observation(self):
        from edit_tools import create_edit_tools
        for tool in create_edit_tools(self.project_id, evidence_resolver=self.registry.source_observations):
            self.registry.register(tool, Effect.PROJECT_READ, str(self.root))
        receipts = self.registry.call_batch([
            dict(name="read_project_file", args=dict(relative_path="notes.txt", start_line=2, end_line=2), id="budget"),
            dict(name="propose_new_text_file", args=dict(relative_path="report.md", content="Budget: GBP 1250",
                content_basis="source_based", source_observations=["budget"]), id="report")], self.policy, Budget())
        self.assertEqual([r.status for r in receipts], ["succeeded", "succeeded"])
        self.assertEqual(self.registry.history, receipts)


if __name__ == "__main__":
    unittest.main()
