"""Semantic context choice is budgeted, constrained and never an access grant."""
import json
from pathlib import Path
import runpy
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from capabilities import Budget
from local_model import LocalAgentModel
import memory
from sessions import ChatSession


class SemanticContextTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        database = patch.object(memory, "DB_PATH", self.root / "history.db")
        database.start()
        self.addCleanup(database.stop)
        memory.init_database()
        self.alpha = memory.register_project("Alpha", "Notes", self.root)
        other = self.root / "other"
        other.mkdir()
        self.beta = memory.register_project("Beta", "Other notes", other)
        self.model = Mock()
        self.model.bind_tools.return_value = self.model
        self.model.invoke.return_value = AIMessage(content="Acknowledged.")

    def test_model_can_choose_context_without_any_matching_words(self):
        self.model.select_context.return_value = dict(action="project", project_id=self.beta, text="")
        session = ChatSession(self.model)
        result = session.run_turn("Please carry on from where we left off")
        self.assertEqual(result.model_calls, 2)
        self.assertEqual(memory.last_session_project_id(session.session_id), self.beta)
        self.assertEqual(memory.get_session(session.session_id)["selection_mode"], "auto")

    def test_quoted_project_name_does_not_force_context(self):
        self.model.select_context.return_value = dict(action="general", project_id=None, text="")
        session = ChatSession(self.model)
        session.run_turn('Write an example sentence containing "Alpha"')
        self.assertIsNone(memory.last_session_project_id(session.session_id))

    def test_invalid_or_incomplete_selection_executes_no_tools(self):
        for decision in (dict(action="project", project_id=9999, text=""),
                         dict(action="project", project_id=True, text=""),
                         dict(action="general", project_id=self.alpha, text=""),
                         dict(action="project", project_id=self.alpha, text="", grant=True)):
            with self.subTest(decision=decision):
                self.model.select_context.return_value = decision
                result = ChatSession(self.model).run_turn("Use the relevant notes")
                self.assertEqual(result.status, "needs_input")
                self.assertEqual((result.model_calls, result.tool_calls), (1, 0))
        self.model.invoke.assert_not_called()

    def test_context_inference_shares_the_execution_budget(self):
        self.model.select_context.return_value = dict(action="project", project_id=self.alpha, text="")
        budget = Budget(max_models=1)
        result = ChatSession(self.model).run_turn("Use the relevant notes", budget=budget)
        self.assertEqual((result.status, result.model_calls, result.tool_calls), ("partial", 1, 0))
        self.model.invoke.assert_not_called()
        self.model.select_context.assert_called_once()

    def test_cli_cannot_pregrant_a_root_chosen_only_by_the_model(self):
        from contextlib import redirect_stderr
        from io import StringIO
        import main
        for flag in ("--allow-project-read", "--allow-mcp-git"):
            with self.subTest(flag=flag), patch.object(sys, "argv", ["main.py", flag, "--task", "Use the relevant notes"]), \
                    patch("main.LocalAgentModel", return_value=self.model) as constructor, redirect_stderr(StringIO()):
                with self.assertRaises(SystemExit):
                    main.cli()
                constructor.assert_not_called()

    def test_explicit_modes_do_not_invoke_context_selection(self):
        for mode, project_id in (("general", None), ("project", self.alpha)):
            with self.subTest(mode=mode):
                session = ChatSession(self.model, mode=mode, project_id=project_id)
                session.run_turn("Discuss Beta")
                self.assertEqual(memory.get_session(session.session_id)["project_id"], project_id)
        self.model.select_context.assert_not_called()

    def test_context_history_excludes_other_chats_and_assistant_source_contents(self):
        session = ChatSession(self.model)
        from coordinator import TaskResult
        memory.save_session_turn(session.session_id, self.alpha, "Read my notes",
            TaskResult("general", "answered", "unverified", "Private source content"))
        memory.save_session_turn(session.session_id, self.alpha, "File change decision",
            TaskResult("apply_edit", "completed", "file_write_evidence", "Host review content"))
        memory.save_session_turn(session.session_id, self.alpha, "File change decision",
            TaskResult("general", "answered", "unverified", "A real user request with the same words"))
        other = ChatSession(self.model)
        memory.save_session_turn(other.session_id, self.beta, "Other chat's private request",
            TaskResult("general", "answered", "unverified", "Other private result"))
        self.model.select_context.return_value = dict(action="general", project_id=None, text="")
        session.run_turn("Now a different question")
        history = self.model.select_context.call_args.kwargs["history"]
        self.assertEqual(history, [dict(request="Read my notes", project_id=self.alpha),
                                   dict(request="File change decision", project_id=self.alpha)])


