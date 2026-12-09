"""Real host execution boundaries for adaptive plans, without model inference."""
import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from langchain_core.messages import AIMessage

from capabilities import Budget, Policy
from coordinator import run_task
from edit_actions import perform_edit_action
import memory


def goal(identifier="report", kind="proposal", path="report.md", sources=True, facts=("owner", "reference")):
    return dict(id=identifier, description="Requested deliverable", kind=kind, path=path,
        requires_sources=sources, minimum_sources=1 if sources else 0, freshness="any", required_facts=list(facts))


def task(identifier, kind="reason", tool="", depends=(), produces=(), tools=(), specialist="extract"):
    return dict(id=identifier, objective=f"Perform {identifier}", specialist=specialist, kind=kind,
        tool=tool, tools=list(tools), depends_on=list(depends), goal_ids=list(produces))


def plan(goals, tasks):
    return dict(goals=goals, tasks=tasks, clarification="")


def source_id(references):
    return next(record["source_observation"]["id"] for record in references if record["role"] == "tool")


def read_result(*args):
    return dict(status="result", text="", source_observations=[], facts=[], arguments=dict(relative_path="notes.txt"))


def extracted(stage, schema, instruction, request, references):
    identifier = source_id(references)
    evidence = next(record["evidence_id"] for record in references if record["role"] == "tool")
    return dict(status="result", text="", source_observations=[identifier], facts=[
        dict(label="owner", value="Priya", evidence_id=evidence),
        dict(label="reference", value="REF-735", evidence_id=evidence)])


def composed(stage, schema, instruction, request, references):
    identifier = source_id(references)
    return dict(status="result", text="", source_observations=[identifier], facts=[], arguments=dict(
        relative_path="report.md", content="Owner: Priya\nReference: REF-735\n", content_basis="source_based",
        source_observations=[identifier]))


class ScriptedModel:
    def __init__(self, replies, delegate=False, goal_reviews=None):
        replies = list(replies)
        # Scenarios declare intended outcomes alongside the first task script.
        # The runtime now asks for intent before asking for those tasks.
        self.initial_goals = deepcopy(replies[0].get("goals", [])) if replies and isinstance(replies[0], dict) else []
        self.replies, self.calls, self.delegate = iter(replies), [], delegate
        self.goal_reviews = iter(goal_reviews) if goal_reviews is not None else None

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        return AIMessage(content="", additional_kwargs={"jarvis_action": "delegate"}) if self.delegate else AIMessage(content="Hello")

    def structured_task(self, stage, schema, instruction, request, references, **options):
        self.calls.append((stage, schema, instruction, request, references))
        reply = (next(self.goal_reviews) if self.goal_reviews is not None else
            dict(decision="accept", goals=self.initial_goals, question="", note="Fixture requested outcomes")) if stage == "goal_check" else next(self.replies)
        value = reply(stage, schema, instruction, request, references) if callable(reply) else reply
        if stage == "planning" and not callable(reply) and "goals" not in schema["properties"] and isinstance(value, dict) and "goals" in value:
            value = {key: item for key, item in value.items() if key != "goals"}
        return AIMessage(content=json.dumps(value))


