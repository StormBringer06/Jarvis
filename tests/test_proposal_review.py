"""Actual candidate bytes, correction feedback and human approval boundaries."""
from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

from langchain_core.messages import AIMessage
from openpyxl import Workbook, load_workbook

from capabilities import Budget, Policy, ToolRegistry, Effect
from coordinator import Context, run_task
from editing import create_review, approve_edit, inspect_proposal
import memory
from proposal_review import ProposalReviewer, VERDICT, deterministic_checks, deterministic_differences, validate_contract
from workbook_changes import create_workbook_edit_tools


REQUEST = "In book.xlsx on Data, set B2 to the number 17 and format B2 as 0.00. Preserve all other cells and the Notes sheet."


def check(kind, sheet="", cell="", value=None, source_id="current"):
    return dict(kind=kind, source_id=source_id, sheet=sheet, cell=cell, value=value)


def workbook_requirements():
    return dict(checks=[check("path", value="book.xlsx"), check("cell_value", "Data", "B2", 17),
        check("cell_format", "Data", "B2", "0.00"), check("preserve_sheet", "Notes"), check("preserve_other_cells")])


def workbook_args(start="B2", value=17):
    changes = dict(sheet_name="Data", values=[[value]], formats=[dict(cell_range="B2", number_format="0.00")])
    if start:
        changes["start_cell"] = start
    return dict(relative_path="book.xlsx", changes=changes)


def action(name, args):
    return AIMessage(content="", tool_calls=[dict(name=name, args=args, id="candidate")])


class ReviewModel:
    def __init__(self, actions=(), requirements=None, verdicts=()):
        self.actions, self.verdicts = iter(actions), iter(verdicts)
        self.requirements = requirements if requirements is not None else workbook_requirements()
        self.calls, self.messages, self.requests = [], [], []

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        self.messages.append(list(messages))
        response = next(self.actions, AIMessage(content="Unable to finish the requested changes."))
        return response(messages) if callable(response) else response

    def structured_task(self, stage, schema, instruction, request, references, **options):
        self.calls.append((stage, references))
        self.requests.append(request)
        if stage == "proposal_requirements":
            result = self.requirements() if callable(self.requirements) else self.requirements
        else:
            result = next(self.verdicts, dict(decision="accept", feedback="Candidate matches the request"))
            result = result() if callable(result) else result
        return AIMessage(content=json.dumps(result))


class ProposalReviewTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        database = patch.object(memory, "DB_PATH", self.root / "history.db")
        database.start()
        self.addCleanup(database.stop)
        memory.init_database()
        self.folder = self.root / "project"
        self.folder.mkdir()
        self.project_id = memory.register_project("Fixture", "Candidate review", self.folder)
        self.project = memory.get_project(self.project_id)
        self.session = memory.create_session("Fixture", "project", self.project_id)
        self.path = self.folder / "book.xlsx"
        workbook = Workbook()
        workbook.active.title = "Data"
        workbook["Data"]["A1"] = "Original"
        workbook["Data"]["B2"] = 4
        workbook.create_sheet("Notes")["A1"] = "Keep me"
        workbook.save(self.path)
        workbook.close()
        self.before = self.path.read_bytes()
        self.policy = Policy(workspace_read=False, project_read_roots=frozenset([str(self.folder)]))

    def run_model(self, model, request=REQUEST, **options):
        return run_task(request, model, project=self.project, policy=options.pop("policy", self.policy),
            session_id=self.session, **options)

    def state(self, identifier):
        with memory.connect() as conn:
            return conn.execute("SELECT state,review_hash FROM edit_proposals WHERE id=?", (identifier,)).fetchone()

    def test_wrong_cell_is_withheld_then_corrected_before_human_approval(self):
        model = ReviewModel([action("propose_workbook_changes", workbook_args(None)),
                             action("propose_workbook_changes", workbook_args())])
        result = self.run_model(model)
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual((result.model_calls, result.tool_calls), (4, 2))
        self.assertEqual([receipt.status for receipt in result.receipts], ["failed", "succeeded"])
        rejected, accepted = result.receipts
        self.assertIn("cell_value: Data!B2", rejected.content)
        self.assertIn("actual 4", rejected.content)
        self.assertIn("unexpected Data!A1.value", rejected.content)
        differences = rejected.artifact["requirement_review"]["differences"]
        target = next(item for item in differences if item["kind"] == "cell_value")
        self.assertEqual((target["sheet"], target["cell"], target["expected"], target["actual"]),
            ("Data", "B2", 17, 4))
        unintended = next(item for item in differences if item["kind"] == "preserve_other_cells")
        self.assertEqual((unintended["cell"], unintended["expected"], unintended["actual"]), ("A1", "Original", 17))
        self.assertTrue(all(item["origin"] == "withheld_candidate" for item in differences))
        self.assertIn("withheld", str(model.messages[1]))
        self.assertEqual(tuple(self.state(rejected.artifact["proposal_id"])), ("withheld", None))
        with self.assertRaisesRegex(ValueError, "withheld"):
            create_review(rejected.artifact["proposal_id"], self.project_id, self.session)
        self.assertEqual(self.path.read_bytes(), self.before)
        self.assertEqual(len(result.reviews), 1)
        self.assertIn("EDIT worksheet: Data", model.requests[-1])
        review = result.reviews[0]
        self.assertEqual(review.proposal_id, accepted.artifact["proposal_id"])
        approve_edit(review.proposal_id, review.token, self.project_id, self.session)
        workbook = load_workbook(self.path)
        try:
            self.assertEqual(workbook["Data"]["B2"].value, 17)
            self.assertEqual(workbook["Data"]["B2"].number_format, "0.00")
            self.assertEqual(workbook["Data"]["A1"].value, "Original")
            self.assertEqual(workbook["Notes"]["A1"].value, "Keep me")
        finally:
            workbook.close()

    def test_semantic_feedback_can_correct_text_without_forcing_a_read(self):
        def arguments(content):
            return dict(relative_path="note.md", content=content, content_basis="generated", source_observations=[])
        model = ReviewModel([action("propose_new_text_file", arguments("A formal greeting.")),
                             action("propose_new_text_file", arguments("Hello, welcome aboard!"))], dict(checks=[]),
            [dict(decision="revise", feedback="Use the requested friendly tone"), dict(decision="accept", feedback="Suitable")])
        result = self.run_model(model, "Create a friendly welcome in note.md")
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual([call[0] for call in model.calls], ["proposal_requirements", "proposal_review", "proposal_review"])
        self.assertEqual(result.tool_calls, 2)
        self.assertTrue(all(receipt.name == "propose_new_text_file" for receipt in result.receipts))
        self.assertFalse((self.folder / "note.md").exists())
        self.assertIn("friendly tone", str(model.messages[1]))

    def test_text_replacement_is_reviewed_and_approved_with_surrounding_content_intact(self):
        for old, new in (("Room: Cedar", "Room: Birch"), ("Chair: Alice", "Chair: Morgan")):
            with self.subTest(old=old):
                path = self.folder / "meeting.txt"
                original = "Chair: Alice\nRoom: Cedar\nReference: keep\n"
                path.write_text(original, encoding="utf-8")
                model = ReviewModel([action("propose_text_edit", dict(relative_path="meeting.txt", old_text=old, new_text=new))],
                    dict(checks=[check("text_contains", value=new)]))
                original_structured = model.structured_task
                def inspect(stage, schema, *args, **kwargs):
                    if stage == "proposal_requirements":
                        variants = schema["properties"]["checks"]["items"]["anyOf"]
                        kinds = variants[0]["properties"]["kind"]["enum"]
                        self.assertEqual(kinds, ["path", "text_contains", "preserve_text"])
                        self.assertEqual(variants[1]["properties"]["kind"]["const"], "text_replacement")
                    return original_structured(stage, schema, *args, **kwargs)
                model.structured_task = inspect
                result = self.run_model(model, f"In meeting.txt replace '{old}' with '{new}', preserving other text.")
                self.assertEqual(result.status, "needs_approval", result.text)
                self.assertEqual(path.read_text(encoding="utf-8"), original)
                review = result.reviews[0]
                approve_edit(review.proposal_id, review.token, self.project_id, self.session)
                self.assertEqual(path.read_text(encoding="utf-8"), original.replace(old, new))

    def test_exact_replacement_check_uses_request_and_actual_candidate_bytes(self):
        request = "Replace 'old' with 'new' in note.txt."
        check_record = dict(kind="text_replacement", source_id="current", old_text="old", new_text="new")
        validate_contract([check_record], [request])
        before = b"Keep first\r\nold\r\nKeep last\r\n"
        row = dict(relative_path="note.txt", before_data=before,
            after_data=b"Keep first\r\nnew\r\nKeep last\r\n")
        self.assertEqual(deterministic_differences(row, [check_record]), [])
        row["after_data"] = b"Changed\r\nnew\r\nKeep last\r\n"
        self.assertEqual(deterministic_differences(row, [check_record])[0]["kind"], "text_replacement")
        row["after_data"] = b"\xef\xbb\xbfKeep first\r\nnew\r\nKeep last\r\n"
        self.assertTrue(deterministic_differences(row, [check_record]))
        row["before_data"] = b"old and old"
        self.assertFalse(deterministic_differences(row, [check_record])[0]["actual"]["unique_original_match"])
        with self.assertRaisesRegex(ValueError, "grounded"):
            validate_contract([{**check_record, "new_text": "invented"}], [request])

    def test_typed_replacement_still_requires_review_and_human_approval(self):
        path = self.folder / "note.txt"
        path.write_text("Before\nold\nAfter\n", encoding="utf-8")
        requirement = dict(kind="text_replacement", source_id="current", old_text="old", new_text="new")
        model = ReviewModel([action("propose_text_edit", dict(relative_path="note.txt", old_text="old", new_text="new"))],
            dict(checks=[requirement]))
        result = self.run_model(model, "Replace 'old' with 'new' in note.txt.")
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual(path.read_text(encoding="utf-8"), "Before\nold\nAfter\n")
        self.assertEqual([call[0] for call in model.calls], ["proposal_requirements", "proposal_review"])
        review = result.reviews[0]
        approve_edit(review.proposal_id, review.token, self.project_id, self.session)
        self.assertEqual(path.read_text(encoding="utf-8"), "Before\nnew\nAfter\n")

    def test_followup_review_binds_the_saved_user_task_field(self):
        requirements = workbook_requirements()
        for item in requirements["checks"]:
            item["source_id"] = "previous_1"
        model = ReviewModel([action("propose_workbook_changes", workbook_args())], requirements)
        result = self.run_model(model, "Do it", conversation=[dict(task=REQUEST, result="Unverified assistant suggestion",
            status="answered", verification="unverified")])
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual(len(result.reviews), 1)
        self.assertEqual(self.path.read_bytes(), self.before)
        self.assertIn(REQUEST, str(model.calls[0][1]))

    def test_new_evidence_can_reopen_an_identical_candidate_for_criticism(self):
        (self.folder / "notes.txt").write_text("Owner: Priya", encoding="utf-8")
        arguments = dict(relative_path="report.md", content="Owner: Priya", content_basis="generated", source_observations=[])
        def sourced(messages):
            identifier = next(message.tool_call_id for message in messages if getattr(message, "name", None) == "read_project_file")
            return action("propose_new_text_file", {**arguments, "content_basis": "source_based", "source_observations": [identifier]})
        model = ReviewModel([action("propose_new_text_file", arguments),
            action("read_project_file", dict(relative_path="notes.txt")), sourced], dict(checks=[]),
            [dict(decision="revise", feedback="The requested source-based claim needs observed notes"),
             dict(decision="accept", feedback="The actual notes support the report")])
        result = self.run_model(model, "Prepare report.md from notes.txt")
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual([receipt.status for receipt in result.receipts], ["failed", "succeeded", "succeeded"])
        self.assertEqual([call[0] for call in model.calls].count("proposal_review"), 2)
        declared = [record for record in model.calls[-1][1] if record["role"] == "declared_source"]
        self.assertEqual(len(declared), 1)
        self.assertIn("Owner: Priya", declared[0]["content"])
        self.assertFalse((self.folder / "report.md").exists())

    def test_review_uses_stored_bytes_not_fabricated_tool_arguments(self):
        registry = ToolRegistry()
        registry.register(create_workbook_edit_tools(self.project_id, self.session)[0], Effect.PROJECT_READ, str(self.folder))
        receipt = registry.call("propose_workbook_changes", workbook_args(None), self.policy, Budget())
        receipt.arguments = workbook_args()  # A fabricated explanation cannot alter the actual candidate.
        context = Context(ReviewModel(), self.policy, registry, Budget(), project=self.project, session_id=self.session)
        ProposalReviewer(REQUEST, context)(receipt)
        self.assertEqual(receipt.status, "failed")
        self.assertIn("Data!B2", receipt.content)

    def test_string_number_does_not_pass_numeric_value_check(self):
        model = ReviewModel([action("propose_workbook_changes", workbook_args(value="17"))])
        result = self.run_model(model, budget=Budget(max_models=2))
        self.assertFalse(result.reviews)
        self.assertIn("cell_value", result.receipts[0].content)
        self.assertEqual(result.receipts[0].status, "failed")

    def test_budget_exhaustion_withholds_the_candidate(self):
        result = self.run_model(ReviewModel([action("propose_workbook_changes", workbook_args())]), budget=Budget(max_models=1))
        self.assertEqual(result.model_calls, 1)
        self.assertFalse(result.reviews)
        self.assertEqual(tuple(self.state(result.receipts[0].artifact["proposal_id"])), ("withheld", None))
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_cancellation_during_review_prevents_approval(self):
        gate = SimpleNamespace(cancelled=False, can_request=lambda *args: False)
        policy = Policy(workspace_read=False, project_read_roots=frozenset([str(self.folder)]), permission_gate=gate)
        def cancel():
            gate.cancelled = True
            return workbook_requirements()
        result = self.run_model(ReviewModel([action("propose_workbook_changes", workbook_args())], cancel), policy=policy)
        self.assertFalse(result.reviews)
        self.assertEqual(tuple(self.state(result.receipts[0].artifact["proposal_id"])), ("withheld", None))
        self.assertEqual(result.tool_calls, 1)

    def test_delegated_review_cancellation_retains_cancelled_plan_state(self):
        from test_delegation import ScriptedModel, goal, task, plan
        gate = SimpleNamespace(cancelled=False, can_request=lambda *args: False)
        policy = Policy(workspace_read=False, project_read_roots=frozenset([str(self.folder)]), permission_gate=gate)
        def cancel(*args):
            gate.cancelled = True
            return workbook_requirements()
        prepared = dict(status="result", text="", source_observations=[], facts=[], arguments=workbook_args())
        model = ScriptedModel([plan([goal("change", path="book.xlsx", sources=False, facts=())],
            [task("write", "tool", "propose_workbook_changes", produces=["change"])]), prepared, cancel])
        result = self.run_model(model, policy=policy, capability="delegated", budget=Budget(max_models=12))
        self.assertEqual(result.plan["status"], "cancelled")
        self.assertFalse(result.reviews)
        self.assertEqual(result.tool_calls, 1)
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_denied_read_never_prepares_or_reviews_a_candidate(self):
        model = ReviewModel([action("propose_workbook_changes", workbook_args())])
        gate = SimpleNamespace(cancelled=False, can_request=lambda *args: True, authorise=lambda *args, **kwargs: False)
        result = self.run_model(model, policy=Policy(workspace_read=False, permission_gate=gate))
        self.assertEqual((result.model_calls, result.tool_calls), (1, 0))
        self.assertFalse(model.calls)
        self.assertFalse(result.reviews)

    def test_no_proposal_has_no_review_overhead(self):
        model = ReviewModel([AIMessage(content="Hello")])
        result = self.run_model(model, "Hello")
        self.assertEqual(result.model_calls, 1)
        self.assertFalse(model.calls)

    def test_incomplete_review_output_fails_closed(self):
        model = ReviewModel([action("propose_workbook_changes", workbook_args())])
        original = model.structured_task
        def incomplete(stage, *args, **kwargs):
            response = original(stage, *args, **kwargs)
            if stage == "proposal_review":
                response.response_metadata["done_reason"] = "length"
            return response
        model.structured_task = incomplete
        result = self.run_model(model)
        self.assertFalse(result.reviews)
        self.assertEqual(tuple(self.state(result.receipts[0].artifact["proposal_id"])), ("withheld", None))

    def test_external_file_change_during_review_cannot_receive_an_approval_token(self):
        def external_change():
            self.path.write_bytes(b"Changed by another application")
            return dict(decision="accept", feedback="Candidate was suitable")
        model = ReviewModel([action("propose_workbook_changes", workbook_args())], verdicts=[external_change])
        result = self.run_model(model)
        self.assertFalse(result.reviews)
        self.assertEqual(result.status, "failed")
        self.assertIsNone(self.state(result.receipts[0].artifact["proposal_id"])[1])
        self.assertEqual(self.path.read_bytes(), b"Changed by another application")

    def test_text_predicates_compare_actual_before_and_after_content(self):
        row = dict(relative_path="note.md", before_data=b"Retain this sentence.\n", after_data=b"Required wording.\n")
        checks = [check("text_contains", value="Required wording."), check("preserve_text", value="Retain this sentence.")]
        failures = deterministic_checks(row, checks)
        self.assertEqual(len(failures), 1)
        self.assertTrue(failures[0].startswith("preserve_text"))

    def test_grounding_refuses_invented_request_ids_and_cell_addresses(self):
        with self.assertRaisesRegex(ValueError, "source_id"):
            validate_contract([check("cell_value", "Data", "B2", 17, "Invented source")], [REQUEST])
        with self.assertRaisesRegex(ValueError, "cell"):
            validate_contract([check("cell_value", "Data", "A1", 17)], [REQUEST])
        validate_contract([check("cell_value", "Data", "B3", 17, "previous_1")], ["Do it", "Set B2:B4"])

    def test_discovered_cell_requires_a_successful_matching_workbook_snapshot(self):
        from spreadsheet_tools import create_spreadsheet_tools
        registry = ToolRegistry()
        reader = next(tool for tool in create_spreadsheet_tools(self.folder) if tool.name == "read_workbook_range")
        registry.register(reader, Effect.PROJECT_READ, str(self.folder))
        budget = Budget(max_models=12)
        read = registry.call(reader.name, dict(relative_path="book.xlsx", sheet_name="Data", cell_range="B2:B2"), self.policy, budget)
        self.assertEqual(read.status, "succeeded")
        registry.register(create_workbook_edit_tools(self.project_id, self.session)[0], Effect.PROJECT_READ, str(self.folder))
        model = ReviewModel(requirements=dict(checks=[check("cell_value", "Data", "B2", 17)]))
        context = Context(model, self.policy, registry, budget, project=self.project, session_id=self.session)
        registry.proposal_review = ProposalReviewer("Set the identified total to 17", context)
        receipt = registry.call("propose_workbook_changes", workbook_args(), self.policy, budget)
        self.assertEqual(receipt.status, "succeeded", receipt.content)
        read.artifact["source_sha256"] = "stale snapshot"
        registry.proposal_review = ProposalReviewer("Set the identified total to 17", context)
        stale = registry.call("propose_workbook_changes", workbook_args(), self.policy, budget)
        self.assertEqual(stale.status, "failed")
        self.assertIn("not grounded", stale.content)
        validate_contract([check("cell_value", "Data", "B2", 17)], ["Set the identified total to 17"], {("Data", "B2")})
        with self.assertRaisesRegex(ValueError, "observed workbook"):
            validate_contract([check("cell_value", "Data", "A1", 17)], ["Set the identified total to 17"], {("Data", "B2")})

    def test_oversized_candidate_is_not_silently_shortened_for_the_critic(self):
        from context_budget import ContextBudgetError
        from local_model import LocalAgentModel
        chat = Mock(model="qwen3:4b")
        context = Context(LocalAgentModel(chat), self.policy, ToolRegistry(), Budget(), project=self.project, session_id=self.session)
        reviewer = ProposalReviewer(REQUEST, context)
        with self.assertRaises(ContextBudgetError):
            reviewer.call("proposal_review", VERDICT, "Assess the complete candidate", [dict(role="candidate", content="X" * 50000)])
        chat.invoke.assert_not_called()
        self.assertEqual(context.budget.models, 1)

    def test_preservation_checks_detect_changes_to_an_unrelated_sheet(self):
        registry = ToolRegistry()
        registry.register(create_workbook_edit_tools(self.project_id, self.session)[0], Effect.PROJECT_READ, str(self.folder))
        receipt = registry.call("propose_workbook_changes", dict(relative_path="book.xlsx",
            changes=dict(sheet_name="Notes", start_cell="A1", values=[["Changed"]])), self.policy, Budget())
        row = inspect_proposal(receipt.artifact["proposal_id"], self.project_id, self.session)
        failures = deterministic_checks(row, workbook_requirements()["checks"])
        self.assertTrue(any("preserve_sheet" in failure for failure in failures))
        self.assertTrue(any("preserve_other_cells" in failure for failure in failures))

    def test_sheet_preservation_distinguishes_boolean_true_from_numeric_one(self):
        workbook = Workbook()
        workbook.active.title = "Notes"
        workbook["Notes"]["A1"] = True
        before, after = BytesIO(), BytesIO()
        workbook.save(before)
        workbook["Notes"]["A1"] = 1
        workbook.save(after)
        workbook.close()
        failures = deterministic_checks(dict(relative_path="book.xlsx", before_data=before.getvalue(), after_data=after.getvalue()),
            [check("preserve_sheet", "Notes")])
        self.assertEqual(len(failures), 1)

    def test_correction_limit_does_not_reset_model_or_tool_budgets(self):
        registry, model, budget = ToolRegistry(), ReviewModel(), Budget(max_models=12)
        registry.register(create_workbook_edit_tools(self.project_id, self.session)[0], Effect.PROJECT_READ, str(self.folder))
        context = Context(model, self.policy, registry, budget, project=self.project, session_id=self.session)
        registry.proposal_review = ProposalReviewer(REQUEST, context)
        for value in (11, 12, 13, 14):
            receipt = registry.call("propose_workbook_changes", workbook_args(value=value), self.policy, budget)
            self.assertEqual(receipt.status, "failed")
        self.assertIn("correction limit", receipt.content)
        self.assertEqual((budget.models, budget.tools), (1, 4))
        self.assertTrue(all(self.state(item.artifact["proposal_id"])[0] == "withheld" for item in registry.history))

    def test_incomplete_requirement_is_not_frozen_as_an_impossible_contract(self):
        responses = iter([dict(checks=[check("path", value="")]), workbook_requirements()])
        model = ReviewModel([action("propose_workbook_changes", workbook_args()),
                             action("propose_workbook_changes", workbook_args())], lambda: next(responses))
        result = self.run_model(model)
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertIn("expected relative filename", result.receipts[0].content)
        self.assertEqual([call[0] for call in model.calls].count("proposal_requirements"), 2)
        self.assertEqual([receipt.status for receipt in result.receipts], ["failed", "succeeded"])

    def test_unchanged_candidate_retains_actionable_failure_feedback(self):
        registry, model, budget = ToolRegistry(), ReviewModel(), Budget()
        registry.register(create_workbook_edit_tools(self.project_id, self.session)[0], Effect.PROJECT_READ, str(self.folder))
        context = Context(model, self.policy, registry, budget, project=self.project, session_id=self.session)
        registry.proposal_review = ProposalReviewer(REQUEST, context)
        for _ in range(2):
            receipt = registry.call("propose_workbook_changes", workbook_args(None), self.policy, budget)
        self.assertIn("already withheld", receipt.content)
        self.assertIn("cell_value: Data!B2", receipt.content)
        self.assertEqual(budget.models, 1)

    def test_delegated_worker_recovers_from_a_withheld_candidate(self):
        from test_delegation import ScriptedModel, goal, task, plan
        def prepared(arguments):
            return dict(status="result", text="", source_observations=[], facts=[], arguments=arguments)
        def recovery_packet(references):
            packet = json.loads(next(record["content"] for record in references if record["role"] == "recovery_context"))
            self.assertEqual(packet["category"], "requirement_mismatch")
            self.assertNotIn("start_cell", packet["arguments"]["value"]["changes"])
            self.assertEqual(packet["dispatch"], "returned")
            self.assertIn("unexpected Data!A1.value", packet["observed_result"]["feedback"]["value"]["requirement_review"]["feedback"])
            self.assertTrue(packet["candidate_differences"]["complete"])
            differences = packet["candidate_differences"]["value"]
            mismatch = next(item for item in differences if item["kind"] == "cell_value")
            self.assertEqual((mismatch["expected"], mismatch["actual"]), (17, 4))
            self.assertEqual(mismatch["origin"], "withheld_candidate")
            self.assertEqual(self.path.read_bytes(), self.before)
            return packet
        def repair(stage, schema, instruction, request, references):
            recovery_packet(references)
            return dict(action="retry", tasks=[], text="Supply the missing B2 start cell")
        def correct(stage, schema, instruction, request, references):
            packet = recovery_packet(references)
            arguments = packet["arguments"]["value"]
            arguments["changes"]["start_cell"] = "B2"
            return prepared(arguments)
        model = ScriptedModel([plan([goal("change", path="book.xlsx", sources=False, facts=())],
            [task("write", "tool", "propose_workbook_changes", produces=["change"], specialist="operate")]),
            prepared(workbook_args(None)), workbook_requirements(),
            repair, correct,
            dict(decision="accept", feedback="Matches the requested cell and preservation")])
        result = self.run_model(model, capability="delegated", budget=Budget(max_models=12))
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual([receipt.status for receipt in result.receipts], ["failed", "succeeded"])
        self.assertEqual(result.plan["goals"][0]["status"], "awaiting_approval")
        self.assertEqual(len(result.reviews), 1)
        self.assertEqual(self.path.read_bytes(), self.before)
        self.assertEqual([call[0] for call in model.calls].count("proposal_requirements"), 1)


    def test_text_differences_identify_missing_content_without_claiming_a_disk_write(self):
        row = dict(relative_path="summary.txt", before_data=b"Keep this line\n", after_data=b"New content\n")
        differences = deterministic_differences(row, [check("text_contains", value="Required content"),
            check("preserve_text", value="Keep this line")])
        self.assertEqual(len(differences), 2)
        self.assertEqual(differences[0]["expected"], dict(contains="Required content"))
        self.assertEqual(differences[1]["expected"], dict(contains="Keep this line"))
        self.assertTrue(all(item["actual"] == dict(satisfied=False) for item in differences))
        self.assertTrue(all(item["origin"] == "withheld_candidate" for item in differences))


if __name__ == "__main__":
    unittest.main()