class AdapterContextTests(unittest.TestCase):
    def test_cancellation_blocks_even_preapproved_compute_after_inference(self):
        from capabilities import Policy
        from coordinator import run_task
        from types import SimpleNamespace
        gate = SimpleNamespace(cancelled=False)
        model = Mock()
        model.bind_tools.return_value = model
        def respond(messages):
            gate.cancelled = True
            return AIMessage(content="", tool_calls=[dict(name="calculator", args={"expression": "2+2"}, id="late")])
        model.invoke.side_effect = respond
        # Only computation is advertised; the gate is not used to grant other effects.
        gate.can_request = lambda effect, root=None: False
        result = run_task("Please calculate a result", model, capability="general",
                          policy=Policy(workspace_read=False, permission_gate=gate))
        self.assertEqual(result.tool_calls, 0)
        self.assertEqual(result.receipts[0].status, "denied")
        self.assertEqual(result.model_calls, 1)

    def test_context_schema_and_generation_are_bounded(self):
        chat = Mock(model="qwen3:4b")
        chat.bind.return_value = chat
        chat.invoke.return_value = AIMessage(content=json.dumps(dict(context="project:7", text="")))
        model = LocalAgentModel(chat)
        result = model.select_context("Work on the attachment", [dict(id=7, name="Fixture", description="Notes",
            resources=[dict(path="C:/somewhere/update.txt.txt", kind="file")])])
        self.assertEqual(result["project_id"], 7)
        options = chat.bind.call_args.kwargs
        self.assertFalse(options["reasoning"])
        self.assertEqual(options["format"]["properties"]["context"]["enum"], ["general", "project:7", "clarify"])
        self.assertIn("update.txt.txt", chat.invoke.call_args.args[0][-1].content)
        chat.invoke.return_value = AIMessage(content="", response_metadata={"done_reason": "length"})
        with self.assertRaises(ValueError):
            model.select_context("Work on the attachment", [dict(id=7, name="Fixture")])

    def test_coordinator_instructions_reach_the_actual_model(self):
        chat = Mock(model="fixture")
        chat.bind.return_value = chat
        chat.invoke.return_value = AIMessage(content=json.dumps(dict(objective="Reply", action="answer", arguments={}, text="Hello")))
        LocalAgentModel(chat).invoke([SystemMessage(content="Trusted coordinator contract"), HumanMessage(content="Hello")])
        self.assertIn("Trusted coordinator contract", chat.invoke.call_args.args[0][0].content)


class ManualScriptImportTests(unittest.TestCase):
    def test_manual_scripts_do_not_touch_the_registry_or_infer_on_import(self):
        router = ModuleType("router")
        router.select_project = Mock(side_effect=AssertionError("Inference during test discovery"))
        with patch.dict(sys.modules, {"router": router}), \
                patch.object(memory, "init_database", side_effect=AssertionError("Registry access on import")), \
                patch.object(memory, "list_projects", side_effect=AssertionError("Registry access on import")):
            for name in ("setup_projects.py", "register_test.py", "test_router.py"):
                with self.subTest(name=name):
                    runpy.run_path(str(Path(__file__).resolve().parents[1] / name))


if __name__ == "__main__":
    unittest.main()
