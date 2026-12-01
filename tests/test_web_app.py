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
import memory
from web_app import Application, Job, LocalServer


class WebAppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.db_patch = patch.object(memory, "DB_PATH", self.root / "memory.db")
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)
        self.model = Mock()
        self.model.bind_tools.return_value = self.model
        self.model.invoke.return_value = AIMessage(content="A local answer.")
        self.app = Application(lambda: self.model)
        self.project_id = memory.register_project("Fixture", "Test project", self.root)
        (self.root / "notes.txt").write_text("original\n", encoding="utf-8")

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
        self.assertFalse(job.authorise(Effect.NETWORK, url="https://example.com/"))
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
        registry.register(create_web_tools(job.urls)[0], Effect.NETWORK)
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
        job = Job(self.app.session_id, "Search the web for cats", {})
        job.bind(None)
        policy = Policy(workspace_read=False, permission_gate=job)
        registry = ToolRegistry()
        registry.register(create_web_tools(job.urls, job.search_queries)[1], Effect.WEB_SEARCH)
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
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        self.assertEqual(request("GET", "/api/state")[0], 403)
        self.assertEqual(request("GET", "/api/state", headers={"Cookie": cookie, "Host": "evil.example"})[0], 403)
        auth = {"Cookie": cookie, "Content-Type": "application/json", "Origin": origin}
        self.assertEqual(request("POST", "/api/new", {}, {**auth, "Origin": "https://evil.example"})[0], 403)
        self.assertEqual(request("POST", "/api/new", {}, {"Cookie": cookie, "Content-Type": "application/json"})[0], 403)
        self.assertEqual(request("POST", "/api/tasks", {"task": "2+2"}, auth)[0], 400)
        data = {"task": "2+2", "scope": {"id": self.app.session_id, "mode": "general", "project_id": None}}
        status, _, raw = request("POST", "/api/tasks", data, auth)
        self.assertEqual(status, 202)
        self.finish(self.app.jobs[json.loads(raw)["id"]])
        self.assertEqual(request("GET", "/../memory.py")[0], 403)


if __name__ == "__main__":
    unittest.main()