class DelegationTests(unittest.TestCase):
    def setUp(self):
        # Execution fixtures isolate an accepted candidate review. The real
        # review/correction boundary is exercised in test_proposal_review.
        review = patch("proposal_review.ProposalReviewer.check", return_value=dict(accepted=True, feedback="Fixture accepted"))
        review.start()
        self.addCleanup(review.stop)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        database = patch.object(memory, "DB_PATH", self.root / "history.db")
        database.start()
        self.addCleanup(database.stop)
        memory.init_database()
        self.folder = self.root / "project"
        self.folder.mkdir()
        (self.folder / "notes.txt").write_text("Owner: Priya\nReference: REF-735\n", encoding="utf-8")
        self.project_id = memory.register_project("Fixture", "Delegation", self.folder)
        self.project = memory.get_project(self.project_id)
        self.session_id = memory.create_session("Fixture", "project", self.project_id)
        self.policy = Policy(workspace_read=False, project_read_roots=frozenset([str(self.folder)]))
        # Existing tests isolate execution/recovery after accepted outcomes.
        # Goal-check integration tests below restore the real host step.
        self.goal_check_patch = patch("delegation.Delegation.extract_goals",
            lambda checker, allowed: (deepcopy(checker.context.model.initial_goals), "", False))
        self.goal_check_patch.start()
        self.addCleanup(self.goal_check_patch.stop)

    def run_model(self, replies, **options):
        model = ScriptedModel(replies, delegate=options.pop("automatic", False))
        budget = options.pop("budget", Budget(max_models=20))
        result = run_task("Read notes.txt and prepare the requested report", model, project=self.project,
            policy=options.pop("policy", self.policy), capability=options.pop("capability", "delegated"),
            budget=budget, session_id=self.session_id, **options)
        return result, model

    def report_plan(self):
        return plan([goal()], [task("read", "tool", "read_project_file", specialist="research"),
            task("facts", depends=["read"]), task("compose", "tool", "propose_new_text_file",
                depends=["facts"], produces=["report"], tools=["propose_new_text_file"], specialist="compose")])

    def test_plan_extracts_literal_facts_and_proposes_only_after_evidence(self):
        result, model = self.run_model([self.report_plan(), read_result, extracted, composed])
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual((result.model_calls, result.tool_calls), (4, 2))
        self.assertEqual(result.plan["goals"][0]["status"], "awaiting_approval")
        self.assertEqual([node["status"] for node in result.plan["nodes"]], ["done", "done", "review_ready"])
        self.assertFalse((self.folder / "report.md").exists())
        self.assertEqual(result.receipts[-1].artifact["source_observations"][0]["id"], result.receipts[0].call_id)
        self.assertEqual(len(result.reviews), 1)

    def test_automatic_route_uses_the_first_action_call_then_shared_plan(self):
        result, model = self.run_model([self.report_plan(), read_result, extracted, composed], automatic=True, capability="general")
        self.assertEqual(result.status, "needs_approval")
        self.assertEqual(result.model_calls, 5)

    def test_delegation_can_extend_through_multiple_levels(self):
        answer = goal("answer", "answer", "", False, ())
        branch = task("branch", "delegate", produces=["answer"], specialist="coordinate")
        replies = [plan([answer], [branch]), *[dict(tasks=[branch], clarification="") for _ in range(4)],
            dict(tasks=[task("leaf", produces=["answer"], specialist="analyse")], clarification=""),
            dict(status="result", text="A bounded answer", source_observations=[], facts=[])]
        result, model = self.run_model(replies)
        self.assertEqual(result.status, "answered", result.text)
        self.assertEqual(len(result.plan["nodes"]), 6)
        self.assertEqual(result.model_calls, 7)

    def test_children_cannot_claim_completion_without_fulfilling_parent_goal(self):
        answer = goal("answer", "answer", "", False, ())
        result, model = self.run_model([plan([answer], [task("branch", "delegate", produces=["answer"])]),
            dict(tasks=[task("unrelated")], clarification=""),
            dict(status="result", text="Some unrelated work", source_observations=[], facts=[]),
            dict(action="stop", tasks=[], text="Deliverable remains missing")])
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.plan["goals"][0]["status"], "pending")

    def test_child_scope_cannot_grow_even_during_repair(self):
        answer = goal("answer", "answer", "", False, ())
        result, model = self.run_model([plan([answer], [task("branch", "delegate", tools=["read_project_file"], produces=["answer"])]),
            dict(tasks=[task("write", "tool", "propose_new_text_file", produces=["answer"])], clarification=""),
            dict(action="replace", tasks=[task("repair_1", "tool", "propose_new_text_file", produces=["answer"])], text="")])
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.tool_calls, 0)
        self.assertFalse(result.reviews)
        self.assertFalse((self.folder / "report.md").exists())

    def test_budget_is_shared_across_all_delegation_levels(self):
        answer = goal("answer", "answer", "", False, ())
        branch = task("branch", "delegate", produces=["answer"])
        result, model = self.run_model([plan([answer], [branch]),
            dict(tasks=[branch], clarification=""), dict(tasks=[task("leaf", produces=["answer"])], clarification="")],
            budget=Budget(max_models=3))
        self.assertEqual(result.model_calls, 3)
        self.assertEqual(len(model.calls), 3)
        self.assertEqual(result.status, "partial")

    def test_fabricated_fact_quote_never_reaches_composition(self):
        def wrong(*args):
            value = extracted(*args)
            value["facts"][0]["value"] = "Invented"
            return value
        result, model = self.run_model([self.report_plan(), read_result, wrong,
            dict(action="stop", tasks=[], text="Cannot support the fact")])
        self.assertEqual(result.tool_calls, 1)
        self.assertFalse(result.reviews)
        self.assertEqual(result.status, "partial")

    def test_invalid_source_basis_is_rejected_before_proposal_dispatch(self):
        def wrong(*args):
            value = composed(*args)
            value["arguments"]["content_basis"] = "user_supplied"
            return value
        result, model = self.run_model([self.report_plan(), read_result, extracted, wrong,
            dict(action="stop", tasks=[], text="Source declaration was invalid")])
        self.assertFalse(result.reviews)
        self.assertEqual(result.tool_calls, 1)
        self.assertIn("invalid_output", [event.outcome for event in result.diagnostics])

    def test_permission_denial_stops_without_replanning_or_source_access(self):
        gate = SimpleNamespace(cancelled=False, can_request=lambda *args: True,
            authorise=Mock(return_value=False), progress=Mock())
        evidence = goal("evidence", "evidence", "notes.txt", True, ())
        result, model = self.run_model([plan([evidence], [task("read", "tool", "read_project_file", produces=["evidence"])]), read_result],
            policy=Policy(workspace_read=False, permission_gate=gate))
        self.assertEqual(result.status, "partial")
        self.assertEqual((result.model_calls, result.tool_calls), (2, 0))
        self.assertEqual(result.receipts[0].status, "denied")
        self.assertNotIn("REF-735", result.receipts[0].content)

    def test_plan_persistence_tracks_real_approval_and_is_chat_scoped(self):
        result, model = self.run_model([self.report_plan(), read_result, extracted, composed])
        memory.save_session_turn(self.session_id, self.project_id, "Prepare report", result)
        other = memory.create_session("Other", "project", self.project_id)
        self.assertEqual(memory.session_task_plans(other), {})
        self.assertEqual(memory.session_task_plans(self.session_id)[result.run_id]["goals"][0]["status"], "awaiting_approval")
        review = result.reviews[0]
        written = perform_edit_action("approve", review.proposal_id, self.project_id, self.session_id, review.token)
        self.assertEqual(written.status, "completed")
        self.assertEqual(memory.session_task_plans(self.session_id)[result.run_id]["goals"][0]["status"], "written_unverified")
        self.assertIn("REF-735", (self.folder / "report.md").read_text())
        memory.delete_session(self.session_id)
        self.assertEqual(memory.session_task_plans(self.session_id), {})

    def test_missing_fact_step_can_be_repaired_by_delegating_smaller_workers(self):
        initial = self.report_plan()
        initial["tasks"].pop(1)
        initial["tasks"][1]["depends_on"] = ["read"]
        replacement = dict(action="replace", text="", tasks=[task("repair_1"),
            task("repair_2", "tool", "propose_new_text_file", depends=["repair_1"], produces=["report"], specialist="compose")])
        result, model = self.run_model([initial, read_result, composed, replacement, extracted, composed])
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual(result.model_calls, 6)
        self.assertTrue(any("/repair" in node["key"] for node in result.plan["nodes"]))

    def test_inline_facts_need_no_arbitrary_read(self):
        request = "Create report.md from supplied facts: Owner: Priya. Reference: REF-735."
        inline = dict(status="result", text="", source_observations=[], facts=[
            dict(label="owner", value="Priya", evidence_id="user"),
            dict(label="reference", value="REF-735", evidence_id="user")])
        supplied = dict(status="result", text="", source_observations=[], facts=[], arguments=dict(relative_path="report.md",
            content="Owner: Priya\nReference: REF-735\n", content_basis="user_supplied", source_observations=[]))
        model = ScriptedModel([plan([goal(sources=False)], [task("facts"),
            task("compose", "tool", "propose_new_text_file", depends=["facts"], produces=["report"], specialist="compose")]), inline, supplied])
        result = run_task(request, model, project=self.project, policy=self.policy, capability="delegated", session_id=self.session_id)
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual([receipt.name for receipt in result.receipts], ["propose_new_text_file"])

    def test_invalid_cyclic_plan_is_rejected_and_replanned_before_execution(self):
        answer = goal("answer", "answer", "", False, ())
        cyclic = plan([answer], [task("first", depends=["second"]), task("second", depends=["first"], produces=["answer"])])
        valid = dict(tasks=[task("answer", produces=["answer"])], clarification="")
        result, model = self.run_model([cyclic, valid, dict(status="result", text="A response", facts=[], source_observations=[])])
        self.assertEqual(result.status, "answered")
        self.assertEqual(result.model_calls, 3)
        self.assertEqual(result.tool_calls, 0)
        self.assertIn("Cyclic", result.plan["planning_issue"])

    def test_empty_tool_feedback_allows_reasoning_over_supplied_data(self):
        answer = goal("answer", "answer", "", False, ())
        invalid = plan([answer], [task("answer", "tool", "", produces=["answer"])])
        def corrected(stage, schema, instruction, request, references):
            self.assertIn("kind=reason", request)
            self.assertIn("appropriate authorised tool", request)
            return dict(tasks=[task("answer", produces=["answer"])], clarification="")
        result, model = self.run_model([invalid, corrected,
            dict(status="result", text="REF-735", facts=[], source_observations=[])])
        self.assertEqual(result.status, "answered", result.text)
        self.assertEqual(result.tool_calls, 0)
        self.assertEqual(result.model_calls, 3)

    def test_cancellation_retains_plan_and_prevents_later_dispatch(self):
        gate = SimpleNamespace(cancelled=False, can_request=lambda *args: True, progress=Mock())
        def cancel(*args):
            gate.cancelled = True
            return read_result()
        result, model = self.run_model([self.report_plan(), cancel], policy=Policy(workspace_read=False,
            project_read_roots=frozenset([str(self.folder)]), permission_gate=gate))
        self.assertEqual(result.plan["status"], "cancelled")
        self.assertEqual(result.tool_calls, 0)
        self.assertFalse(result.reviews)

    def test_simple_local_answer_still_uses_one_model_call(self):
        from local_model import LocalAgentModel
        chat = Mock(model="qwen3:4b")
        chat.bind.return_value = chat
        chat.invoke.return_value = AIMessage(content='{"objective":"greet","action":"answer","arguments":{},"text":"Hello"}')
        result = run_task("Hello", LocalAgentModel(chat), project=self.project, policy=self.policy)
        self.assertEqual(result.status, "answered")
        self.assertEqual(result.model_calls, 1)
        self.assertEqual(chat.invoke.call_count, 1)
        self.assertFalse(result.plan)

    def test_live_web_plan_and_write_still_need_separate_permissions(self):
        from web_app import Application
        model = ScriptedModel([self.report_plan(), read_result, extracted, composed], delegate=True)
        application = Application(lambda: model)
        application.change("scope", {"mode": "project", "project": "Fixture"})
        snapshot = application.start("Read notes.txt and prepare report.md", {})
        job = application.jobs[snapshot["id"]]
        try:
            for expected in ("project_read", "file_write"):
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    current = job.snapshot()
                    if current["pending"]:
                        break
                    time.sleep(.01)
                self.assertIsNotNone(current["pending"], current)
                self.assertEqual(current["pending"]["effect"], expected)
                self.assertIsNotNone(current["plan"])
                self.assertFalse((self.folder / "report.md").exists())
                job.decide(current["pending"]["id"], True)
            job.worker.join(5)
            self.assertFalse(job.worker.is_alive())
            self.assertEqual(job.snapshot()["result"]["plan"]["goals"][0]["status"], "written_unverified")
            history = application.state()["history"]
            self.assertTrue(any(turn["plan"] for turn in history))
            self.assertNotIn("Approval token:", json.dumps(history))
        finally:
            job.cancel()
            job.worker.join(5)

    def test_freshness_contract_cannot_treat_a_fresh_read_as_historical(self):
        evidence = goal("evidence", "evidence", "notes.txt", True, ())
        evidence["freshness"] = "historical"
        result, model = self.run_model([plan([evidence], [task("read", "tool", "read_project_file", produces=["evidence"])]),
            read_result, dict(action="stop", tasks=[], text="Historical evidence was not obtained")])
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.plan["goals"][0]["status"], "pending")

    def test_simple_composer_can_supply_quoted_inline_facts_without_an_extractor(self):
        request = "Create report.md from supplied facts: Owner: Priya. Reference: REF-735."
        response = dict(status="result", text="", source_observations=[], facts=[
            dict(label="owner", value="Priya", evidence_id="user"),
            dict(label="reference", value="REF-735", evidence_id="user")],
            arguments=dict(relative_path="report.md", content="Owner: Priya\nReference: REF-735\n",
                content_basis="user_supplied", source_observations=[]))
        supplied_goal = goal(sources=False)
        supplied_goal["freshness"] = "current"
        model = ScriptedModel([plan([supplied_goal], [task("compose", "tool", "propose_new_text_file",
            produces=["report"], specialist="compose")]), response])
        result = run_task(request, model, project=self.project, policy=self.policy, capability="delegated", session_id=self.session_id)
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual((result.model_calls, result.tool_calls), (2, 1))

    def test_empty_scopes_never_emit_empty_enums_to_the_local_provider(self):
        from delegation import plan_schema
        def inspect(value):
            if isinstance(value, dict):
                if "enum" in value:
                    self.assertTrue(value["enum"])
                for child in value.values():
                    inspect(child)
            elif isinstance(value, list):
                for child in value:
                    inspect(child)
        inspect(plan_schema([], []))

    def test_root_can_reallocate_a_worker_without_granting_a_child_more_tools(self):
        answer = goal("answer", "answer", "", False, ())
        result, model = self.run_model([plan([answer], [task("first", produces=["answer"])]),
            dict(status="blocked", text="Need a different worker", facts=[], source_observations=[]),
            dict(action="stop", tasks=[], text="This worker cannot finish"),
            dict(tasks=[task("replacement", produces=["answer"])], clarification=""),
            dict(status="result", text="An answer from the replacement", facts=[], source_observations=[])])
        self.assertEqual(result.status, "answered", result.text)
        self.assertEqual(result.plan["root_revisions"], 1)
        self.assertEqual(result.plan["goals"][0]["status"], "satisfied_unverified")

    def test_approved_project_creation_replans_in_the_new_scope(self):
        from web_app import Application
        initial = plan([goal(sources=False, facts=())], [task("create", "tool", "request_new_project", specialist="operate"),
            task("continue", "delegate", depends=["create"], produces=["report"], specialist="coordinate")])
        created = dict(status="result", text="", facts=[], source_observations=[], arguments=dict(name="Delegated project"))
        continued = dict(tasks=[task("write", "tool", "propose_new_text_file", produces=["report"], specialist="compose")], clarification="")
        written = dict(status="result", text="", facts=[], source_observations=[], arguments=dict(relative_path="report.md",
            content="Ready", content_basis="user_supplied", source_observations=[]))
        model = ScriptedModel([initial, created, continued, written], delegate=True)
        with patch.object(memory, "DEFAULT_PROJECTS_DIR", self.root / "new-projects"):
            application = Application(lambda: model)
            application.change("scope", {"mode": "general", "project": None})
            snapshot = application.start("Create a project and save report.md containing supplied text: Ready", {})
            job = application.jobs[snapshot["id"]]
            try:
                for expected in ("project_create", "project_read", "file_write"):
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        current = job.snapshot()
                        if current["pending"]:
                            break
                        time.sleep(.01)
                    self.assertIsNotNone(current["pending"], current)
                    self.assertEqual(current["pending"]["effect"], expected)
                    job.decide(current["pending"]["id"], True)
                job.worker.join(5)
                self.assertFalse(job.worker.is_alive())
                self.assertEqual(job.result["plan"]["scope_revisions"], 1)
                project = next(project for project in memory.list_projects() if project["name"] == "Delegated project")
                self.assertEqual((Path(project["root_path"]) / "report.md").read_text(), "Ready")
            finally:
                job.cancel()
                job.worker.join(5)

    def test_cancelling_after_preparation_does_not_offer_or_read_a_new_review(self):
        gate = SimpleNamespace(cancelled=False, progress=Mock(), can_request=lambda *args: False)
        report = goal(sources=False, facts=())
        answer = goal("answer", "answer", "", False, ())
        initial = plan([report, answer], [task("write", "tool", "propose_new_text_file", produces=["report"]),
            task("answer", depends=["write"], produces=["answer"])])
        prepared = dict(status="result", text="", facts=[], source_observations=[], arguments=dict(relative_path="report.md",
            content="Prepared draft", content_basis="generated", source_observations=[]))
        def cancel(*args):
            gate.cancelled = True
            return dict(status="result", text="Do not publish", facts=[], source_observations=[])
        with patch("editing.create_review") as review:
            result, model = self.run_model([initial, prepared, cancel], policy=Policy(workspace_read=False,
                project_read_roots=frozenset([str(self.folder)]), permission_gate=gate))
        self.assertEqual(result.plan["status"], "cancelled")
        self.assertFalse(result.reviews)
        review.assert_not_called()
        self.assertFalse((self.folder / "report.md").exists())
        self.assertNotIn("Do not publish", result.text)

    def test_review_worker_sees_proposed_inputs_without_promoting_them_to_sources(self):
        initial = self.report_plan()
        initial["goals"].append(goal("review", "answer", "", True, ()))
        initial["tasks"].append(task("review", depends=["compose"], produces=["review"], specialist="review"))
        def reviewed(stage, schema, instruction, request, references):
            proposed = next(record for record in references if record["role"] == "prepared_artefact_request")
            self.assertIn("REF-735", proposed["content"])
            self.assertTrue(all(record.get("evidence_id") is None for record in references
                if record["role"] == "tool" and record.get("tool") == "propose_new_text_file"))
            return dict(status="result", text="Draft review result, interpretation unverified.", facts=[],
                source_observations=[source_id(references)])
        result, model = self.run_model([initial, read_result, extracted, composed, reviewed])
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertIn("Draft review result", result.text)

    def test_nested_workbook_arguments_remain_typed_and_require_actual_approval(self):
        from openpyxl import load_workbook
        initial = plan([goal(path="example.xlsx", sources=False, facts=())],
            [task("workbook", "tool", "propose_new_workbook", produces=["report"], specialist="operate")])
        prepared = dict(status="result", text="", facts=[], source_observations=[], arguments=dict(
            relative_path="example.xlsx", changes=dict(sheet_name="Example", values=[["Item", "Amount"],
                ["Sample", 12]], formats=[dict(cell_range="A1:B1", bold=True)], as_table=True)))
        result, model = self.run_model([initial, prepared])
        self.assertEqual(result.status, "needs_approval", result.text)
        destination = self.folder / "example.xlsx"
        self.assertFalse(destination.exists())
        review = result.reviews[0]
        written = perform_edit_action("approve", review.proposal_id, self.project_id, self.session_id, review.token)
        self.assertEqual(written.status, "completed", written.text)
        workbook = load_workbook(destination)
        try:
            self.assertEqual(workbook["Example"]["B2"].value, 12)
            self.assertTrue(workbook["Example"]["A1"].font.bold)
            self.assertEqual(len(workbook["Example"].tables), 1)
        finally:
            workbook.close()

    def test_manual_delegate_bypasses_the_action_selector(self):
        model = ScriptedModel([self.report_plan(), read_result, extracted, composed])
        model.invoke = Mock(side_effect=AssertionError("Manual delegation must bypass selection"))
        result = run_task("Prepare the report", model, project=self.project, policy=self.policy,
            effort="delegate", session_id=self.session_id)
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual(result.model_calls, 4)
        self.assertEqual(model.calls[0][0], "planning")
        model.invoke.assert_not_called()
        self.assertFalse((self.folder / "report.md").exists())

    def test_instant_blocks_a_delegation_request_from_any_adapter(self):
        result, model = self.run_model([], automatic=True, effort="instant", capability="auto")
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.model_calls, 1)
        self.assertEqual(result.tool_calls, 0)
        self.assertFalse(result.plan)
        self.assertFalse(model.calls)

    def test_effort_does_not_override_explicit_specialist_arguments(self):
        result, model = self.run_model([], effort="delegate", capability="inspect_spreadsheet")
        self.assertEqual(result.status, "needs_input")
        self.assertEqual(result.model_calls, 0)

    def test_larger_delegated_ceiling_keeps_usage_and_explicit_limits(self):
        from capabilities import DEFAULT_COMPLEX_MODEL_CALLS
        budget = Budget(models=2, max_delegated_models=DEFAULT_COMPLEX_MODEL_CALLS)
        self.assertEqual(budget.max_models, 6)
        budget.enter_delegation()
        self.assertEqual((budget.max_models, budget.models), (32, 2))
        budget.enter_delegation()
        self.assertEqual(budget.models, 2)
        explicit = Budget(max_models=9)
        explicit.enter_delegation()
        self.assertEqual(explicit.max_models, 9)

    def answer_plan(self):
        return plan([goal("answer", "answer", "", True, ("reference",))],
            [task("read_and_answer", "tool", "read_project_file", produces=["answer"], specialist="research")])

    def reference_answer(self, stage, schema, instruction, request, references):
        source = source_id(references)
        evidence = next(record["evidence_id"] for record in references if record["role"] == "tool")
        return dict(status="result", text="The reference code is REF-735.",
            source_observations=[source], facts=[dict(label="reference", value="REF-735", evidence_id=evidence)])

    def test_answer_worker_reads_and_answers_without_separate_planned_nodes(self):
        result, model = self.run_model([self.answer_plan(), read_result, self.reference_answer])
        self.assertEqual(result.status, "answered", result.text)
        self.assertEqual((result.model_calls, result.tool_calls), (3, 1))
        self.assertEqual(len(result.plan["nodes"]), 1)
        self.assertIn("REF-735", result.text)
        self.assertEqual(result.plan["goals"][0]["status"], "satisfied_unverified")
        self.assertEqual(result.plan["nodes"][0]["declared_sources"], [result.receipts[0].call_id])

    def test_proposal_worker_can_read_then_prepare_without_extra_planned_nodes(self):
        initial = plan([goal(sources=False, facts=())], [task("wrong", "tool", "read_project_file",
            produces=["report"], tools=["propose_new_text_file"])])
        selection = dict(action="tool", tool="propose_new_text_file", goal_id="report", text="")
        prepared = dict(status="result", text="", facts=[], source_observations=[], arguments=dict(
            relative_path="report.md", content="Draft", content_basis="generated", source_observations=[]))
        result, model = self.run_model([initial, read_result, selection, prepared])
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual([receipt.name for receipt in result.receipts], ["read_project_file", "propose_new_text_file"])
        self.assertEqual(len(result.plan["nodes"]), 1)
        self.assertFalse((self.folder / "report.md").exists())

    def test_intermediate_worker_only_receives_its_downstream_requirements(self):
        initial = self.report_plan()
        initial["goals"].append(goal("other", "answer", "", False, ("unrelated_label",)))
        def narrow(stage, schema, instruction, request, references):
            labels = schema["properties"]["facts"]["items"]["properties"]["label"]["enum"]
            self.assertEqual(set(labels), {"owner", "reference"})
            self.assertNotIn("unrelated_label", instruction)
            return extracted(stage, schema, instruction, request, references)
        result, model = self.run_model([initial, read_result, narrow, composed], budget=Budget(max_models=4))
        self.assertTrue(result.reviews)
        self.assertEqual(result.plan["goals"][1]["status"], "pending")

    def test_repeated_argument_failure_removes_retry(self):
        initial = plan([goal("answer", "answer", "", False, ())],
            [task("read", "tool", "read_project_file")])
        invalid = dict(status="result", text="", facts=[], source_observations=[])
        def stop(stage, schema, *args):
            self.assertNotIn("retry", schema["properties"]["action"]["enum"])
            return dict(action="stop", tasks=[], text="Arguments remain invalid")
        result, model = self.run_model([initial, invalid, dict(action="retry", tasks=[], text=""), invalid, stop],
            budget=Budget(max_models=5))
        self.assertEqual(result.model_calls, 5)
        self.assertEqual(result.tool_calls, 0)
        self.assertEqual(result.plan["nodes"][0]["repeated_failures"], 2)

    def test_repeated_invalid_root_plan_stops_before_spending_the_budget(self):
        initial = plan([goal("answer", "answer", "", False, ())],
            [task("wrong", depends=["missing"], produces=["answer"])])
        repaired = dict(tasks=[task("renamed", depends=["missing"], produces=["answer"])], clarification="")
        result, model = self.run_model([initial, repaired])
        self.assertEqual(result.model_calls, 2)
        self.assertIn("repeated without progress", result.text)
        self.assertEqual(result.tool_calls, 0)

    def test_renaming_the_same_failed_allocation_cannot_reset_recovery(self):
        evidence = goal("evidence", "evidence", "", False, ())
        def wrong(identifier):
            return task(identifier, "tool", "propose_new_text_file", produces=["evidence"])
        stop = dict(action="stop", tasks=[], text="Needs another worker")
        result, model = self.run_model([plan([evidence], [wrong("first")]), stop,
            dict(tasks=[wrong("renamed")], clarification=""), stop,
            dict(tasks=[wrong("again")], clarification="")])
        self.assertEqual(result.model_calls, 5)
        self.assertIn("same task allocation", result.text)
        self.assertEqual(result.tool_calls, 0)

    def test_successful_read_alone_does_not_complete_the_answer_goal(self):
        result, model = self.run_model([self.answer_plan(), read_result], budget=Budget(max_models=2))
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.tool_calls, 1)
        self.assertEqual(result.plan["goals"][0]["status"], "pending")
        self.assertNotIn("REF-735", result.text)

    def test_answer_retry_reuses_the_actual_read_instead_of_reading_again(self):
        def missing_source(*args):
            reply = self.reference_answer(*args)
            reply["source_observations"] = []
            (self.folder / "notes.txt").write_text("Reference code: CHANGED-AFTER-READ", encoding="utf-8")
            return reply
        result, model = self.run_model([self.answer_plan(), read_result, missing_source,
            dict(action="retry", tasks=[], text="Declare the actual observation"), self.reference_answer],
            budget=Budget(max_models=5))
        self.assertEqual(result.status, "answered", result.text)
        self.assertEqual((result.model_calls, result.tool_calls), (5, 1))
        self.assertEqual(len(result.receipts), 1)

    def test_cancelling_during_answering_keeps_the_read_but_discards_the_answer(self):
        gate = SimpleNamespace(cancelled=False, progress=Mock(), can_request=lambda *args: False)
        def cancel(*args):
            reply = self.reference_answer(*args)
            gate.cancelled = True
            return reply
        result, model = self.run_model([self.answer_plan(), read_result, cancel], policy=Policy(
            workspace_read=False, project_read_roots=self.policy.project_read_roots, permission_gate=gate))
        self.assertEqual(result.plan["status"], "cancelled")
        self.assertEqual(result.tool_calls, 1)
        self.assertEqual(result.plan["goals"][0]["status"], "pending")
        self.assertNotIn("REF-735", result.text)

    def test_answer_worker_cannot_publish_an_invented_literal_value(self):
        def fabricated(*args):
            reply = self.reference_answer(*args)
            reply["facts"][0]["value"] = "REF-INVENTED"
            reply["text"] = "REF-INVENTED"
            return reply
        result, model = self.run_model([self.answer_plan(), read_result, fabricated,
            dict(action="stop", tasks=[], text="Unsupported value")], budget=Budget(max_models=4))
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.plan["goals"][0]["status"], "pending")
        self.assertNotIn("REF-INVENTED", result.text)

    def test_denied_answer_worker_read_stops_before_answer_generation(self):
        gate = Mock()
        gate.cancelled = False
        gate.can_request.return_value = True
        gate.authorise.return_value = False
        result, model = self.run_model([self.answer_plan(), read_result],
            policy=Policy(workspace_read=False, permission_gate=gate))
        self.assertEqual(result.receipts[0].status, "denied")
        self.assertNotIn("worker_reasoning", [call[0] for call in model.calls])
        self.assertEqual(result.plan["goals"][0]["status"], "pending")

    def test_proposal_cannot_fulfil_an_answer_without_a_proposal_goal(self):
        initial = plan([goal("answer", "answer", "", False, ())],
            [task("write", "tool", "propose_new_text_file", produces=["answer"])])
        result, model = self.run_model([initial, dict(action="stop", tasks=[], text="Needs a proposal goal")],
            budget=Budget(max_models=2))
        self.assertEqual(result.tool_calls, 0)
        self.assertFalse(result.reviews)

    def test_answer_worker_can_use_computation_without_a_file_observation(self):
        initial = plan([goal("answer", "answer", "", False, ())],
            [task("calculate", "tool", "calculator", produces=["answer"], specialist="analyse")])
        calculated = dict(status="result", text="", facts=[], source_observations=[], arguments=dict(expression="2+2"))
        def answer(stage, schema, instruction, request, references):
            self.assertIn("4", next(record["content"] for record in references if record["role"] == "tool"))
            return dict(status="result", text="The result is 4.", facts=[], source_observations=[])
        result, model = self.run_model([initial, calculated, answer])
        self.assertEqual(result.status, "answered", result.text)
        self.assertEqual(result.tool_calls, 1)

    def test_tool_backed_answer_runs_with_the_real_goal_check(self):
        self.goal_check_patch.stop()
        model = ScriptedModel([self.answer_plan(), read_result, self.reference_answer])
        result = run_task("Read notes.txt and tell me its reference code", model,
            project=self.project, policy=self.policy, effort="delegate", session_id=self.session_id)
        self.assertEqual(result.status, "answered", result.text)
        self.assertEqual((result.model_calls, result.tool_calls), (4, 1))
        self.assertEqual([call[0] for call in model.calls], ["goal_check", "planning", "worker_arguments", "worker_reasoning"])

    def test_failed_tool_result_never_becomes_a_completed_answer(self):
        missing = dict(status="result", text="", facts=[], source_observations=[], arguments=dict(relative_path="missing.txt"))
        result, model = self.run_model([self.answer_plan(), missing,
            dict(action="stop", tasks=[], text="Read did not succeed")], budget=Budget(max_models=3))
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.receipts[0].status, "failed")
        self.assertNotIn("worker_reasoning", [call[0] for call in model.calls])
        self.assertEqual(result.plan["goals"][0]["status"], "pending")

    def test_evidence_goal_path_still_rejects_a_different_source_before_dispatch(self):
        initial = plan([goal("evidence", "evidence", "notes.txt", True, ())],
            [task("read", "tool", "read_project_file", produces=["evidence"])])
        wrong = dict(status="result", text="", facts=[], source_observations=[], arguments=dict(relative_path="other.txt"))
        (self.folder / "other.txt").write_text("Different source", encoding="utf-8")
        result, model = self.run_model([initial, wrong, dict(action="stop", tasks=[], text="Wrong source path")],
            budget=Budget(max_models=3))
        self.assertEqual(result.tool_calls, 0)
        self.assertEqual(result.plan["goals"][0]["status"], "pending")

    def test_root_failure_preserves_completed_answers_and_explains_the_gap(self):
        first = goal("first", "answer", "", False, ())
        second = {**goal("second", "answer", "", False, ()), "description": "Second requested answer"}
        initial = plan([first, second], [task("first", produces=["first"]),
            task("wrong", "tool", "read_project_file", produces=["second"])])
        result, model = self.run_model([initial,
            dict(status="result", text="Useful completed first answer", facts=[], source_observations=[]),
            dict(action="stop", tasks=[], text="Needs reallocation"),
            dict(tasks=[task("invalid", depends=["missing"], produces=["second"])], clarification="")])
        self.assertEqual(result.status, "partial")
        self.assertIn("Useful completed first answer", result.text)
        self.assertIn("Second requested answer", result.text)
        self.assertIn("Plan stopped", result.text)
        self.assertEqual(result.plan["goals"][0]["status"], "satisfied_unverified")
        self.assertEqual(result.plan["goals"][1]["status"], "pending")

    def test_repeated_reads_count_as_progress_only_when_the_data_changes(self):
        from capabilities import ToolRegistry, Effect
        from coordinator import Context
        from delegation import Delegation
        from project_tools import create_project_tools
        registry = ToolRegistry()
        reader = next(tool for tool in create_project_tools(str(self.folder)) if tool.name == "read_project_file")
        registry.register(reader, Effect.PROJECT_READ, str(self.folder))
        budget = Budget()
        delegation = Delegation("Inspect notes", Context(ScriptedModel([]), self.policy, registry, budget))
        def read(identifier):
            return registry.call_batch([dict(name=reader.name, args=dict(relative_path="notes.txt"), id=identifier)], self.policy, budget)[0]
        self.assertEqual(read("first").status, "succeeded")
        first = delegation.progress()
        self.assertEqual(read("second").status, "succeeded")
        self.assertEqual(delegation.progress(), first)
        (self.folder / "notes.txt").write_text("Changed source data", encoding="utf-8")
        self.assertEqual(read("third").status, "succeeded")
        self.assertNotEqual(delegation.progress(), first)

    def test_nested_intermediate_inherits_downstream_requirements_from_its_owner(self):
        initial = self.report_plan()
        initial["tasks"][0].update(kind="delegate", tool="", tools=["read_project_file"])
        child = dict(tasks=[task("read", "tool", "read_project_file")], clarification="")
        def read(stage, schema, instruction, request, references):
            labels = schema["anyOf"][0]["properties"]["facts"]["items"]["properties"]["label"]["enum"]
            self.assertEqual(set(labels), {"owner", "reference"})
            return read_result()
        result, model = self.run_model([initial, child, read, extracted, composed])
        self.assertEqual(result.status, "needs_approval", result.text)

    def test_root_namespace_names_cannot_create_false_requirement_ancestors(self):
        from capabilities import ToolRegistry
        from coordinator import Context
        from delegation import Delegation
        delegation = Delegation("Work", Context(ScriptedModel([]), self.policy, ToolRegistry(), Budget()))
        delegation.goals.extend([goal("unrelated", "answer", "", False, ("other",)),
                                 goal("needed", "answer", "", False, ("value",))])
        delegation.add_nodes([task("replan1", produces=["unrelated"])], "root", set(), ["unrelated"])
        nodes = delegation.add_nodes([task("worker", produces=["needed"])], "root/replan1", set(), ["needed"])
        self.assertEqual([goal["id"] for goal in delegation.requirements(nodes[0])], ["needed"])

    def test_goal_check_accepts_once_before_any_worker_and_counts_its_call(self):
        self.goal_check_patch.stop()
        answer = goal("answer", "answer", "", False, ())
        model = ScriptedModel([plan([answer], [task("answer", produces=["answer"])]),
            dict(status="result", text="Unverified answer", facts=[], source_observations=[])])
        result = run_task("Answer the question", model, capability="delegated", policy=self.policy)
        self.assertEqual(result.model_calls, 3)
        self.assertEqual([call[0] for call in model.calls], ["goal_check", "planning", "worker_reasoning"])
        self.assertTrue(result.plan["goal_check"]["unverified"])
        self.assertEqual(result.plan["goal_check"]["decision"], "accept")

    def test_interpreted_file_outcome_rejects_wrong_answer_allocation(self):
        self.goal_check_patch.stop()
        wrong = goal("explanation", "answer", "", False, ())
        corrected = goal(sources=False, facts=())
        def replan(stage, schema, instruction, request, references):
            self.assertNotIn("goals", schema["properties"])
            self.assertEqual(schema["properties"]["tasks"]["items"]["properties"]["goal_ids"]["items"]["enum"], ["report"])
            return dict(tasks=[task("write", "tool", "propose_new_text_file", produces=["report"])], clarification="")
        prepared = dict(status="result", text="", facts=[], source_observations=[], arguments=dict(
            relative_path="report.md", content="Supplied example", content_basis="user_supplied", source_observations=[]))
        model = ScriptedModel([plan([wrong], [task("old", produces=["explanation"])]), replan, prepared],
            goal_reviews=[dict(decision="revise", goals=[corrected], question="", note="The user requested a file change")])
        result = run_task("Create report.md containing Supplied example", model, project=self.project,
            policy=self.policy, effort="delegate", session_id=self.session_id)
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual(result.model_calls, 4)
        self.assertEqual(result.plan["goals"][0]["kind"], "proposal")
        self.assertNotIn("old", [node["id"] for node in result.plan["nodes"]])
        self.assertFalse((self.folder / "report.md").exists())
        review = result.reviews[0]
        written = perform_edit_action("approve", review.proposal_id, self.project_id, self.session_id, review.token)
        self.assertEqual(written.status, "completed", written.text)
        self.assertEqual((self.folder / "report.md").read_text(), "Supplied example")

    def test_goal_check_clarifies_without_tool_or_worker_execution(self):
        self.goal_check_patch.stop()
        model = ScriptedModel([plan([], [])], goal_reviews=[dict(decision="clarify", goals=[],
            question="Which of the two destination files should I update?", note="Destination is ambiguous")])
        result = run_task("Update it", model, project=self.project, policy=self.policy, effort="delegate")
        self.assertEqual(result.status, "needs_input")
        self.assertEqual((result.model_calls, result.tool_calls), (1, 0))
        self.assertIn("Which of the two", result.text)
        self.assertFalse(result.plan["nodes"])

    def test_request_interpretation_precedes_planning_without_a_draft(self):
        self.goal_check_patch.stop()
        answer = goal("answer", "answer", "", False, ())
        def interpret(stage, schema, instruction, request, references):
            self.assertEqual([call[0] for call in model.calls], ["goal_check"])
            self.assertFalse(any(record["role"] == "proposed_outcomes" for record in references))
            return dict(decision="accept", goals=[answer], question="", note="Requested outcome")
        model = ScriptedModel([plan([answer], [task("answer", produces=["answer"])]),
            dict(status="result", text="The requested answer", facts=[], source_observations=[])], goal_reviews=[interpret])
        result = run_task("Give a short explanation", model, policy=self.policy, effort="delegate")
        self.assertEqual(result.status, "answered", result.text)
        self.assertEqual(result.model_calls, 3)

    def test_duplicate_file_contracts_are_corrected_before_any_task_is_planned(self):
        self.goal_check_patch.stop()
        first = goal("value", path="report.md", sources=False, facts=())
        duplicate = {**first, "id": "format"}
        combined = {**first, "id": "combined"}
        def corrected(stage, schema, instruction, request, references):
            feedback = json.loads(next(item["content"] for item in references if item["role"] == "intent_validation_feedback"))
            self.assertEqual(feedback["code"], "duplicate_outcomes")
            self.assertEqual([call[0] for call in model.calls], ["goal_check", "goal_check"])
            return dict(decision="accept", goals=[combined], question="", note="One output artefact")
        prepared = dict(status="result", text="", facts=[], source_observations=[], arguments=dict(
            relative_path="report.md", content="Hello and World", content_basis="user_supplied", source_observations=[]))
        model = ScriptedModel([plan([combined], [task("write", "tool", "propose_new_text_file", produces=["combined"])]), prepared],
            goal_reviews=[dict(decision="accept", goals=[first, duplicate], question="", note="Two parameter labels"), corrected])
        result = run_task("Create report.md containing Hello and World", model, project=self.project, policy=self.policy,
            effort="delegate", budget=Budget(max_models=6), session_id=self.session_id)
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual(result.plan["intent_corrections"], 1)
        self.assertEqual(len(result.plan["goals"]), 1)
        self.assertEqual(len(result.reviews), 1)
        self.assertEqual(result.tool_calls, 1)

    def test_invalid_corrected_path_cannot_reach_execution(self):
        self.goal_check_patch.stop()
        draft = plan([goal(sources=False, facts=())], [])
        invalid = {**goal(sources=False, facts=()), "path": "../outside.md"}
        model = ScriptedModel([draft], goal_reviews=[dict(decision="revise", goals=[invalid], question="", note="Wrong path")])
        result = run_task("Create a report", model, project=self.project, policy=self.policy,
            effort="delegate", budget=Budget(max_models=2))
        self.assertEqual(result.tool_calls, 0)
        self.assertFalse(result.reviews)
        self.assertIn("relative", result.plan["planning_issue"])

    def test_goal_check_has_no_separate_budget_or_execution_authority(self):
        self.goal_check_patch.stop()
        model = ScriptedModel([plan([goal(sources=False, facts=())], [task("write", "tool", "propose_new_text_file", produces=["report"])])])
        result = run_task("Create a report", model, project=self.project, policy=self.policy,
            effort="delegate", budget=Budget(max_models=1))
        self.assertEqual((result.model_calls, result.tool_calls), (1, 0))
        self.assertFalse(result.reviews)

    def test_instant_does_not_run_goal_check(self):
        self.goal_check_patch.stop()
        model = ScriptedModel([])
        result = run_task("Hello", model, policy=self.policy, effort="instant")
        self.assertEqual(result.model_calls, 1)
        self.assertFalse(model.calls)

    def test_tentative_read_assumption_does_not_gate_supplied_content(self):
        initial = plan([goal(sources=False, facts=())],
            [task("write", "tool", "propose_new_text_file", produces=["report"])])
        initial["assumptions"] = [dict(id="preview", goal_ids=["report"], description="A source preview might be useful")]
        prepared = dict(status="result", text="", facts=[], source_observations=[], arguments=dict(
            relative_path="report.md", content="Supplied content", content_basis="user_supplied", source_observations=[]))
        result, model = self.run_model([initial, prepared])
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual([receipt.name for receipt in result.receipts], ["propose_new_text_file"])
        self.assertFalse(result.plan["goals"][0]["requires_sources"])
        self.assertEqual(result.plan["assumptions"][0]["status"], "tentative")

    def test_fully_supplied_mutation_cannot_acquire_quote_prerequisites(self):
        self.goal_check_patch.stop()
        invalid = goal("change", path="book.xlsx", sources=False, facts=("17",))
        model = ScriptedModel([], goal_reviews=[dict(decision="accept", goals=[invalid], question="", note="A supplied value")])
        result = run_task("Set Data!B2 in book.xlsx to 17", model, project=self.project, policy=self.policy,
            effort="delegate", budget=Budget(max_models=1))
        self.assertEqual((result.model_calls, result.tool_calls), (1, 0))
        self.assertFalse(result.reviews)
        self.assertEqual([call[0] for call in model.calls], ["goal_check"])

    def test_read_argument_phase_does_not_request_speculative_facts(self):
        def arguments(stage, schema, instruction, request, references):
            self.assertEqual(stage, "worker_arguments")
            self.assertEqual(schema["anyOf"][0]["properties"]["facts"]["maxItems"], 0)
            self.assertFalse(any(record["role"] == "tool" for record in references))
            return read_result()
        result, model = self.run_model([self.report_plan(), arguments, extracted, composed])
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual(result.tool_calls, 2)

    def test_assumption_cannot_remove_a_requested_source_requirement(self):
        initial = plan([goal(facts=())], [task("write", "tool", "propose_new_text_file", produces=["report"])])
        initial["assumptions"] = [dict(id="skip_sources", goal_ids=["report"], description="No source observations should be needed")]
        result, model = self.run_model([initial, dict(action="stop", tasks=[], text="The requested sources are unavailable in this scope")],
            budget=Budget(max_models=2))
        self.assertEqual(result.tool_calls, 0)
        self.assertFalse(result.reviews)
        self.assertTrue(result.plan["goals"][0]["requires_sources"])
        self.assertEqual(result.plan["goals"][0]["status"], "pending")

    def test_root_reconsiders_only_pending_branch_assumptions(self):
        first, second = goal("first", "answer", "", False, ()), goal("second", "answer", "", False, ())
        initial = plan([first, second], [task("first", produces=["first"]), task("second", produces=["second"])])
        initial["assumptions"] = [dict(id="retained", goal_ids=["first"], description="First branch uses supplied information"),
            dict(id="unneeded", goal_ids=["second"], description="Second branch might need another file")]
        answer = lambda text: dict(status="result", text=text, facts=[], source_observations=[])
        revised = dict(tasks=[task("remaining", produces=["second"])], assumptions=[], clarification="")
        result, model = self.run_model([initial, answer("Completed first"),
            dict(status="blocked", text="A file may be missing", facts=[], source_observations=[]),
            dict(action="stop", tasks=[], text="Return the assumption to the coordinator"), revised, answer("Completed second")])
        self.assertEqual(result.status, "answered", result.text)
        self.assertEqual([goal["status"] for goal in result.plan["goals"]], ["satisfied_unverified", "satisfied_unverified"])
        self.assertEqual({item["id"]: item["status"] for item in result.plan["assumptions"]},
            dict(retained="tentative", unneeded="superseded"))
        self.assertIn("Completed first", result.text)
        self.assertEqual(result.tool_calls, 0)

    def test_planner_cannot_rewrite_requested_constraints(self):
        self.goal_check_patch.stop()
        requested = goal(facts=())
        def illegal_plan(*args):
            return dict(goals=[{**requested, "requires_sources": False, "minimum_sources": 0}],
                tasks=[task("write", "tool", "propose_new_text_file", produces=["report"])], clarification="")
        corrected_plan = dict(tasks=[task("read", "tool", "read_project_file"),
            task("write", "tool", "propose_new_text_file", depends=["read"], produces=["report"])], clarification="")
        model = ScriptedModel([illegal_plan, corrected_plan, read_result, composed],
            goal_reviews=[dict(decision="accept", goals=[requested], question="", note="The user requested a source-based report")])
        result = run_task("Prepare report.md from notes.txt", model, project=self.project, policy=self.policy,
            capability="delegated", budget=Budget(max_models=8), session_id=self.session_id)
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertTrue(result.plan["goals"][0]["requires_sources"])
        self.assertIn("Invalid structured result", result.plan["planning_issue"])
        self.assertEqual([receipt.name for receipt in result.receipts], ["read_project_file", "propose_new_text_file"])

    def test_prior_user_facts_remain_supplied_data_without_an_arbitrary_read(self):
        requested = goal(sources=False)
        initial = plan([requested], [task("write", "tool", "propose_new_text_file", produces=["report"])])
        prior = "Create report.md. Owner: Priya. Reference: REF-735."
        def supplied(stage, schema, instruction, request, references):
            record = json.loads(next(item["content"] for item in references if item["role"] == "user_request"))
            self.assertEqual(record["text"], prior)
            return dict(status="result", text="", source_observations=[], facts=[
                dict(label="owner", value="Priya", evidence_id=record["evidence_id"]),
                dict(label="reference", value="REF-735", evidence_id=record["evidence_id"])],
                arguments=dict(relative_path="report.md", content="Owner: Priya\nReference: REF-735", content_basis="user_supplied", source_observations=[]))
        model = ScriptedModel([initial, supplied])
        result = run_task("Do it", model, project=self.project, policy=self.policy, capability="delegated", session_id=self.session_id,
            conversation=[dict(task=prior, result="Assistant speculation is not user data", status="answered")])
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual(result.tool_calls, 1)
        self.assertEqual(result.plan["nodes"][0]["fact_links"][0]["request_id"], "user_previous_1")

    def test_assistant_speculation_cannot_be_relabelled_as_prior_user_facts(self):
        initial = plan([goal(sources=False, facts=("owner",))],
            [task("write", "tool", "propose_new_text_file", produces=["report"])])
        forged = dict(status="result", text="", source_observations=[],
            facts=[dict(label="owner", value="Priya", evidence_id="user_previous_1")],
            arguments=dict(relative_path="report.md", content="Priya", content_basis="user_supplied", source_observations=[]))
        model = ScriptedModel([initial, forged, dict(action="stop", tasks=[], text="No user text supports that value")])
        result = run_task("Do it", model, project=self.project, policy=self.policy, capability="delegated", budget=Budget(max_models=3),
            conversation=[dict(task="Explain the report format", result="Owner: Priya", status="answered")])
        self.assertEqual(result.tool_calls, 0)
        self.assertFalse(result.reviews)
        self.assertEqual(result.plan["nodes"][0]["failure"]["code"], "unsupported_fact")

    def test_malformed_goal_check_cannot_dispatch_tools(self):
        self.goal_check_patch.stop()
        model = ScriptedModel([plan([goal(sources=False, facts=())],
            [task("write", "tool", "propose_new_text_file", produces=["report"])])], goal_reviews=[
            dict(decision="accept", goals=[], question="", note="Invalid extra action", tool_calls=[dict(name="write")])])
        result = run_task("Create a report", model, project=self.project, policy=self.policy,
            effort="delegate", budget=Budget(max_models=2))
        self.assertEqual((result.model_calls, result.tool_calls), (2, 0))
        self.assertFalse(result.reviews)
        self.assertFalse((self.folder / "report.md").exists())

    def proposal_loop_plan(self, first="read_project_file", sources=True, facts=("owner", "reference")):
        return plan([goal(sources=sources, facts=facts)], [task("report", "tool", first,
            tools=["read_project_file", "propose_new_text_file"], produces=["report"], specialist="compose")])

    def proposal_choice(self, tool="propose_new_text_file", goal_id="report"):
        return dict(action="tool", tool=tool, goal_id=goal_id, text="")

    def grounded_proposal(self, *args):
        result = composed(*args)
        result["facts"] = extracted(*args)["facts"]
        return result

    def test_proposal_worker_gathers_and_preserves_actual_source_facts(self):
        result, model = self.run_model([self.proposal_loop_plan(), read_result,
            self.proposal_choice(), self.grounded_proposal])
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual((result.model_calls, result.tool_calls), (4, 2))
        self.assertEqual(len(result.plan["nodes"]), 1)
        self.assertFalse((self.folder / "report.md").exists())
        review = result.reviews[0]
        written = perform_edit_action("approve", review.proposal_id, self.project_id, self.session_id, review.token)
        self.assertEqual(written.status, "completed", written.text)
        self.assertIn("REF-735", (self.folder / "report.md").read_text())

    def test_producing_worker_can_choose_missing_inputs_before_arguments(self):
        result, model = self.run_model([self.proposal_loop_plan(first="propose_new_text_file"),
            self.proposal_choice("read_project_file", ""), read_result, self.proposal_choice(), self.grounded_proposal])
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual([receipt.name for receipt in result.receipts], ["read_project_file", "propose_new_text_file"])
        self.assertEqual(model.calls[1][0], "worker_selection")

    def test_proposal_retry_keeps_gathered_data_and_retries_only_preparation(self):
        def invalid(*args):
            reply = self.grounded_proposal(*args)
            reply["arguments"]["source_observations"] = []
            return reply
        result, model = self.run_model([self.proposal_loop_plan(), read_result, self.proposal_choice(), invalid,
            dict(action="retry", tasks=[], text="Use the actual observation"), self.grounded_proposal], budget=Budget(max_models=6))
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual((result.model_calls, result.tool_calls), (6, 2))
        self.assertEqual([receipt.name for receipt in result.receipts].count("read_project_file"), 1)

    def test_worker_cannot_select_a_tool_outside_its_scope(self):
        initial = plan([goal(sources=False, facts=())], [task("report", tools=["propose_new_text_file"], produces=["report"])])
        result, model = self.run_model([initial, self.proposal_choice("read_project_file", "")], budget=Budget(max_models=2))
        self.assertEqual(result.tool_calls, 0)
        self.assertFalse(result.reviews)
        self.assertEqual(result.plan["nodes"][0]["issue_code"], "invalid_schema")

    def test_reading_does_not_complete_a_proposal_goal(self):
        result, model = self.run_model([self.proposal_loop_plan(), read_result], budget=Budget(max_models=2))
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.tool_calls, 1)
        self.assertFalse(result.reviews)
        self.assertEqual(result.plan["goals"][0]["status"], "pending")

    def test_root_reallocation_reuses_a_scoped_workers_successful_read(self):
        initial = plan([goal()], [task("read", "tool", "read_project_file", produces=["report"])])
        result, model = self.run_model([initial, read_result,
            dict(action="stop", tasks=[], text="This scope cannot prepare files"),
            dict(tasks=[task("write", "tool", "propose_new_text_file", produces=["report"])], clarification=""),
            self.grounded_proposal])
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual(result.tool_calls, 2)
        self.assertEqual(result.plan["root_revisions"], 1)

    def test_wrong_proposal_path_is_rejected_after_gathering_before_preparation(self):
        def wrong(*args):
            reply = self.grounded_proposal(*args)
            reply["arguments"]["relative_path"] = "other.md"
            return reply
        result, model = self.run_model([self.proposal_loop_plan(), read_result, self.proposal_choice(), wrong,
            dict(action="stop", tasks=[], text="Wrong output path")], budget=Budget(max_models=5))
        self.assertEqual(result.tool_calls, 1)
        self.assertFalse(result.reviews)
        self.assertFalse((self.folder / "other.md").exists())

    def test_one_worker_links_each_actual_proposal_to_its_own_goal(self):
        first = goal("first", path="first.md", sources=False, facts=())
        second = goal("second", path="second.md", sources=False, facts=())
        initial = plan([first, second], [task("files", tools=["propose_new_text_file"], produces=["first", "second"])])
        def prepared(path):
            return dict(status="result", text="", facts=[], source_observations=[], arguments=dict(
                relative_path=path, content=path, content_basis="generated", source_observations=[]))
        result, model = self.run_model([initial, self.proposal_choice(goal_id="first"), prepared("first.md"),
            self.proposal_choice(goal_id="second"), prepared("second.md")])
        self.assertEqual(len(result.reviews), 2, result.text)
        memory.save_session_turn(self.session_id, self.project_id, "Prepare two files", result)
        review = result.reviews[0]
        perform_edit_action("approve", review.proposal_id, self.project_id, self.session_id, review.token)
        states = {goal["id"]: goal["status"] for goal in memory.session_task_plans(self.session_id)[result.run_id]["goals"]}
        self.assertEqual(states, dict(first="written_unverified", second="awaiting_approval"))
        self.assertFalse((self.folder / "second.md").exists())

    def test_prepared_goal_survives_a_later_blockage_in_the_same_worker(self):
        first = goal("first", path="first.md", sources=False, facts=())
        second = goal("second", path="second.md", sources=False, facts=())
        initial = plan([first, second], [task("files", tools=["propose_new_text_file"], produces=["first", "second"])])
        prepared = dict(status="result", text="", facts=[], source_observations=[], arguments=dict(
            relative_path="first.md", content="Draft", content_basis="generated", source_observations=[]))
        blocked = dict(action="blocked", tool="", goal_id="", text="The second document needs missing input")
        result, model = self.run_model([initial, self.proposal_choice(goal_id="first"), prepared, blocked], budget=Budget(max_models=4))
        self.assertEqual(len(result.reviews), 1, result.text)
        self.assertEqual([goal["status"] for goal in result.plan["goals"]], ["awaiting_approval", "pending"])
        self.assertEqual(result.plan["status"], "partial")
        self.assertIn("second document", result.text)

    def test_repeated_gathering_without_new_data_stops_the_worker(self):
        result, model = self.run_model([self.proposal_loop_plan(), read_result,
            self.proposal_choice("read_project_file", ""), read_result,
            dict(action="stop", tasks=[], text="No new evidence")], budget=Budget(max_models=5))
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.tool_calls, 2)
        self.assertFalse(result.reviews)

    def test_single_worker_can_gather_evidence_and_prepare_a_proposal(self):
        initial = self.proposal_loop_plan()
        initial["goals"].insert(0, goal("evidence", "evidence", "notes.txt", True, ()))
        initial["tasks"][0]["goal_ids"].append("evidence")
        result, model = self.run_model([initial, read_result, self.proposal_choice(), self.grounded_proposal])
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual([goal["status"] for goal in result.plan["goals"]], ["satisfied_unverified", "awaiting_approval"])

    def test_worker_can_choose_multiple_reads_before_preparing(self):
        initial = self.proposal_loop_plan()
        initial["goals"][0]["minimum_sources"] = 2
        (self.folder / "other.txt").write_text("Supplementary source", encoding="utf-8")
        other = dict(status="result", text="", facts=[], source_observations=[], arguments=dict(relative_path="other.txt"))
        def prepared(*args):
            reply = self.grounded_proposal(*args)
            references = args[-1]
            identifiers = [record["source_observation"]["id"] for record in references if record["role"] == "tool"]
            reply["source_observations"] = identifiers
            reply["arguments"]["source_observations"] = identifiers
            return reply
        result, model = self.run_model([initial, read_result, self.proposal_choice("read_project_file", ""), other,
            self.proposal_choice(), prepared])
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual(result.tool_calls, 3)
        self.assertEqual(len(result.plan["nodes"]), 1)

    def test_proposal_worker_denial_does_not_continue_to_preparation(self):
        gate = SimpleNamespace(cancelled=False, can_request=lambda *args: True,
            authorise=Mock(return_value=False), progress=Mock())
        result, model = self.run_model([self.proposal_loop_plan(), read_result],
            policy=Policy(workspace_read=False, permission_gate=gate))
        self.assertEqual(result.receipts[0].status, "denied")
        self.assertEqual(result.model_calls, 2)
        self.assertFalse(result.reviews)

    def test_cancelled_selection_cannot_prepare_a_proposal(self):
        gate = SimpleNamespace(cancelled=False, can_request=lambda *args: False, progress=Mock())
        def cancel(*args):
            gate.cancelled = True
            return self.proposal_choice()
        result, model = self.run_model([self.proposal_loop_plan(), read_result, cancel], policy=Policy(
            workspace_read=False, project_read_roots=self.policy.project_read_roots, permission_gate=gate))
        self.assertEqual(result.plan["status"], "cancelled")
        self.assertEqual(result.tool_calls, 1)
        self.assertFalse(result.reviews)

    def test_input_gathering_does_not_request_fact_values_before_reading(self):
        initial = plan([goal("evidence", "evidence", "notes.txt", True, ("reference",))],
            [task("read", "tool", "read_project_file", produces=["evidence"])])
        def read(stage, schema, *args):
            self.assertEqual(schema["anyOf"][0]["properties"]["facts"]["maxItems"], 0)
            return read_result()
        result, model = self.run_model([initial, read])
        self.assertEqual(result.status, "answered", result.text)
        self.assertEqual(result.tool_calls, 1)
        self.assertIn("REF-735", result.text)

    def test_project_creation_inside_a_worker_returns_to_the_host_scope_transition(self):
        from web_app import Application
        initial = plan([goal(sources=False, facts=())], [task("project_and_file", "tool", "request_new_project", produces=["report"])])
        created = dict(status="result", text="", facts=[], source_observations=[], arguments=dict(name="Worker project"))
        continued = dict(tasks=[task("write", "tool", "propose_new_text_file", produces=["report"])], clarification="")
        prepared = dict(status="result", text="", facts=[], source_observations=[], arguments=dict(
            relative_path="report.md", content="Ready", content_basis="generated", source_observations=[]))
        model = ScriptedModel([initial, created, continued, prepared], delegate=True)
        with patch.object(memory, "DEFAULT_PROJECTS_DIR", self.root / "worker-projects"):
            application = Application(lambda: model)
            application.change("scope", {"mode": "general", "project": None})
            snapshot = application.start("Create a project and report.md", {})
            job = application.jobs[snapshot["id"]]
            try:
                for effect in ("project_create", "project_read", "file_write"):
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline and job.snapshot()["pending"] is None:
                        time.sleep(.01)
                    pending = job.snapshot()["pending"]
                    self.assertIsNotNone(pending, job.snapshot())
                    self.assertEqual(pending["effect"], effect)
                    job.decide(pending["id"], True)
                job.worker.join(5)
                self.assertFalse(job.worker.is_alive())
                self.assertEqual(job.result["plan"]["scope_revisions"], 1)
                project = next(item for item in memory.list_projects() if item["name"] == "Worker project")
                self.assertEqual((Path(project["root_path"]) / "report.md").read_text(), "Ready")
            finally:
                job.cancel()
                job.worker.join(5)

    def test_reasoning_worker_receives_active_project_without_reading_files(self):
        initial = plan([goal("context", "answer", "", False, ())], [task("context", produces=["context"])])
        def identify(stage, schema, instruction, request, references):
            self.assertIn(json.dumps(str(self.folder)), instruction)
            self.assertIn('"name": "Fixture"', instruction)
            self.assertIn("not evidence of file existence or contents", instruction)
            return dict(status="result", text="The active project is Fixture.", facts=[], source_observations=[])
        result, model = self.run_model([initial, identify])
        self.assertEqual(result.status, "answered", result.text)
        self.assertEqual(result.tool_calls, 0)

    def test_recovery_worker_receives_failed_arguments_and_actual_result(self):
        initial = plan([goal("seen", "evidence", "", True, ())],
            [task("read", "tool", "read_project_file", produces=["seen"])])
        missing = dict(status="result", text="", facts=[], source_observations=[], arguments=dict(relative_path="missing.txt"))
        def inspect(stage, schema, instruction, request, references):
            packet = json.loads(next(record["content"] for record in references if record["role"] == "recovery_context"))
            self.assertEqual(packet["arguments"]["value"], dict(relative_path="missing.txt"))
            self.assertEqual(packet["dispatch"], "returned")
            self.assertEqual(packet["observed_result"]["status"], "failed")
            self.assertEqual(packet["unmet_requirements"][0]["id"], "seen")
            return dict(action="retry", tasks=[], text="Use the correct project-relative file") if stage == "replanning" else read_result()
        result, model = self.run_model([initial, missing, inspect, inspect])
        self.assertEqual(result.status, "answered", result.text)
        self.assertEqual([receipt.status for receipt in result.receipts], ["failed", "succeeded"])
        self.assertEqual(result.tool_calls, 2)
        self.assertNotIn("arguments", result.plan["nodes"][0]["failure"])

    def test_unobserved_missing_file_claim_is_distinct_from_a_tool_result(self):
        initial = plan([goal("answer", "answer", "", False, ())], [task("claim", produces=["answer"])])
        blocked = dict(status="blocked", text="The file is missing", facts=[], source_observations=[])
        def replace(stage, schema, instruction, request, references):
            packet = json.loads(next(record["content"] for record in references if record["role"] == "recovery_context"))
            self.assertEqual(packet["category"], "missing_information")
            self.assertEqual(packet["worker_claim"]["value"]["text"], "The file is missing")
            self.assertEqual(packet["dispatch"], "not_dispatched")
            self.assertIsNone(packet["observed_result"])
            return dict(action="replace", tasks=[task("repair_1", "tool", "read_project_file", produces=["answer"])], text="Observe the actual file")
        def answer(stage, schema, instruction, request, references):
            return dict(status="result", text="The owner is Priya", facts=[], source_observations=[source_id(references)])
        # Replacement workers remain within the originally assigned tool subset.
        initial["tasks"][0]["tools"] = ["read_project_file"]
        result, model = self.run_model([initial, blocked, replace, read_result, answer])
        self.assertEqual(result.status, "answered", result.text)
        self.assertEqual(result.tool_calls, 1)

    def test_replacement_repairs_only_the_unfinished_proposal(self):
        initial = plan([goal("first", path="first.md", sources=False, facts=()),
                        goal("second", path="second.md", sources=False, facts=())],
            [task("both", "tool", "propose_new_text_file", produces=["first", "second"])])
        def prepared(path):
            return dict(status="result", text="", facts=[], source_observations=[], arguments=dict(
                relative_path=path, content="Prepared content", content_basis="generated", source_observations=[]))
        def replace(stage, schema, instruction, request, references):
            remaining = schema["properties"]["tasks"]["items"]["properties"]["goal_ids"]["items"]["enum"]
            self.assertEqual(remaining, ["second"])
            packet = json.loads(next(record["content"] for record in references if record["role"] == "recovery_context"))
            self.assertEqual(packet["retained_goal_ids"], ["first"])
            self.assertEqual(packet["category"], "invalid_arguments")
            return dict(action="replace", tasks=[task("repair_1", "tool", "propose_new_text_file", produces=["second"])], text="Keep the first proposal")
        result, model = self.run_model([initial,
            dict(action="tool", tool="propose_new_text_file", goal_id="first", text=""), prepared("first.md"),
            dict(action="tool", tool="propose_new_text_file", goal_id="second", text=""), prepared("wrong.md"),
            replace, prepared("second.md")])
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual([receipt.arguments["relative_path"] for receipt in result.receipts], ["first.md", "second.md"])
        self.assertEqual(result.tool_calls, 2)
        self.assertEqual(len(result.reviews), 2)
        memory.save_session_turn(self.session_id, self.project_id, "Two proposals", result)
        for review in result.reviews:
            written = perform_edit_action("approve", review.proposal_id, self.project_id, self.session_id, review.token)
            self.assertEqual(written.status, "completed")
        saved = memory.session_task_plans(self.session_id)[result.run_id]
        self.assertEqual([item["status"] for item in saved["goals"]], ["written_unverified", "written_unverified"])

    def test_root_reallocation_keeps_successful_evidence_and_failure_context(self):
        def wrong_basis(*args):
            result = composed(*args)
            result["arguments"]["content_basis"] = "user_supplied"
            return result
        def root(stage, schema, instruction, request, references):
            self.assertEqual(stage, "planning")
            packet = json.loads(next(record["content"] for record in references if record["role"] == "recovery_context"))["failures"][0]
            self.assertEqual(packet["category"], "invalid_model_output")
            self.assertEqual(packet["arguments"]["value"]["content_basis"], "user_supplied")
            self.assertTrue(any(record["role"] == "tool" for record in references))
            return dict(tasks=[task("correct", "tool", "propose_new_text_file", produces=["report"])], clarification="")
        result, model = self.run_model([self.report_plan(), read_result, extracted, wrong_basis,
            dict(action="stop", tasks=[], text="Return this branch to the coordinator"), root, composed])
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual([receipt.name for receipt in result.receipts], ["read_project_file", "propose_new_text_file"])

    def test_model_budget_exhaustion_is_a_terminal_host_category(self):
        initial = plan([goal("answer", "answer", "", False, ())], [task("answer", produces=["answer"])])
        result, model = self.run_model([initial], budget=Budget(max_models=1))
        self.assertEqual(result.model_calls, 1)
        self.assertEqual(result.plan["nodes"][0]["failure"]["category"], "budget_exhausted")
        self.assertEqual([call[0] for call in model.calls], ["planning"])

    def test_canonical_adapter_failure_kind_survives_recovery_classification(self):
        from langchain_core.tools import tool
        @tool(response_format="content_and_artifact")
        def broken_output() -> tuple:
            """Return a synthetic generator failure without reading any files."""
            return "Malformed generated output", dict(ok=False, failure_kind="invalid_model_output")
        initial = plan([goal("answer", "answer", "", False, ())],
            [task("generate", "tool", "broken_output", produces=["answer"])])
        def stop(stage, schema, instruction, request, references):
            packet = json.loads(next(record["content"] for record in references if record["role"] == "recovery_context"))
            self.assertEqual(packet["category"], "invalid_model_output")
            self.assertEqual(packet["observed_result"]["status"], "failed")
            return dict(action="stop", tasks=[], text="Generator output was unsuitable")
        with patch("coordinator.create_project_tools", return_value=[broken_output]):
            result, model = self.run_model([initial, stop], budget=Budget(max_models=2))
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.tool_calls, 1)

    def test_oversized_failed_arguments_are_marked_incomplete_and_not_saved_in_plan(self):
        prepared = dict(status="result", text="", facts=[], source_observations=[], arguments=dict(
            relative_path="wrong.md", content="PRIVATE-ATTEMPT-" + "x" * 10000, content_basis="generated", source_observations=[]))
        def stop(stage, schema, instruction, request, references):
            packet = json.loads(next(record["content"] for record in references if record["role"] == "recovery_context"))
            self.assertFalse(packet["arguments"]["complete"])
            self.assertIn("PRIVATE-ATTEMPT-", packet["arguments"]["excerpt"])
            return dict(action="stop", tasks=[], text="Arguments remain unsuitable")
        initial = plan([goal(sources=False, facts=())], [task("write", "tool", "propose_new_text_file", produces=["report"])])
        result, model = self.run_model([initial, prepared, stop], budget=Budget(max_models=3))
        self.assertNotIn("PRIVATE-ATTEMPT-", json.dumps(result.plan))
        self.assertEqual(result.tool_calls, 0)

    def test_goal_check_keeps_worksheet_selector_out_of_the_file_path(self):
        from openpyxl import Workbook, load_workbook
        self.goal_check_patch.stop()
        destination = self.folder / "book.xlsx"
        workbook = Workbook()
        workbook.active.title = "Data"
        workbook["Data"]["A1"] = "Original"
        workbook["Data"]["B2"] = 4
        workbook.create_sheet("Notes")["A1"] = "Preserve me"
        workbook.save(destination)
        workbook.close()
        draft = goal("change", path="book.xlsx/Data!B2", sources=False, facts=())
        corrected = {**draft, "path": "book.xlsx", "description": "Set Data!B2 to numeric 17 and number format 0.00"}
        initial = plan([draft], [task("old", "tool", "propose_workbook_changes", produces=["change"])])
        revised = dict(tasks=[task("write", "tool", "propose_workbook_changes", produces=["change"])], clarification="")
        prepared = dict(status="result", text="", facts=[], source_observations=[], arguments=dict(relative_path="book.xlsx",
            changes=dict(sheet_name="Data", start_cell="B2", values=[[17]], formats=[dict(cell_range="B2", number_format="0.00")])))
        model = ScriptedModel([revised, prepared], goal_reviews=[dict(decision="revise", goals=[corrected],
            question="", note="The worksheet/cell selector is separate from the file path")])
        result = run_task("Set Data!B2 in book.xlsx to 17 with format 0.00", model, project=self.project,
            policy=self.policy, effort="delegate", session_id=self.session_id)
        self.assertEqual(result.status, "needs_approval", result.text)
        self.assertEqual([receipt.name for receipt in result.receipts], ["propose_workbook_changes"])
        review = result.reviews[0]
        written = perform_edit_action("approve", review.proposal_id, self.project_id, self.session_id, review.token)
        self.assertEqual(written.status, "completed", written.text)
        workbook = load_workbook(destination)
        try:
            self.assertEqual(workbook["Data"]["B2"].value, 17)
            self.assertEqual(workbook["Data"]["B2"].number_format, "0.00")
            self.assertEqual(workbook["Data"]["A1"].value, "Original")
            self.assertEqual(workbook["Notes"]["A1"].value, "Preserve me")
        finally:
            workbook.close()

    def test_selected_zero_argument_listing_executes_without_argument_generation(self):
        (self.folder / "book.xlsx").write_bytes(b"Filename discovery does not parse workbooks")
        initial = plan([goal("files", "evidence", "", True, ())],
            [task("list", "tool", "list_spreadsheets", produces=["files"])])
        result, model = self.run_model([initial])
        self.assertEqual(result.status, "answered", result.text)
        self.assertEqual((result.model_calls, result.tool_calls), (1, 1))
        self.assertEqual([call[0] for call in model.calls], ["planning"])
        self.assertIn("book.xlsx", result.text)

    def test_zero_argument_listing_still_requires_read_permission(self):
        gate = SimpleNamespace(cancelled=False, can_request=lambda *args: True,
            authorise=Mock(return_value=False), progress=Mock())
        initial = plan([goal("files", "evidence", "", True, ())],
            [task("list", "tool", "list_spreadsheets", produces=["files"])])
        result, model = self.run_model([initial], policy=Policy(workspace_read=False, permission_gate=gate))
        self.assertEqual((result.model_calls, result.tool_calls), (1, 0))
        self.assertEqual(result.receipts[0].status, "denied")
        self.assertEqual(result.plan["goals"][0]["status"], "pending")


    def test_replacement_schema_rejects_dependency_on_the_failed_parent_before_dispatch(self):
        initial = plan([goal("answer", "answer", "", False, ())],
            [task("claim", produces=["answer"], tools=["read_project_file"])])
        blocked = dict(status="blocked", text="Need to inspect the file", facts=[], source_observations=[])
        def stale(stage, schema, instruction, request, references):
            fields = schema["properties"]["tasks"]["items"]["properties"]
            self.assertNotIn("claim", fields["depends_on"]["items"]["enum"])
            return dict(action="replace", text="Inspect", tasks=[task("repair_1", "tool", "read_project_file",
                depends=["claim"], produces=["answer"])])
        result, model = self.run_model([initial, blocked, stale], budget=Budget(max_models=3))
        self.assertEqual(result.tool_calls, 0)
        self.assertEqual(result.plan["goals"][0]["status"], "pending")
        self.assertFalse(result.reviews)

    def test_replacement_namespace_excludes_previous_repair_ids(self):
        initial = plan([goal("answer", "answer", "", False, ())],
            [task("repair_1", produces=["answer"], tools=["read_project_file"])])
        blocked = dict(status="blocked", text="Need the source", facts=[], source_observations=[])
        def replace(stage, schema, instruction, request, references):
            fields = schema["properties"]["tasks"]["items"]["properties"]
            self.assertNotIn("repair_1", fields["id"]["enum"])
            return dict(action="replace", text="Inspect", tasks=[task("repair_2", "tool", "read_project_file",
                produces=["answer"])])
        result, model = self.run_model([initial, blocked, replace, read_result,
            lambda stage, schema, instruction, request, references: dict(status="result", text="Priya owns the file",
                facts=[], source_observations=[source_id(references)])])
        self.assertEqual(result.status, "answered", result.text)
        self.assertEqual(result.tool_calls, 1)


if __name__ == "__main__":
    unittest.main()
