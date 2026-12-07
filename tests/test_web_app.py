"""Real local HTTP requests and coordinator runs with scripted local-model replies."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from langchain_core.messages import AIMessage

from capabilities import Budget, Effect, Policy, ToolRegistry
from coordinator import TaskResult
import memory
from web_app import Application, Job, LocalServer


class WebAppTests(unittest.TestCase):
    def setUp(self):
        # These fixtures isolate browser permissions/approval after acceptance.
        review = patch("proposal_review.ProposalReviewer.check", return_value=dict(accepted=True, feedback="Fixture accepted"))
        review.start()
        self.addCleanup(review.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.db_patch = patch.object(memory, "DB_PATH", self.root / "memory.db")
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)
        self.model = Mock()
        self.model.bind_tools.return_value = self.model
        self.model.invoke.return_value = AIMessage(content="A local answer.")
        self.model.select_context.return_value = dict(action="general", project_id=None, text="")
        self.test_jobs = []
        original_init = Job.__init__
        def track_job(job, *args, **kwargs):
            original_init(job, *args, **kwargs)
            self.test_jobs.append(job)
        tracker = patch.object(Job, "__init__", new=track_job)
        tracker.start()
        self.addCleanup(tracker.stop)
        self.app = Application(lambda: self.model)
        self.addCleanup(self.cancel_jobs)
        self.project_id = memory.register_project("Fixture", "Test project", self.root)
        (self.root / "notes.txt").write_text("original\n", encoding="utf-8")

    def cancel_jobs(self):
        """Approval waiters must finish before the temporary database is released."""
        jobs = list(self.test_jobs)
        for job in jobs:
            if job.status not in {"completed", "failed", "cancelled"}:
                job.cancel()
        deadline = time.monotonic() + 3
        while (any(job.pending is not None for job in jobs)
               or any(job.status not in {"completed", "failed", "cancelled"} for job in self.app.jobs.values())):
            if time.monotonic() >= deadline:
                raise AssertionError("A test worker did not stop before database cleanup")
            time.sleep(.01)

    def wait(self, job, predicate):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            snapshot = job.snapshot()
            if predicate(snapshot):
                return snapshot
            time.sleep(.015)
        self.fail(f"Task did not reach expected state: {job.snapshot()}")

    def pending(self, job, effect):
        return self.wait(job, lambda state: state["pending"] and state["pending"]["effect"] == effect)["pending"]

    def finish(self, job):
        return self.wait(job, lambda state: state["status"] in {"completed", "failed", "cancelled"})

    def project(self):
        self.app.change("scope", {"mode": "project", "project": "Fixture"})

    def start(self, task="What does notes.txt contain?", options=None):
        data = self.app.start(task, options or {})
        return self.app.jobs[data["id"]]

    def script_read(self, count=1):
        self.model.invoke.side_effect = [AIMessage(content="", tool_calls=[
            dict(name="read_project_file", args={"relative_path": "notes.txt"}, id=f"read-{i}") for i in range(count)]),
            AIMessage(content="The file says original.")]

    def test_response_mode_validation_rejects_unknown_options_before_starting(self):
        for options in ({"effort": "high"}, {"effort": []}, {"effort": None},
                        {"capability": "delegated"}, {"effort": "auto", "budget": 100}, []):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.app.start("Hello", options)
        self.assertFalse(self.app.jobs)

    def test_instant_mode_preserves_project_read_permission(self):
        self.project()
        self.script_read()
        options = {"effort": "instant"}
        job = self.start(options=options)
        options["effort"] = "delegate"
        pending = self.pending(job, "project_read")
        self.assertEqual(job.options["effort"], "instant")
        job.decide(pending["id"], False)
        finished = self.finish(job)
        self.assertIsNone(finished["result"]["plan"])
        self.assertNotIn("original", finished["result"]["text"])

    def test_manual_delegate_uses_the_normal_read_and_write_popups(self):
        from test_delegation import ScriptedModel, plan, goal, task, read_result, composed
        model = ScriptedModel([plan([goal(facts=())], [task("read", "tool", "read_project_file"),
            task("write", "tool", "propose_new_text_file", depends=["read"], produces=["report"])]),
            read_result, composed])
        self.app.model_factory = lambda: model
        (self.root / "notes.txt").write_text("Owner: Priya\nReference: REF-735\n", encoding="utf-8")
        self.project()
        job = self.start("Prepare report.md from notes.txt", {"effort": "delegate"})
        read = self.pending(job, "project_read")
        job.decide(read["id"], True)
        write = self.pending(job, "file_write")
        self.assertFalse((self.root / "report.md").exists())
        job.decide(write["id"], True)
        self.assertEqual(self.finish(job)["result"]["plan"]["status"], "finished_unverified")
        self.assertIn("REF-735", (self.root / "report.md").read_text())

    def test_delegated_answer_worker_waits_for_read_permission_then_answers(self):
        from test_delegation import ScriptedModel, plan, goal, task, read_result, source_id
        initial = plan([goal("answer", "answer", "", True, ())],
            [task("read_and_answer", "tool", "read_project_file", produces=["answer"])])
        def answer(stage, schema, instruction, request, references):
            return dict(status="result", text="The file says original.", facts=[], source_observations=[source_id(references)])
        self.app.model_factory = lambda: ScriptedModel([initial, read_result, answer])
        self.project()
        job = self.start("Read notes.txt and tell me its contents", {"effort": "delegate"})
        pending = self.pending(job, "project_read")
        self.assertEqual(job.snapshot()["plan"]["goals"][0]["status"], "pending")
        job.decide(pending["id"], True)
        result = self.finish(job)["result"]
        self.assertEqual(result["status"], "answered", result["text"])
        self.assertIn("original", result["text"])
        self.assertEqual((result["model_calls"], result["tool_calls"]), (4, 1))

    def test_single_proposal_worker_uses_separate_read_and_write_approvals(self):
        from test_delegation import ScriptedModel, plan, goal, task, read_result, source_id
        initial = plan([goal(facts=())], [task("report", "tool", "read_project_file",
            tools=["propose_new_text_file"], produces=["report"])])
        selection = dict(action="tool", tool="propose_new_text_file", goal_id="report", text="")
        def prepare(stage, schema, instruction, request, references):
            identifier = source_id(references)
            return dict(status="result", text="", facts=[], source_observations=[identifier], arguments=dict(
                relative_path="report.md", content="Report based on original", content_basis="source_based", source_observations=[identifier]))
        self.app.model_factory = lambda: ScriptedModel([initial, read_result, selection, prepare])
        self.project()
        job = self.start("Read notes.txt and prepare report.md", {"effort": "delegate"})
        read = self.pending(job, "project_read")
        job.decide(read["id"], True)
        write = self.pending(job, "file_write")
        self.assertFalse((self.root / "report.md").exists())
        job.decide(write["id"], True)
        self.assertEqual(self.finish(job)["result"]["plan"]["status"], "finished_unverified")
        self.assertEqual((self.root / "report.md").read_text(), "Report based on original")

    def script_table(self):
        self.model.invoke.side_effect = [
            AIMessage(content="", tool_calls=[dict(name="list_spreadsheets", args={}, id="discover")]),
            AIMessage(content="", tool_calls=[dict(name="propose_workbook_changes", args={"relative_path": "test.xlsx", "changes": {
                "sheet_name": "Example data", "create_sheet": True, "values": [["Item", "Quantity", "Price", "Status"],
                ["Coffee", 2, 3.25, "Ordered"], ["Paper", 4, 1.5, "Received"], ["Ink", 1, 12, "Ordered"],
                ["Folders", 6, 2, "Pending"], ["Tape", 3, 1.25, "Received"]], "as_table": True}}, id="proposal")])]

    def test_arithmetic_needs_neither_permission_nor_model(self):
        job = self.start("2 + 2")
        snapshot = self.finish(job)
        self.assertEqual(snapshot["result"]["text"], "4")
        self.assertEqual(snapshot["events"], [])
        self.assertEqual(memory.get_session(job.session_id)["title"], "2 + 2")
        self.model.invoke.assert_not_called()

    def test_semantic_spreadsheet_discovery_requests_access(self):
        self.project()
        (self.root / "test.xlsx").write_bytes(b"Listing must not parse workbook contents")
        self.model.invoke.side_effect = [AIMessage(content="", tool_calls=[dict(name="list_spreadsheets", args={}, id="discover")]), AIMessage(content="The workbook is test.xlsx.")]
        job = self.start("what spreadsheets can you see")
        request = self.pending(job, "project_read")
        self.assertEqual(request["scope"], str(self.root))
        self.model.invoke.assert_called_once()
        job.decide(request["id"], True)
        result = self.finish(job)
        self.assertEqual(result["result"]["status"], "answered")
        self.assertIn("test.xlsx", result["result"]["text"])
        self.assertEqual((result["result"]["tool_calls"], result["result"]["model_calls"]), (1, 2))

    def test_attached_files_persist_and_request_their_own_read_permission(self):
        self.project()
        with tempfile.TemporaryDirectory() as external:
            first = Path(external) / "reference.txt"
            second = Path(external) / "budget.csv"
            first.write_text("external reference", encoding="utf-8")
            second.write_text("item,amount\nRent,1200\n", encoding="utf-8")
            folder = Path(external) / "source"
            folder.mkdir()
            (folder / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
            session = memory.get_session(self.app.session_id)
            scope = {"id": self.app.session_id, "mode": session["selection_mode"],
                     "project_id": session["project_id"]}
            with patch("windows_dialogs.choose_files", return_value=(str(first), str(second))):
                state = self.app.add_resources("files", scope)
            with patch("windows_dialogs.choose_directory", return_value=str(folder)):
                state = self.app.add_resources("folder", scope)
            self.assertEqual(state["session"]["selection_mode"], "project")
            self.assertEqual(state["session"]["project_id"], self.project_id)
            resource = next(item for item in state["active_project"]["resources"]
                            if item["path"] == str(first))
            self.model.invoke.side_effect = [
                AIMessage(content="", tool_calls=[dict(name=f"attached_{resource['id']}_read_project_file",
                    args={"relative_path": first.name}, id="attached-read")]),
                AIMessage(content="The reference says external reference."),
            ]
            job = self.start("Read reference.txt")
            request = self.pending(job, "project_read")
            self.assertEqual(request["scope"], str(first))
            job.decide(request["id"], True)
            result = self.finish(job)
            self.assertIn("external reference", result["result"]["text"])
            persisted = memory.list_project_resources(self.project_id)
            self.assertEqual({item["path"] for item in persisted}, {str(first), str(second), str(folder)})

    def test_adding_resources_in_infer_mode_keeps_subsequent_tasks_dynamic(self):
        other_root = self.root / "other"
        other_root.mkdir()
        other_id = memory.register_project("Other", "Another project", other_root)
        with tempfile.TemporaryDirectory() as external:
            path = Path(external) / "reference.txt"
            path.write_text("Attached context", encoding="utf-8")
            folder = Path(external) / "references"
            folder.mkdir()
            for kind in ("files", "folder"):
                with self.subTest(kind=kind):
                    memory.save_session_turn(self.app.session_id, self.project_id, "Earlier file work",
                        TaskResult("general", "answered", "unverified", "Earlier result"))
                    before = self.app.state()
                    self.assertEqual(before["session"]["selection_mode"], "auto")
                    self.assertEqual(before["active_project"]["id"], self.project_id)
                    scope = {"id": self.app.session_id, "mode": "auto", "project_id": None}
                    with patch("windows_dialogs.choose_files", return_value=(str(path),)), \
                            patch("windows_dialogs.choose_directory", return_value=str(folder)):
                        state = self.app.add_resources(kind, scope)
                    self.assertEqual(state["session"], before["session"])
                    expected = str(path if kind == "files" else folder)
                    self.assertIn(expected, [r["path"] for r in state["active_project"]["resources"]])
                    self.assertEqual(memory.list_project_resources(other_id), [])
                    # A general question must not inherit the displayed project's scope.
                    self.model.select_context.return_value = dict(action="general", project_id=None, text="")
                    general = self.start("Explain compound interest")
                    self.finish(general)
                    self.assertIsNone(general.project_id)
                    self.assertEqual(general.events, [])
                    self.assertIn("No project selected", self.model.invoke.call_args.args[0][1].content)
                    # Another named project can still be inferred on the next message.
                    self.model.select_context.return_value = dict(action="project", project_id=other_id, text="")
                    other = self.start("List files in Other")
                    self.finish(other)
                    self.assertEqual(other.project_id, other_id)
                    session = memory.get_session(self.app.session_id)
                    self.assertEqual(session["selection_mode"], "auto")
                    self.assertIsNone(session["project_id"])
                    self.assertEqual(memory.list_project_resources(other_id), [])

    def test_adding_resources_requires_a_displayed_project(self):
        for mode in ("auto", "general"):
            with self.subTest(mode=mode):
                self.app.change("scope", {"mode": mode})
                with patch("windows_dialogs.choose_files") as files, \
                        patch("windows_dialogs.choose_directory") as folders:
                    for kind in ("files", "folder"):
                        with self.assertRaisesRegex(ValueError, "Choose a project"):
                            self.app.add_resources(kind)
                    files.assert_not_called()
                    folders.assert_not_called()
                self.assertEqual(memory.get_session(self.app.session_id)["selection_mode"], mode)

    def test_attached_resources_reject_linked_scope_roots(self):
        with tempfile.TemporaryDirectory() as external:
            with patch("scoped_files.Path.is_junction", return_value=True):
                with self.assertRaisesRegex(ValueError, "Symbolic links and junctions"):
                    memory.add_project_resources(self.project_id, [external])

    def test_adding_file_inside_attached_folder_keeps_exact_name_and_file_permission(self):
        self.project()
        with tempfile.TemporaryDirectory() as external:
            folder = Path(external)
            path = folder / "update.txt.txt"
            path.write_text("Reference: amber-731", encoding="utf-8")
            (folder / "sibling.txt").write_text("Outside the file-only grant", encoding="utf-8")
            with patch("windows_dialogs.choose_directory", return_value=str(folder)):
                self.app.add_resources("folder")
            with patch("windows_dialogs.choose_files", return_value=(str(path),)):
                state = self.app.add_resources("files")
                # Selecting it twice must not duplicate the file registration.
                repeated = self.app.add_resources("files")
            self.assertEqual(len(state["active_project"]["resources"]), 2)
            self.assertEqual(state["active_project"]["resources"], repeated["active_project"]["resources"])
            resource = next(r for r in state["active_project"]["resources"] if r["kind"] == "file")
            name = f"attached_{resource['id']}_read_project_file"
            calls = []
            def decide(messages):
                calls.append(messages)
                self.assertIn('"relative_path": "update.txt.txt"', messages[1].content)
                if len(calls) == 1:
                    return AIMessage(content="", tool_calls=[dict(name=name,
                        args={"relative_path": "update.txt.txt"}, id="read")])
                self.assertIn("amber-731", messages[-1].content)
                return AIMessage(content="The reference is amber-731.")
            self.model.invoke.side_effect = decide
            job = self.start("Read the text file I added")
            request = self.pending(job, "project_read")
            self.assertEqual(request["scope"], str(path))
            job.decide(request["id"], True)
            result = self.finish(job)
            self.assertEqual(result["result"]["status"], "answered")
            self.assertIn("amber-731", result["result"]["text"])
            self.assertEqual([event["scope"] for event in job.events], [str(path)])

    def test_adding_file_inside_main_folder_preserves_explicit_reference(self):
        self.project()
        path = self.root / "notes.txt"
        with patch("windows_dialogs.choose_files", return_value=(str(path),)):
            state = self.app.add_resources("files")
        resource = state["active_project"]["resources"][0]
        self.assertEqual(resource["path"], str(path))
        self.model.invoke.side_effect = [AIMessage(content="", tool_calls=[dict(
            name=f"attached_{resource['id']}_read_project_file", args={"relative_path": "notes.txt"}, id="read")]),
            AIMessage(content="The file says original.")]
        job = self.start("Read the file I added")
        request = self.pending(job, "project_read")
        self.assertEqual(request["scope"], str(path))
        job.decide(request["id"], True)
        self.assertIn("original", self.finish(job)["result"]["text"])

    def test_adding_folder_after_selected_file_keeps_both_references(self):
        self.project()
        with tempfile.TemporaryDirectory() as external:
            path = Path(external) / "update.txt"
            path.write_text("Selected file", encoding="utf-8")
            with patch("windows_dialogs.choose_files", return_value=(str(path),)):
                self.app.add_resources("files")
            with patch("windows_dialogs.choose_directory", return_value=external):
                state = self.app.add_resources("folder")
            self.assertEqual({r["path"] for r in state["active_project"]["resources"]}, {str(path), external})

    def test_empty_main_folder_does_not_hide_attached_workbook(self):
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as external:
            path = Path(external) / "attached.xlsx"
            workbook = Workbook()
            workbook.active.title = "Data"
            workbook.active["A1"] = "Attached evidence"
            workbook.save(path)
            workbook.close()
            # Start in automatic mode with a recently used project, as in a new chat.
            memory.save_session_turn(self.app.session_id, self.project_id, "Earlier file work",
                TaskResult("general", "answered", "unverified", "Earlier result"))
            self.app.change("new", {})
            self.app.change("scope", {"mode": "auto"})
            with patch("windows_dialogs.choose_files", return_value=(str(path),)):
                self.app.add_resources("files")
            state = self.app.state()
            self.assertEqual(state["session"]["selection_mode"], "auto")
            self.assertIsNone(state["session"]["project_id"])
            resource = state["active_project"]["resources"][0]
            prefix = f"attached_{resource['id']}"
            calls = []

            def decide(messages):
                calls.append(messages)
                reference = str(messages[1].content)
                self.assertIn('"name": "attached.xlsx"', reference)
                self.assertIn(prefix, reference)
                if len(calls) == 1:
                    return AIMessage(content="", tool_calls=[dict(name="list_spreadsheets", args={}, id="main")])
                if len(calls) == 2:
                    self.assertIn("No permitted spreadsheet filenames", messages[-1].content)
                    self.assertIn("attached.xlsx", messages[-1].content)
                    self.assertIn("contents not opened", messages[-1].content)
                    return AIMessage(content="", tool_calls=[dict(name=prefix + "_inspect_workbook",
                        args={"relative_path": "attached.xlsx"}, id="attached")])
                self.assertIn("Data", messages[-1].content)
                return AIMessage(content="The attached workbook contains the Data worksheet.")

            self.model.invoke.side_effect = decide
            self.model.select_context.return_value = dict(action="project", project_id=self.project_id, text="")
            job = self.start("Can you see the spreadsheet I attached?")
            main = self.pending(job, "project_read")
            job.decide(main["id"], True)
            attached = self.pending(job, "project_read")
            self.assertEqual(attached["scope"], str(path))
            job.decide(attached["id"], True)
            result = self.finish(job)
            self.assertIn("Data worksheet", result["result"]["text"])
            self.assertEqual([event["scope"] for event in job.events], [str(self.root), str(path)])

    def test_attachment_denial_never_opens_the_file(self):
        self.project()
        with tempfile.TemporaryDirectory() as external:
            path = Path(external) / "reference.txt"
            path.write_text("Private fixture", encoding="utf-8")
            resource = memory.add_project_resources(self.project_id, [path])[0]
            self.model.invoke.side_effect = [AIMessage(content="", tool_calls=[dict(
                name=f"attached_{resource['id']}_read_project_file", args={"relative_path": path.name}, id="denied")])]
            original_open = Path.open
            def guarded_open(selected, *args, **kwargs):
                if selected == path:
                    raise AssertionError("Denied file was opened")
                return original_open(selected, *args, **kwargs)
            with patch("project_tools.Path.open", new=guarded_open):
                job = self.start("Read the attached reference.txt")
                request = self.pending(job, "project_read")
                job.decide(request["id"], False)
                result = self.finish(job)
            self.assertNotEqual(result["result"]["status"], "failed")
            self.assertIn("Permission denied", result["result"]["text"])

    def test_attached_notes_to_reviewed_report_with_file_buttons_and_progress(self):
        self.project()
        with tempfile.TemporaryDirectory() as external:
            path = Path(external) / "meeting.txt"
            path.write_text("Launch date: 14 March. Owner: Priya.", encoding="utf-8")
            resource = memory.add_project_resources(self.project_id, [path])[0]
            calls = []
            def decide(messages):
                calls.append(messages)
                if len(calls) == 1:
                    return AIMessage(content="", tool_calls=[dict(name=f"attached_{resource['id']}_read_project_file",
                        args={"relative_path": path.name}, id="notes")])
                self.assertIn("14 March", messages[-1].content)
                return AIMessage(content="", tool_calls=[dict(name="propose_new_text_file", args={
                    "relative_path": "report.md", "content_basis": "source_based", "source_observations": ["notes"],
                    "content": "# Launch report\n\nOwner: Priya. Launch: 14 March.\n\nSource: meeting.txt\n"}, id="report")])
            self.model.invoke.side_effect = decide
            job = self.start("Read the attached meeting notes and create report.md in this project")
            read = self.pending(job, "project_read")
            self.assertEqual(read["scope"], str(path))
            self.assertEqual(job.snapshot()["activity"][-1]["stage"], "waiting")
            job.decide(read["id"], True)
            project_read = self.pending(job, "project_read")
            job.decide(project_read["id"], True)
            write = self.pending(job, "file_write")
            self.assertIn("+Owner: Priya. Launch: 14 March.", write["detail"])
            self.assertFalse((self.root / "report.md").exists())
            self.assertFalse(any(turn["files"] for turn in self.app.state()["history"]))
            job.decide(write["id"], True)
            result = self.finish(job)
            self.assertEqual(result["result"]["status"], "completed")
            self.assertIn("14 March", (self.root / "report.md").read_text())
            stages = [item["stage"] for item in result["activity"]]
            for stage in ("thinking", "reading", "preparing", "waiting", "saving", "completed"):
                self.assertIn(stage, stages)
            state = self.app.state()
            files = [file for turn in state["history"] for file in turn["files"]]
            self.assertEqual([file["filename"] for file in files], ["report.md"])
            scope = {"id": state["session"]["id"], "mode": state["session"]["selection_mode"],
                     "project_id": state["session"]["project_id"]}
            with patch("file_results.os.startfile") as start:
                self.app.open_file_result(files[0]["proposal_id"], "file", scope)
                start.assert_called_once_with(str(self.root / "report.md"), "open")
                with self.assertRaises(ValueError):
                    self.app.open_file_result(files[0]["proposal_id"], "file", {**scope, "id": "stale"})

    def test_declined_new_text_file_has_no_result_button(self):
        self.project()
        self.model.invoke.side_effect = [AIMessage(content="", tool_calls=[dict(name="propose_new_text_file",
            args={"relative_path": "declined.txt", "content_basis": "user_supplied", "content": "Do not save"}, id="decline")])]
        job = self.start("Save declined.txt in this project")
        read = self.pending(job, "project_read")
        job.decide(read["id"], True)
        write = self.pending(job, "file_write")
        job.decide(write["id"], False)
        self.finish(job)
        self.assertFalse((self.root / "declined.txt").exists())
        self.assertFalse(any(turn["files"] for turn in self.app.state()["history"]))

    def test_public_page_evidence_can_be_saved_as_a_reviewed_report(self):
        self.project()
        url = "https://www.example.com/launch"
        page = dict(final_url=url, title="Launch notice", retrieved_at="2026-12-02T12:00:00Z",
                    lines=["The launch is scheduled for 14 March."], truncated=False, kind="web_page", ok=True)
        def prepare(messages):
            if not any(getattr(message, "name", None) == "read_public_page" for message in messages):
                return AIMessage(content="", tool_calls=[dict(name="read_public_page", args={"url": url}, id="page")])
            self.assertIn("14 March", messages[-1].content)
            return AIMessage(content="", tool_calls=[dict(name="propose_new_text_file", args={
                "relative_path": "web-report.md", "source_observations": ["page"], "content_basis": "source_based",
                "content": f"# Launch\n\nLaunch: 14 March.\n\nSource: {url}\n"}, id="web-report")])
        self.model.invoke.side_effect = prepare
        with patch("web_tools.fetch_page", return_value=page) as fetch:
            job = self.start(f"Summarise {url} and save web-report.md in this project")
            network = self.pending(job, "network")
            fetch.assert_not_called()
            job.decide(network["id"], True)
            read = self.pending(job, "project_read")
            job.decide(read["id"], True)
            write = self.pending(job, "file_write")
            self.assertIn(url, write["detail"])
            job.decide(write["id"], True)
            result = self.finish(job)
        self.assertEqual(result["result"]["status"], "completed")
        self.assertIn(url, (self.root / "web-report.md").read_text())

    def test_deleting_project_preserves_files_and_chats(self):
        self.project()
        job = self.start("2 + 2")
        self.finish(job)
        with tempfile.TemporaryDirectory() as external:
            resource = Path(external) / "reference.txt"
            resource.write_text("keep this file", encoding="utf-8")
            memory.add_project_resources(self.project_id, [resource])
            session_id = self.app.session_id
            session = memory.get_session(session_id)
            scope = {"id": session_id, "mode": session["selection_mode"],
                     "project_id": session["project_id"]}

            state = self.app.delete_project(self.project_id, scope)

            self.assertIsNone(memory.get_project(self.project_id))
            self.assertEqual(memory.list_project_resources(self.project_id), [])
            self.assertTrue(self.root.is_dir())
            self.assertEqual((self.root / "notes.txt").read_text(encoding="utf-8"), "original\n")
            self.assertEqual(resource.read_text(encoding="utf-8"), "keep this file")
            self.assertEqual(memory.get_session(session_id)["selection_mode"], "auto")
            self.assertEqual(state["session"]["id"], session_id)
            self.assertIsNone(state["active_project"])
            self.assertEqual([turn["task"] for turn in state["history"]], ["2 + 2"])

    def test_deleting_chat_removes_saved_history_and_opens_a_fresh_chat(self):
        job = self.start("2 + 2")
        self.finish(job)
        old_session_id = self.app.session_id
        with memory.connect() as conn:
            run_id = conn.execute("SELECT run_id FROM session_turns WHERE session_id=?",
                                  (old_session_id,)).fetchone()[0]
            conn.execute("INSERT INTO tool_events VALUES (?, 99, ?)", (run_id, "{}"))
            conn.execute("INSERT INTO ui_permissions VALUES (?, ?, ?, ?, ?, ?, ?)",
                         ("job", old_session_id, "request", "project_read", str(self.root),
                          "denied", "test"))
        session = memory.get_session(old_session_id)
        scope = {"id": old_session_id, "mode": session["selection_mode"],
                 "project_id": session["project_id"]}

        state = self.app.delete_chat(scope)

        self.assertIsNone(memory.get_session(old_session_id))
        self.assertNotEqual(state["session"]["id"], old_session_id)
        self.assertEqual(state["session"]["selection_mode"], "auto")
        self.assertEqual(state["history"], [])
        self.assertEqual([item["id"] for item in state["sessions"]], [state["session"]["id"]])
        with memory.connect() as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM session_turns WHERE session_id=?",
                                           (old_session_id,)).fetchone())
            self.assertIsNone(conn.execute("SELECT 1 FROM task_runs WHERE id=?", (run_id,)).fetchone())
            self.assertIsNone(conn.execute("SELECT 1 FROM tool_events WHERE run_id=?", (run_id,)).fetchone())
            self.assertIsNone(conn.execute("SELECT 1 FROM ui_permissions WHERE session_id=?",
                                           (old_session_id,)).fetchone())

    def test_new_project_and_new_workbook_require_separate_approvals(self):
        from openpyxl import load_workbook
        with tempfile.TemporaryDirectory() as parent:
            workbook_path = Path(parent) / "Household budget" / "Budget.xlsx"
            self.model.invoke.side_effect = [
                AIMessage(content="", tool_calls=[dict(name="request_new_project",
                    args={"name": "Household budget", "description": "Budget spreadsheet", "parent_path": parent}, id="create-project")]),
                AIMessage(content="", tool_calls=[dict(name="propose_new_workbook",
                    args={"relative_path": "Budget.xlsx", "changes": {
                        "sheet_name": "Budget",
                        "values": [["Category", "Amount"], ["Rent", 1200]],
                        "as_table": True, "table_name": "Budget"}}, id="create-workbook")]),
            ]
            with patch("windows_dialogs.choose_directory", return_value=parent) as picker:
                job = self.start("Create a new budgetting spreadsheet")
                create = self.pending(job, "project_create")
                self.assertEqual(create["scope"], f"New project: Household budget\nFolder: {workbook_path.parent}")
                picker.assert_not_called()
                job.decide(create["id"], True)
                read = self.pending(job, "project_read")
                self.assertEqual(read["scope"], str(workbook_path.parent))
                self.assertFalse(workbook_path.exists())
                job.decide(read["id"], True)
                write = self.pending(job, "file_write")
                self.assertIn("CREATE new XLSX workbook", write["detail"])
                self.assertFalse(workbook_path.exists())
                job.decide(write["id"], True)
                result = self.finish(job)
                picker.assert_not_called()
            self.assertEqual(result["status"], "completed", result)
            workbook = load_workbook(workbook_path)
            self.addCleanup(workbook.close)
            self.assertEqual(workbook["Budget"]["A2"].value, "Rent")
            self.assertEqual(memory.get_session(job.session_id)["selection_mode"], "auto")
            self.assertEqual(memory.last_session_project_id(job.session_id),
                             memory.get_project(next(p["id"] for p in memory.list_projects()
                                                     if p["name"] == "Household budget"))["id"])

    def test_approved_project_creation_replaces_the_previous_file_scope(self):
        self.project()
        original = (self.root / "notes.txt").read_bytes()
        with tempfile.TemporaryDirectory() as parent:
            target = Path(parent) / "Separate notes" / "notes.txt"
            self.model.invoke.side_effect = [
                AIMessage(content="", tool_calls=[dict(name="request_new_project",
                    args={"name": "Separate notes", "parent_path": parent}, id="project")]),
                AIMessage(content="", tool_calls=[dict(name="propose_new_text_file",
                    args={"relative_path": "notes.txt", "content": "A new checklist", "content_basis": "generated"}, id="notes")])]
            job = self.start("I would like a separate place for these notes")
            creation = self.pending(job, "project_create")
            job.decide(creation["id"], True)
            read = self.pending(job, "project_read")
            self.assertEqual(read["scope"], str(target.parent))
            job.decide(read["id"], True)
            write = self.pending(job, "file_write")
            self.assertFalse(target.exists())
            job.decide(write["id"], True)
            result = self.finish(job)
            self.assertEqual(result["result"]["status"], "completed")
            self.assertEqual(target.read_text(), "A new checklist")
        self.assertEqual((self.root / "notes.txt").read_bytes(), original)

    def test_new_workbook_approval_never_overwrites_a_new_target(self):
        import re
        from editing import approve_edit, review_edit
        from workbook_changes import create_new_workbook_tool
        target = self.root / "created.xlsx"
        tool = create_new_workbook_tool(self.project_id, self.app.session_id)
        proposal = tool.invoke(dict(name=tool.name, args={
            "relative_path": target.name,
            "changes": {"sheet_name": "Budget", "values": [["Category"], ["Rent"]]},
        }, id="new-workbook", type="tool_call"))
        review = review_edit(proposal.artifact["proposal_id"], self.project_id, self.app.session_id)
        token = re.search(r"(?m)^Approval token: ([0-9a-f]+)$", review)[1]
        target.write_bytes(b"created by another process")
        with self.assertRaisesRegex(ValueError, "target or its parent folder changed"):
            approve_edit(proposal.artifact["proposal_id"], token, self.project_id, self.app.session_id)
        self.assertEqual(target.read_bytes(), b"created by another process")

    def test_denied_new_project_does_not_open_folder_picker(self):
        self.model.invoke.return_value = AIMessage(content="", tool_calls=[dict(name="request_new_project",
            args={"name": "New budget", "description": ""}, id="create-project")])
        with patch("windows_dialogs.choose_directory") as picker:
            job = self.start("Create a new budget spreadsheet")
            request = self.pending(job, "project_create")
            job.decide(request["id"], False)
            self.finish(job)
        picker.assert_not_called()
        self.assertNotIn("New budget", [item["name"] for item in memory.list_projects()])

    def test_name_only_registration_creates_default_folder_and_keeps_existing_folder_option(self):
        default = self.root / "projects"
        with patch.object(memory, "DEFAULT_PROJECTS_DIR", default):
            state = self.app.change("register", {"name": "New project", "path": None})
            project = state["active_project"]
            self.assertEqual(Path(project["root_path"]), default / "New project")
            self.assertTrue((default / "New project").is_dir())
            with self.assertRaises((ValueError, FileExistsError)):
                self.app.change("register", {"name": "New project"})
            with self.assertRaises(ValueError):
                self.app.change("register", {"name": "../escape"})
        existing = self.root / "existing"
        existing.mkdir()
        state = self.app.change("register", {"name": "Existing", "path": str(existing)})
        self.assertEqual(Path(state["active_project"]["root_path"]), existing)

    def test_agent_default_project_requires_approval_without_a_folder_picker(self):
        self.model.invoke.side_effect = [AIMessage(content="", tool_calls=[dict(name="request_new_project",
            args={"name": "Default project"}, id="default-project")]), AIMessage(content="Project created.")]
        default = self.root / "projects"
        with patch.object(memory, "DEFAULT_PROJECTS_DIR", default), \
                patch("windows_dialogs.choose_directory") as picker:
            job = self.start("Create a new project")
            request = self.pending(job, "project_create")
            self.assertIn(str(default / "Default project"), request["scope"])
            self.assertFalse(default.exists())
            job.decide(request["id"], True)
            self.assertEqual(self.finish(job)["status"], "completed")
            self.assertTrue((default / "Default project").is_dir())
            picker.assert_not_called()

    def test_unapproved_project_destination_cannot_be_substituted(self):
        job = Job(self.app.session_id, "Create a new project", {})
        job.bind(None)
        with self.assertRaisesRegex(ValueError, "not been approved"):
            job.create_project("Unapproved", "", str(self.root))
        self.assertFalse((self.root / "Unapproved").exists())

    def test_workbook_example_table_uses_read_and_write_popups(self):
        from openpyxl import Workbook, load_workbook
        self.project()
        path = self.root / "test.xlsx"
        workbook = Workbook()
        workbook.active["A1"] = "Keep this"
        workbook.save(path)
        workbook.close()
        before = path.read_bytes()
        self.script_table()
        job = self.start("make an example table in it with some test data")
        request = self.pending(job, "project_read")
        job.decide(request["id"], True)
        change = self.pending(job, "file_write")
        self.assertEqual(path.read_bytes(), before)
        self.assertIn("EDIT worksheet: Example data", change["detail"])
        self.assertIn("Example data!D6", change["detail"])
        job.decide(change["id"], True)
        result = self.finish(job)
        self.assertEqual(result["result"]["status"], "completed", result)
        self.assertIn("New worksheet: Example data", result["result"]["text"])
        workbook = load_workbook(path)
        self.addCleanup(workbook.close)
        self.assertEqual(workbook["Sheet"]["A1"].value, "Keep this")
        self.assertEqual(workbook["Example data"]["A2"].value, "Coffee")
        self.assertEqual(self.model.invoke.call_count, 2)

    def test_denying_workbook_popup_preserves_file(self):
        from openpyxl import Workbook
        self.project()
        path = self.root / "test.xlsx"
        workbook = Workbook()
        workbook.save(path)
        workbook.close()
        before = path.read_bytes()
        self.script_table()
        job = self.start("Make an example table in it")
        request = self.pending(job, "project_read")
        job.decide(request["id"], True)
        change = self.pending(job, "file_write")
        job.decide(change["id"], False)
        self.finish(job)
        self.assertEqual(path.read_bytes(), before)

    def test_custom_workbook_rejection_approval_and_follow_up(self):
        from openpyxl import Workbook, load_workbook
        self.project()
        path = self.root / "test.xlsx"
        workbook = Workbook()
        workbook.active.title = "Data"
        workbook.save(path)
        workbook.close()
        original = path.read_bytes()
        changes = {"sheet_name": "Data", "values": [["Product", "Quantity"], ["Coffee", 3], ["Paper", 4]],
                   "as_table": True, "table_name": "Supplies", "formats": [{"cell_range": "A1:B1", "bold": True}]}
        for approved in (False, True):
            self.model.invoke.side_effect = None
            self.model.invoke.return_value = AIMessage(content="", tool_calls=[dict(name="propose_workbook_changes",
                args={"relative_path": "test.xlsx", "changes": changes}, id="proposal")])
            job = self.start("Put my coffee and paper quantities into a table in test.xlsx on Data")
            read = self.pending(job, "project_read")
            job.decide(read["id"], True)
            write = self.pending(job, "file_write")
            self.assertEqual(path.read_bytes(), original)
            self.assertIn("Data!B2", write["detail"])
            job.decide(write["id"], approved)
            self.finish(job)
            if not approved:
                self.assertEqual(path.read_bytes(), original)
        self.model.invoke.return_value = AIMessage(content="", tool_calls=[dict(name="propose_workbook_changes",
            args={"relative_path": "test.xlsx", "changes": {"sheet_name": "Data", "start_cell": "B2", "values": [[11]],
                "formats": [{"cell_range": "B2", "number_format": "0.00"}]}}, id="update")])
        job = self.start("Change the coffee quantity to eleven and show two decimal places")
        read = self.pending(job, "project_read")
        job.decide(read["id"], True)
        write = self.pending(job, "file_write")
        self.assertIn("'value': 3", write["detail"])
        self.assertIn("'value': 11", write["detail"])
        job.decide(write["id"], True)
        self.finish(job)
        workbook = load_workbook(path)
        self.addCleanup(workbook.close)
        self.assertEqual(workbook["Data"]["B2"].value, 11)
        self.assertEqual(workbook["Data"]["B2"].number_format, "0.00")
        self.assertEqual(workbook["Data"].tables["Supplies"].ref, "A1:B3")

    def test_tool_waits_for_approval_then_continues_same_run(self):
        self.project()
        self.script_read(2)
        job = self.start()
        request = self.pending(job, "project_read")
        self.assertIn(str(self.root), request["scope"])
        self.assertEqual(len(memory.session_history(job.session_id, self.project_id)), 0)
        job.decide(request["id"], True)
        result = self.finish(job)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["result"]["tool_calls"], 2)
        self.assertEqual(len(result["events"]), 1)
        self.assertEqual(result["events"][0]["decision"], "approved")
        self.assertEqual(len(memory.session_history(job.session_id, self.project_id)), 1)

    def test_denial_prevents_read_and_creates_denied_receipt(self):
        self.project()
        self.script_read()
        with patch("pathlib.Path.read_bytes", side_effect=AssertionError("File must not be read")):
            job = self.start()
            request = self.pending(job, "project_read")
            job.decide(request["id"], False)
            result = self.finish(job)
        self.assertEqual(result["result"]["tool_calls"], 0)
        with memory.connect() as conn:
            receipts = [json.loads(row[0]) for row in conn.execute("SELECT receipt_json FROM tool_events")]
        self.assertEqual(receipts[0]["status"], "denied")

    def test_new_task_requires_a_new_decision(self):
        self.project()
        for _ in range(2):
            self.script_read()
            job = self.start()
            request = self.pending(job, "project_read")
            job.decide(request["id"], True)
            self.finish(job)
        with memory.connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM ui_permissions WHERE decision='approved'").fetchone()[0], 2)

    def test_forged_replayed_and_non_boolean_decisions_are_rejected(self):
        job = Job(self.app.session_id, "Read files", {}, approval_seconds=2)
        job.bind(memory.get_project(self.project_id))
        worker = threading.Thread(target=lambda: job.authorise(Effect.PROJECT_READ, str(self.root)))
        worker.start()
        request = self.pending(job, "project_read")
        with self.assertRaises(ValueError):
            job.decide("invented", True)
        with self.assertRaises(ValueError):
            job.decide(request["id"], "true")
        job.decide(request["id"], False)
        worker.join(2)
        with self.assertRaises(ValueError):
            job.decide(request["id"], True)
        self.assertFalse(worker.is_alive())

    def test_cancellation_unblocks_waiter_without_granting_access(self):
        self.project()
        self.script_read()
        job = self.start()
        request = self.pending(job, "project_read")
        job.cancel()
        result = self.finish(job)
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["result"]["tool_calls"], 0)
        with self.assertRaises(ValueError):
            job.decide(request["id"], True)

    def test_expired_prompt_denies_instead_of_approving(self):
        job = Job(self.app.session_id, "Read", {}, approval_seconds=.04)
        job.bind(memory.get_project(self.project_id))
        self.assertFalse(job.authorise(Effect.PROJECT_READ, str(self.root)))
        self.assertEqual(job.events[0]["decision"], "expired")

    def test_no_cross_scope_or_generic_write_requests(self):
        job = Job(self.app.session_id, "Read https://www.python.org/", {})
        job.bind(memory.get_project(self.project_id))
        for effect, root in ((Effect.PROJECT_READ, self.root / "other"), (Effect.WORKSPACE_READ, None),
                             (Effect.FILE_WRITE, self.root), (Effect.COMMAND, self.root), (Effect.EXTERNAL_WRITE, None)):
            self.assertFalse(job.authorise(effect, root))
        self.assertFalse(job.authorise(Effect.NETWORK, url="https://127.0.0.1/"))
        self.assertTrue(job.can_request(Effect.NETWORK, url="https://example.com/"))
        self.assertEqual(job.events, [])

    def test_requestable_capabilities_do_not_depend_on_message_phrases(self):
        for task in ("Hello", "Could you arrange this for me?", "Research a topic", "A standalone request"):
            with self.subTest(task=task):
                job = Job(self.app.session_id, task, {})
                job.bind(None)
                self.assertTrue(job.can_request(Effect.PROJECT_CREATE))
                self.assertTrue(job.can_request(Effect.WEB_SEARCH, query="a model-selected query"))
                self.assertTrue(job.can_request(Effect.NETWORK, url="https://example.com/a-model-selected-page"))
                self.assertIsNone(job.pending)
                self.assertEqual(job.events, [])

    def test_advertising_tools_never_opens_a_permission_request(self):
        job = Job(self.app.session_id, "Read", {})
        job.bind(memory.get_project(self.project_id))
        policy = Policy(workspace_read=False, permission_gate=job)
        from project_tools import create_project_tools
        registry = ToolRegistry()
        for tool in create_project_tools(str(self.root)):
            registry.register(tool, Effect.PROJECT_READ, str(self.root))
        self.assertTrue(registry.available(policy))
        self.assertIsNone(job.pending)
        registry.call("read_project_file", {"relative_path": "notes.txt"}, policy, Budget(max_tools=0))
        self.assertIsNone(job.pending)

    def test_project_cannot_switch_while_waiting_for_permission(self):
        self.project()
        self.script_read()
        job = self.start()
        self.pending(job, "project_read")
        with self.assertRaises(ValueError):
            self.app.change("scope", {"mode": "general"})
        job.cancel()
        self.finish(job)

    def test_stale_browser_scope_cannot_launch_a_task(self):
        old = {"id": self.app.session_id, "mode": "general", "project_id": None}
        self.project()
        with self.assertRaises(ValueError):
            self.app.start("2+2", {}, expected_scope=old)

    def test_infer_attachment_guard_checks_displayed_project_without_pinning(self):
        self.app.change("scope", {"mode": "auto"})
        memory.save_session_turn(self.app.session_id, self.project_id, "Earlier work",
            TaskResult("general", "answered", "unverified", "Earlier answer"))
        scope = {"id": self.app.session_id, "mode": "auto", "project_id": None,
                 "displayed_project_id": self.project_id}
        beta_root = self.root / "beta"
        beta_root.mkdir()
        beta = memory.register_project("Beta", "Another project", beta_root)
        memory.save_session_turn(self.app.session_id, beta, "New inferred context",
            TaskResult("general", "answered", "unverified", "New answer"))
        with patch("windows_dialogs.choose_files") as picker:
            with self.assertRaisesRegex(ValueError, "another tab"):
                self.app.add_resources("files", scope)
        picker.assert_not_called()
        scope["displayed_project_id"] = beta
        with patch("windows_dialogs.choose_files", return_value=[str(self.root / "notes.txt")]):
            state = self.app.add_resources("files", scope)
        self.assertEqual(state["session"]["selection_mode"], "auto")
        self.assertIsNone(state["session"]["project_id"])
        self.assertEqual(state["active_project"]["id"], beta)
        self.assertEqual(memory.list_project_resources(self.project_id), [])
        self.assertEqual(memory.list_project_resources(beta)[0]["path"], str(self.root / "notes.txt"))

    def test_shutdown_denies_waiting_permission_and_rejects_new_work(self):
        self.project()
        self.script_read()
        job = self.start()
        self.pending(job, "project_read")
        server = LocalServer(0, self.app)
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        server.begin_shutdown()
        with self.assertRaisesRegex(ValueError, "shutting down"):
            self.app.start("2+2", {})
        serving.join(3)
        self.assertFalse(serving.is_alive())
        job.worker.join(3)
        self.assertFalse(job.worker.is_alive())
        self.assertTrue(job.cancelled)
        self.assertIsNone(job.pending)

    def test_shutdown_waits_for_in_flight_model_before_closing(self):
        started, release = threading.Event(), threading.Event()
        def respond(_messages):
            started.set()
            release.wait(5)
            return AIMessage(content="", tool_calls=[dict(name="calculator", args={"expression": "2+2"}, id="late")])
        self.model.invoke.side_effect = respond
        job = self.start("Please calculate an example")
        self.assertTrue(started.wait(2))
        server = LocalServer(0, self.app)
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(release.set)
        server.begin_shutdown()
        serving.join(.1)
        self.assertTrue(serving.is_alive())
        release.set()
        serving.join(3)
        job.worker.join(3)
        self.assertFalse(serving.is_alive())
        self.assertFalse(job.worker.is_alive())
        self.assertEqual(job.result["tool_calls"], 0)

    def test_report_composition_progress_and_cancellation_never_publish_drafts(self):
        from langchain_core.messages import AIMessageChunk
        from local_model import LocalAgentModel
        self.project()
        started, release, closed = threading.Event(), threading.Event(), threading.Event()
        def composing():
            try:
                yield AIMessageChunk(content="", additional_kwargs={"reasoning_content": "PRIVATE-REPORT-DRAFT"})
                started.set()
                release.wait(5)
                yield AIMessageChunk(content=json.dumps(dict(relative_path="report.md", content="Unapproved content",
                    content_basis="user_supplied", source_observations=[])), response_metadata={"done_reason": "stop"})
            finally:
                closed.set()
        chat = Mock(model="qwen3:4b")
        chat.bind.return_value = chat
        chat.stream.side_effect = [iter([AIMessageChunk(content=json.dumps(dict(objective="Create the supplied report",
            action="propose_new_text_file", arguments={}, text="")), response_metadata={"done_reason": "stop"})]), composing()]
        self.model = LocalAgentModel(chat)
        self.addCleanup(release.set)
        job = self.start("Create report.md using this supplied text: a complete report.")
        self.assertTrue(started.wait(5))
        snapshot = job.snapshot()
        self.assertTrue(any(step["stage"] == "composing" for step in snapshot["activity"]))
        self.assertNotIn("PRIVATE-REPORT-DRAFT", json.dumps(snapshot))
        self.assertIsNone(snapshot["pending"])
        job.cancel()
        release.set()
        result = self.finish(job)
        self.assertTrue(closed.is_set())
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["result"]["tool_calls"], 0)
        self.assertEqual(result["result"]["diagnostics"][-1]["outcome"], "cancelled")
        self.assertFalse((self.root / "report.md").exists())
        self.assertEqual((self.root / "notes.txt").read_text(encoding="utf-8"), "original\n")

    def test_file_change_requires_separate_exact_diff_approval(self):
        self.project()
        self.model.invoke.side_effect = [AIMessage(content="", tool_calls=[dict(name="propose_text_edit",
            args={"relative_path": "notes.txt", "old_text": "original", "new_text": "updated"}, id="edit-1")]),
            AIMessage(content="The edit is proposed.")]
        job = self.start("Replace original with updated in notes.txt")
        read = self.pending(job, "project_read")
        job.decide(read["id"], True)
        write = self.pending(job, "file_write")
        self.assertEqual((self.root / "notes.txt").read_text(), "original\n")
        self.assertIn("-original", write["detail"])
        self.assertIn("+updated", write["detail"])
        self.assertNotIn("Approval token:", write["detail"])
        job.decide(write["id"], True)
        result = self.finish(job)
        self.assertEqual(result["result"]["status"], "completed", result)
        self.assertEqual((self.root / "notes.txt").read_text(), "updated\n")
        self.assertEqual(result["result"]["model_calls"], 1)
        self.assertEqual(result["result"]["tool_calls"], 1)
        self.assertEqual(result["result"]["diagnostics"][0]["selected_tool"], "propose_text_edit")
        with memory.connect() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM edit_events WHERE event='reviewed'").fetchone()[0], 1)
            saved = conn.execute("SELECT result FROM task_runs").fetchall()
        self.assertTrue(all("Approval token:" not in row[0] for row in saved))

    def test_denying_file_change_keeps_original_bytes(self):
        self.project()
        before = (self.root / "notes.txt").read_bytes()
        self.model.invoke.side_effect = [AIMessage(content="", tool_calls=[dict(name="propose_text_edit",
            args={"relative_path": "notes.txt", "old_text": "original", "new_text": "updated"}, id="edit-1")]),
            AIMessage(content="An edit is proposed.")]
        job = self.start("Replace original with updated in notes.txt")
        read = self.pending(job, "project_read")
        job.decide(read["id"], True)
        write = self.pending(job, "file_write")
        job.decide(write["id"], False)
        self.finish(job)
        self.assertEqual((self.root / "notes.txt").read_bytes(), before)
        self.assertEqual(job.events[-1]["decision"], "denied")

    def test_stale_file_cannot_be_written_after_popup_review(self):
        self.project()
        self.model.invoke.side_effect = [AIMessage(content="", tool_calls=[dict(name="propose_text_edit",
            args={"relative_path": "notes.txt", "old_text": "original", "new_text": "updated"}, id="edit-1")]),
            AIMessage(content="An edit is proposed.")]
        job = self.start("Replace original with updated in notes.txt")
        read = self.pending(job, "project_read")
        job.decide(read["id"], True)
        write = self.pending(job, "file_write")
        (self.root / "notes.txt").write_text("Changed by another process\n", encoding="utf-8")
        job.decide(write["id"], True)
        result = self.finish(job)
        self.assertEqual(result["result"]["status"], "failed")
        self.assertEqual((self.root / "notes.txt").read_text(), "Changed by another process\n")

    def test_git_requires_both_popups_before_dispatch(self):
        from langchain_core.tools import tool
        @tool(response_format="content_and_artifact")
        def mcp_git_status() -> tuple:
            """Fixture Git status."""
            return "Fixture status", {"ok": True, "kind": "mcp_git"}
        self.project()
        self.model.invoke.side_effect = [AIMessage(content="", tool_calls=[dict(name="mcp_git_status", args={}, id="git")]), AIMessage(content="Fixture status.")]
        with patch("mcp_adapter.create_git_tools", return_value=[mcp_git_status]):
            job = self.start("git status")
            read = self.pending(job, "project_read")
            job.decide(read["id"], True)
            git = self.pending(job, "mcp_git_read")
            self.assertIsNone(job.result)
            job.decide(git["id"], True)
            result = self.finish(job)
        self.assertEqual(result["result"]["tool_calls"], 1)
        self.assertEqual(result["result"]["model_calls"], 2)
        self.assertEqual([event["effect"] for event in job.events], ["project_read", "mcp_git_read"])

    def test_web_read_is_paused_before_fetch_and_bound_to_exact_url(self):
        from web_tools import create_web_tools
        job = Job(self.app.session_id, "Read https://www.python.org/", {})
        job.bind(None)
        policy = Policy(workspace_read=False, permission_gate=job)
        registry = ToolRegistry()
        registry.register(create_web_tools(permission_gate=job)[0], Effect.NETWORK)
        results = []
        with patch("web_tools.fetch_page", side_effect=ValueError("Fixture fetch")) as fetch:
            worker = threading.Thread(target=lambda: results.append(registry.call("read_public_page",
                {"url": "https://www.python.org/"}, policy, Budget())))
            worker.start()
            request = self.pending(job, "network")
            fetch.assert_not_called()
            job.decide(request["id"], True)
            worker.join(2)
            fetch.assert_called_once_with("https://www.python.org/")
        self.assertEqual(results[0].status, "failed")

    def test_web_search_requires_query_specific_approval_before_fetch(self):
        from web_tools import create_web_tools
        job = Job(self.app.session_id, "Help me understand this topic", {})
        job.bind(None)
        policy = Policy(workspace_read=False, permission_gate=job)
        registry = ToolRegistry()
        registry.register(create_web_tools(permission_gate=job)[1], Effect.WEB_SEARCH)
        results = []
        with patch("web_tools.fetch_search_results", side_effect=ValueError("Fixture search")) as search:
            worker = threading.Thread(target=lambda: results.append(registry.call("search_public_web",
                {"query": "cats"}, policy, Budget())))
            worker.start()
            request = self.pending(job, "web_search")
            self.assertEqual(request["scope"], "cats")
            self.assertIn("exact query", request["detail"])
            search.assert_not_called()
            job.decide(request["id"], True)
            worker.join(2)
            search.assert_called_once_with("cats")
        self.assertEqual(results[0].status, "failed")

    def test_search_approval_cannot_authorise_a_different_query(self):
        from web_tools import create_web_tools
        job = Job(self.app.session_id, "Help with this topic", {})
        job.bind(None)
        policy = Policy(workspace_read=False, permission_gate=job)
        registry = ToolRegistry()
        registry.register(create_web_tools(permission_gate=job)[1], Effect.WEB_SEARCH)
        results = []
        def search():
            for query in ("first query", "different query"):
                results.append(registry.call("search_public_web", {"query": query}, policy, Budget()))
        worker = threading.Thread(target=search, daemon=True)
        def stop_worker():
            job.cancel()
            worker.join(2)
        self.addCleanup(stop_worker)
        with patch("web_tools.fetch_search_results", return_value=dict(ok=True, kind="web_search",
                query="first query", provider="Fixture", retrieved_at="now", results=[])) as fetch:
            worker.start()
            first = self.pending(job, "web_search")
            self.assertEqual(first["scope"], "first query")
            job.decide(first["id"], True)
            second = self.pending(job, "web_search")
            self.assertEqual(second["scope"], "different query")
            job.decide(second["id"], False)
            worker.join(2)
            fetch.assert_called_once_with("first query")
        self.assertEqual([receipt.status for receipt in results], ["succeeded", "denied"])

    def test_real_http_requires_cookie_origin_and_current_scope(self):
        server = LocalServer(0, self.app)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        origin = f"http://127.0.0.1:{server.server_port}"
        def request(method, path, data=None, headers=None):
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            body = json.dumps(data) if data is not None else None
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            result = response.status, dict(response.getheaders()), response.read()
            connection.close()
            return result
        status, headers, page = request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"permission-title", page)
        self.assertIn(b"Add files", page)
        self.assertIn(b"Delete chat", page)
        self.assertIn(b"Delete project", page)
        self.assertNotIn(b"Task details", page)
        self.assertNotIn(b"Folder path", page)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        self.assertEqual(request("GET", "/api/state")[0], 403)
        self.assertEqual(request("GET", "/api/state", headers={"Cookie": cookie, "Host": "evil.example"})[0], 403)
        auth = {"Cookie": cookie, "Content-Type": "application/json", "Origin": origin}
        self.assertEqual(request("POST", "/api/new", {}, {**auth, "Origin": "https://evil.example"})[0], 403)
        self.assertEqual(request("POST", "/api/new", {}, {"Cookie": cookie, "Content-Type": "application/json"})[0], 403)
        self.assertEqual(request("POST", "/api/tasks", {"task": "2+2"}, auth)[0], 400)
        data = {"task": "2+2", "scope": {"id": self.app.session_id, "mode": "auto", "project_id": None}}
        status, _, raw = request("POST", "/api/tasks", data, auth)
        self.assertEqual(status, 202)
        self.finish(self.app.jobs[json.loads(raw)["id"]])
        state = self.app.state()
        scope = {"id": state["session"]["id"], "mode": state["session"]["selection_mode"],
                 "project_id": state["session"]["project_id"]}
        status, _, raw = request("POST", "/api/delete-chat", {"scope": scope}, auth)
        self.assertEqual(status, 200)
        new_state = json.loads(raw)
        self.assertNotEqual(new_state["session"]["id"], scope["id"])
        status, _, raw = request("POST", "/api/scope", {
            "mode": "project", "project": "Fixture",
        }, auth)
        self.assertEqual(status, 200)
        new_state = json.loads(raw)
        scope = {"id": new_state["session"]["id"], "mode": new_state["session"]["selection_mode"],
                 "project_id": new_state["session"]["project_id"]}
        status, _, raw = request("POST", "/api/delete-project", {
            "project_id": self.project_id, "scope": scope,
        }, auth)
        self.assertEqual(status, 200)
        self.assertIsNone(json.loads(raw)["active_project"])
        self.assertEqual(request("GET", "/../memory.py")[0], 403)
        self.assertEqual(request("POST", "/api/shutdown", {}, {"Origin": origin, "Content-Type": "application/json"})[0], 403)
        status, _, raw = request("GET", "/api/instance", headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        self.assertEqual(Path(json.loads(raw)["root"]), Path(__file__).resolve().parents[1])
        self.assertEqual(request("POST", "/api/shutdown", {}, auth)[0], 202)
        thread.join(3)
        self.assertFalse(thread.is_alive())


if __name__ == "__main__":
    unittest.main()
