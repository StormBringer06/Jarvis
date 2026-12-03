from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from langchain_core.messages import AIMessage

import main
import memory
from coordinator import TaskResult, run_task
from sessions import ChatSession, chat_loop, command


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db_patch = patch.object(memory, "DB_PATH", self.root / "memory.db")
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)
        memory.init_database()
        self.alpha = memory.register_project("Alpha", "First project", self.root)
        second = self.root / "second"
        second.mkdir()
        self.beta = memory.register_project("Beta", "Second project", second)
        self.model = Mock()
        self.model.bind_tools.return_value = self.model
        self.model.invoke.return_value = AIMessage(content="Acknowledged.")
        self.model.select_context.return_value = dict(action="general", project_id=None, text="")

    def reply(self, text="Saved response"):
        return TaskResult("general", "answered", "unverified", text)

    def test_session_survives_a_new_instance_and_retains_turn_order(self):
        session = ChatSession(self.model)
        session.run_turn("2 + 2")
        resumed = ChatSession(self.model, session.session_id)
        with patch("sessions.run_task", return_value=self.reply()) as runner:
            resumed.run_turn("What was the result?")
        self.assertEqual(runner.call_args.kwargs["conversation"][0]["result"], "4")
        self.assertEqual([turn["task"] for turn in memory.session_history(session.session_id, None)],
                         ["2 + 2", "What was the result?"])

    def test_project_switches_isolate_history_and_returning_restores_its_scope(self):
        session = ChatSession(self.model, mode="project", project_id=self.alpha)
        with patch("sessions.run_task", return_value=self.reply("Alpha-only content")):
            session.run_turn("Alpha request")
        session.select("project", "Beta")
        with patch("sessions.run_task", return_value=self.reply("Beta content")) as runner:
            session.run_turn("Beta request")
        self.assertEqual(runner.call_args.kwargs["conversation"], [])
        session.select("general")
        with patch("sessions.run_task", return_value=self.reply()) as runner:
            session.run_turn("General request")
        self.assertEqual(runner.call_args.kwargs["conversation"], [])
        session.select("project", "Alpha")
        with patch("sessions.run_task", return_value=self.reply()) as runner:
            session.run_turn("Continue this project")
        context = str(runner.call_args.kwargs["conversation"])
        self.assertIn("Alpha-only", context)
        self.assertNotIn("Beta content", context)

    def test_inferred_file_visibility_uses_project_context_without_granting_access(self):
        session = ChatSession(self.model)
        memory.save_session_turn(session.session_id, self.alpha, "Earlier file work", self.reply())
        for task, expected in [("Can you see the file I attached?", self.alpha),
                               ("Can you see why the sky looks blue?", None)]:
            with self.subTest(task=task), patch("sessions.run_task", return_value=self.reply()) as runner:
                self.model.select_context.return_value = dict(action="project" if expected else "general",
                    project_id=expected, text="")
                session.run_turn(task)
                project = runner.call_args.kwargs["project"]
                self.assertEqual(project["id"] if project else None, expected)
                self.assertFalse(runner.call_args.kwargs["policy"].project_read_roots)
                self.assertEqual(memory.get_session(session.session_id)["selection_mode"], "auto")

    def test_other_sessions_never_supply_history(self):
        first, second = ChatSession(self.model), ChatSession(self.model)
        first.run_turn("2+2")
        self.assertEqual(memory.session_history(second.session_id, None), [])

    def test_project_read_grant_is_consumed_after_one_task(self):
        session = ChatSession(self.model, mode="project", project_id=self.alpha)
        session.allow_read()
        with patch("sessions.run_task", side_effect=lambda *args, **kwargs: self.reply()) as runner:
            session.run_turn("First")
            first_policy = runner.call_args.kwargs["policy"]
            session.run_turn("Second")
            second_policy = runner.call_args.kwargs["policy"]
        self.assertTrue(first_policy.project_read_roots)
        self.assertFalse(second_policy.project_read_roots)

    def test_search_query_grant_is_exact_and_consumed_after_one_task(self):
        session = ChatSession(self.model)
        session.allow_web(search_queries=["current Python news"])
        with patch("sessions.run_task", side_effect=lambda *args, **kwargs: self.reply()) as runner:
            session.run_turn("Search the web for current Python news")
            first_policy = runner.call_args.kwargs["policy"]
            session.run_turn("Another request")
            second_policy = runner.call_args.kwargs["policy"]
        self.assertEqual(first_policy.web_search_queries, frozenset(["current Python news"]))
        self.assertFalse(second_policy.web_search_queries)

    def test_resuming_and_switching_clear_all_pending_grants(self):
        session = ChatSession(self.model, mode="project", project_id=self.alpha)
        session.allow_read()
        session.allow_web(["https://example.com/"])
        resumed = ChatSession(self.model, session.session_id)
        with patch("sessions.run_task", return_value=self.reply()) as runner:
            resumed.run_turn("No grant restored")
        self.assertFalse(runner.call_args.kwargs["policy"].project_read_roots)
        self.assertFalse(runner.call_args.kwargs["policy"].web_read_urls)
        session.select("project", "Beta")
        with patch("sessions.run_task", return_value=self.reply()) as runner:
            session.run_turn("No grant transferred")
        self.assertFalse(runner.call_args.kwargs["policy"].project_read_roots)
        self.assertFalse(runner.call_args.kwargs["policy"].web_read_urls)

    def test_failed_execution_does_not_retain_grants(self):
        session = ChatSession(self.model, mode="project", project_id=self.alpha)
        session.allow_read()
        with patch("sessions.run_task", side_effect=ValueError("failed")), self.assertRaises(ValueError):
            session.run_turn("Failure")
        with patch("sessions.run_task", return_value=self.reply()) as runner:
            session.run_turn("Try again")
        self.assertFalse(runner.call_args.kwargs["policy"].project_read_roots)

    def test_auto_mode_does_not_leak_project_history_to_unrelated_requests(self):
        session = ChatSession(self.model)
        self.model.select_context.side_effect = [dict(action="project", project_id=self.alpha, text=""),
                                                dict(action="general", project_id=None, text="")]
        with patch("sessions.run_task", return_value=self.reply("Alpha history")):
            session.run_turn("Explain Alpha")
        with patch("sessions.run_task", return_value=self.reply()) as runner:
            session.run_turn("Capital of France?")
        self.assertIsNone(runner.call_args.kwargs["project"])
        self.assertEqual(runner.call_args.kwargs["conversation"], [])

    def test_auto_mode_reuses_recent_project_for_file_tasks_in_a_new_chat(self):
        first = ChatSession(self.model)
        self.model.select_context.return_value = dict(action="project", project_id=self.alpha, text="")
        with patch("sessions.run_task", return_value=self.reply()):
            first.run_turn("Inspect Alpha")
        second = ChatSession(self.model)
        with patch("sessions.run_task", return_value=self.reply()) as runner:
            second.run_turn("Read notes.txt")
        self.assertEqual(runner.call_args.kwargs["project"]["id"], self.alpha)

    def test_auto_mode_ambiguity_executes_nothing(self):
        session = ChatSession(self.model)
        self.model.select_context.return_value = dict(action="clarify", project_id=None, text="Which project should I use?")
        with patch("sessions.run_task") as runner:
            result = session.run_turn("Compare Alpha and Beta")
        self.assertEqual(result.status, "needs_input")
        self.assertEqual(result.model_calls, 1)
        runner.assert_not_called()

    def test_pinned_chat_honours_explicit_selection_despite_names_in_the_message(self):
        session = ChatSession(self.model, mode="project", project_id=self.alpha)
        with patch("sessions.run_task", return_value=self.reply()) as runner:
            session.run_turn("Inspect Beta")
        self.assertEqual(runner.call_args.kwargs["project"]["id"], self.alpha)
        self.assertEqual(memory.get_session(session.session_id)["project_id"], self.alpha)
        self.model.select_context.assert_not_called()

    def test_commands_are_host_actions_and_not_model_prompts(self):
        session = ChatSession(self.model)
        self.assertTrue(command(session, "/project Alpha")[0])
        command(session, "/allow-read")
        command(session, "/revoke")
        self.assertIn("project read=no", session.status())
        command(session, "/general")
        with self.assertRaises(ValueError):
            command(session, "/allow-read")
        self.assertFalse(command(session, "/exit")[0])
        self.model.invoke.assert_not_called()

    def test_registration_handles_quoted_paths_and_grants_no_access(self):
        folder = self.root / "Personal Files"
        folder.mkdir()
        session = ChatSession(self.model)
        command(session, f'/register "Personal Work" "{folder}" "Personal project files"')
        self.assertIn("Personal Work", [project["name"] for project in memory.list_projects()])
        self.assertEqual(memory.get_session(session.session_id)["selection_mode"], "auto")
        self.assertIn("project read=no", session.status())

    def test_per_turn_options_and_quoted_sheet_names_are_passed_once(self):
        session = ChatSession(self.model, mode="project", project_id=self.alpha)
        session.allow_read()
        with patch("sessions.run_task", return_value=self.reply()) as runner:
            command(session, '/task --workbook "My Budget.xlsx" --sheet "Monthly Costs" --range A1:D5 -- Preview cells')
        self.assertEqual(runner.call_args.kwargs["workbook"], "My Budget.xlsx")
        self.assertEqual(runner.call_args.kwargs["sheet"], "Monthly Costs")
        self.assertTrue(runner.call_args.kwargs["policy"].project_read_roots)
        self.assertIn("project read=no", session.status())
        with self.assertRaises(ValueError):
            command(session, "/task --help -- Request")

    def test_model_reply_cannot_issue_a_host_permission_command(self):
        session = ChatSession(self.model, mode="project", project_id=self.alpha)
        with patch("sessions.run_task", return_value=self.reply("/allow-read")):
            session.run_turn("Say something")
        self.assertIn("project read=no", session.status())

    def test_duplicate_names_and_missing_roots_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "already exists"):
            memory.register_project("alpha", "Duplicate", self.root)
        with self.assertRaises(ValueError):
            memory.register_project("Missing", "", self.root / "missing")

    def test_history_is_bounded_and_never_becomes_verified_knowledge(self):
        session = ChatSession(self.model)
        for number in range(4):
            with patch("sessions.run_task", return_value=self.reply("x" * 5000)):
                session.run_turn(str(number) * 5000)
        history = memory.session_history(session.session_id, None)
        self.assertEqual(len(history), 4)
        self.assertLessEqual(len(history[0]["task"]), 2000)
        self.assertLessEqual(len(history[0]["result"]), 4000)
        self.assertEqual(history[0]["verification"], "unverified")
        with memory.connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM task_history").fetchone()[0], 0)

    def test_run_and_turn_are_saved_atomically(self):
        session = ChatSession(self.model)
        result = session.run_turn("2+2")
        with memory.connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM task_runs").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM session_turns").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM tool_events").fetchone()[0], 1)
        with self.assertRaises(sqlite3.IntegrityError):
            memory.save_session_turn(session.session_id, None, "Duplicate", result)
        self.assertEqual(len(memory.session_history(session.session_id, None)), 1)

    def test_model_receives_scoped_history_as_reference(self):
        run_task("What did I mention?", self.model, conversation=[
            dict(task="My preferred colour is teal", result="Noted", status="answered", verification="unverified")])
        prompt = str(self.model.invoke.call_args)
        self.assertIn("teal", prompt)
        self.assertIn("not fresh tool evidence", prompt)

    def test_interactive_loop_saves_each_turn_and_handles_eof(self):
        session = ChatSession(self.model)
        lines = iter(["2+2", "/general", "3+4"])
        def read(prompt):
            try:
                return next(lines)
            except StopIteration:
                raise EOFError
        output = []
        chat_loop(session, read=read, output=output.append)
        self.assertEqual([turn["result"] for turn in memory.session_history(session.session_id, None)], ["4", "7"])
        self.assertIn("Saved session", output[-1])

    def test_cli_registration_listing_and_one_turn_resume(self):
        def invoke(args):
            output = StringIO()
            with patch("sys.argv", ["main.py", *args]), patch("main.LocalAgentModel", return_value=self.model), redirect_stdout(output):
                main.cli()
            return output.getvalue()
        self.assertIn("Alpha", invoke(["--list-projects"]))
        self.assertIn("Registered", invoke(["--register-project", "Gamma", "--root", str(self.root)]))
        session = ChatSession(self.model, mode="project", project_id=self.alpha)
        output = invoke(["--session", session.session_id, "--task", "2+2"])
        self.assertIn("completed", output)
        self.assertIn(session.session_id, invoke(["--list-sessions"]))
        self.assertEqual(memory.session_history(session.session_id, self.alpha)[0]["result"], "4")

    def test_cli_interactive_entry_point_keeps_multiple_turns(self):
        output = StringIO()
        with patch("sys.argv", ["main.py", "--chat", "--general"]), \
             patch("sys.stdin", StringIO("2+2\n3+4\n/exit\n")), \
             patch("main.LocalAgentModel", return_value=self.model), redirect_stdout(output):
            main.cli()
        session = memory.list_sessions()[0]
        self.assertEqual([turn["result"] for turn in memory.session_history(session["id"], None)], ["4", "7"])
        self.assertIn("Saved session", output.getvalue())

    def test_cli_resume_honours_saved_general_mode_before_name_matching(self):
        session = ChatSession(self.model, mode="general")
        output = StringIO()
        with patch("sys.argv", ["main.py", "--session", session.session_id, "--task", "Compare Alpha and Beta"]), \
             patch("main.LocalAgentModel", return_value=self.model), redirect_stdout(output):
            main.cli()
        self.assertIn("Acknowledged", output.getvalue())
        self.assertEqual(len(memory.session_history(session.session_id, None)), 1)

    def test_git_mcp_grants_expire_and_switching_or_resuming_clears_them(self):
        session = ChatSession(self.model, mode="project", project_id=self.alpha)
        command(session, "/allow-read")
        command(session, "/allow-mcp-git")
        with patch("sessions.run_task", side_effect=lambda *args, **kwargs: self.reply()) as runner:
            command(session, "/task --git-view status -- Read Git status")
            policy = runner.call_args.kwargs["policy"]
            self.assertTrue(policy.mcp_git_roots)
            self.assertTrue(policy.project_read_roots)
            self.assertEqual(runner.call_args.kwargs["git_view"], "status")
            session.run_turn("Next request")
            self.assertFalse(runner.call_args.kwargs["policy"].mcp_git_roots)
        session.allow_mcp_git()
        resumed = ChatSession(self.model, session.session_id)
        self.assertFalse(resumed._mcp_git_roots)
        session.select("project", "Beta")
        self.assertFalse(session._mcp_git_roots)
        session.select("general")
        with self.assertRaises(ValueError):
            session.allow_mcp_git()

    def test_unknown_session_never_silently_creates_another(self):
        with self.assertRaises(ValueError):
            ChatSession(self.model, "not-a-session")
        self.assertEqual(memory.list_sessions(), [])


if __name__ == "__main__":
    unittest.main()
