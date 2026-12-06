"""Temporary single-user, loopback-only chat UI with task-bound host approvals."""
from dataclasses import asdict
from copy import deepcopy
import argparse
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

from capabilities import Effect
from edit_actions import perform_edit_action
from file_results import files_for_runs, open_result
import memory
from sessions import ChatSession
from tools import WORKSPACE
from web_tools import normalise_url, normalise_search_query

STATIC = Path(__file__).with_name("ui")
READ_EFFECTS = {Effect.PROJECT_READ, Effect.MCP_GIT_READ, Effect.WORKSPACE_READ,
                Effect.NETWORK, Effect.WEB_SEARCH}


def display_text(text):
    return re.sub(r"(?m)^Approval token: [0-9a-f]+\n?", "", text)


class Job:
    def __init__(self, session_id, task, options, *, approval_seconds=300):
        self.id = str(uuid4())
        self.session_id, self.task, self.options = session_id, task, options
        self.approval_seconds = approval_seconds
        self.condition = threading.Condition(threading.RLock())
        self.status = "working"
        self.pending = None
        self.cancelled = False
        self.result = None
        self.decisions = {}
        self.events = []
        self.activity = []
        self.plan = None
        self.root = None
        self.project_id = None
        self.project = None
        self.roots = frozenset()
        self.bound = False
        self.project_created = False

    def progress(self, stage, message):
        with self.condition:
            if self.cancelled and stage != "cancelled":
                return
            self.activity.append(dict(stage=stage, message=str(message)[:240]))
            self.activity = self.activity[-80:]

    def set_plan(self, plan):
        with self.condition:
            self.plan = deepcopy(plan)

    def bind(self, project):
        if self.bound:
            raise ValueError("A task's project scope cannot be rebound")
        self.bound = True
        self.project = project
        self.project_id = project["id"] if project else None
        self.root = str(Path(project["root_path"]).resolve()) if project else None
        self.roots = frozenset(
            [self.root] + [str(Path(item["path"]).resolve()) for item in project.get("resources", [])]
        ) if project else frozenset()

    def can_request(self, effect, root=None, *, url=None, query=None):
        if self.cancelled or not self.bound:
            return False
        if effect == Effect.PROJECT_CREATE:
            return not self.project_created
        if effect not in READ_EFFECTS:
            return False
        if effect in {Effect.PROJECT_READ, Effect.MCP_GIT_READ}:
            return bool(root and any(str(Path(root).resolve()).casefold() == item.casefold()
                                      for item in self.roots))
        if effect == Effect.WORKSPACE_READ:
            return self.root is None
        if effect == Effect.NETWORK:
            try:
                return True if url is None else bool(normalise_url(url))
            except (TypeError, ValueError):
                return False
        if effect == Effect.WEB_SEARCH:
            try:
                return True if query is None else bool(normalise_search_query(query))
            except (TypeError, ValueError):
                return False
        return False

    def audit(self, request, decision):
        with memory.connect() as conn:
            conn.execute("INSERT INTO ui_permissions VALUES (?, ?, ?, ?, ?, ?, ?)",
                (self.id, self.session_id, request["id"], request["effect"], request["scope"],
                 decision, datetime.now(timezone.utc).isoformat()))

    def ask(self, effect, scope, title, detail):
        with self.condition:
            if self.cancelled:
                return False
            request = dict(id=str(uuid4()), effect=str(effect), scope=scope, title=title,
                           detail=detail, task=self.task, expires_at=time.time() + self.approval_seconds)
            self.audit(request, "requested")
            self.pending, self.status = request, "awaiting_permission"
            self.progress("waiting", title)
            deadline = time.monotonic() + self.approval_seconds
            while "approved" not in request and not self.cancelled:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.condition.wait(min(remaining, 30))
            approved = request.get("approved", False) and not self.cancelled
            outcome = "cancelled" if self.cancelled else "approved" if approved else "denied" if "approved" in request else "expired"
            # Persist the decision before allowing any operation to proceed.
            self.audit(request, outcome)
            self.events.append(dict(effect=str(effect), scope=scope, decision=outcome))
            self.pending = None
            self.status = "working"
            return approved

    def authorise(self, effect, root=None, *, url=None, query=None, operation=None):
        if effect == Effect.NETWORK and url is None:
            return False
        if effect == Effect.WEB_SEARCH and query is None:
            return False
        if not self.can_request(effect, root, url=url, query=query):
            return False
        project_name = (operation.removeprefix("request_new_project: ")
                        if effect == Effect.PROJECT_CREATE and isinstance(operation, str) else None)
        if effect == Effect.PROJECT_CREATE:
            if not isinstance(project_name, str):
                return False
            try:
                project_name = memory.validate_project_name(project_name)
                project_parent = memory.project_parent_path(root)
            except (ValueError, OSError):
                return False
        scope = (normalise_url(url) if effect == Effect.NETWORK and url is not None else
                 normalise_search_query(query) if effect == Effect.WEB_SEARCH and query is not None else
                 f"New project: {project_name.strip()}\nFolder: {project_parent / project_name}" if effect == Effect.PROJECT_CREATE else
                 str(WORKSPACE.resolve()) if effect == Effect.WORKSPACE_READ else
                 str(Path(root).resolve()) if effect in {Effect.PROJECT_READ, Effect.MCP_GIT_READ} and root
                 else self.root)
        if scope is None:
            return False
        key = (effect, scope)
        if key not in self.decisions:
            titles = {Effect.PROJECT_READ: "Allow project file access?", Effect.MCP_GIT_READ: "Allow Git inspection?",
                      Effect.WORKSPACE_READ: "Allow workspace file access?", Effect.NETWORK: "Allow this web page to be read?",
                      Effect.WEB_SEARCH: "Allow public web search?",
                      Effect.PROJECT_CREATE: "Create a new project?"}
            descriptions = {
                Effect.PROJECT_READ: "Read supported files within this project for the current task. This does not authorise changes.",
                Effect.MCP_GIT_READ: "Start the reviewed local Git server to read status, diffs and recent commits. No Git writes or remote operations.",
                Effect.WORKSPACE_READ: "Read supported text files and spreadsheets in Jarvis's general workspace for the current task.",
                Effect.NETWORK: "Retrieve this exact public HTTPS URL for the current task. No authentication or form submission.",
                Effect.WEB_SEARCH: "Search the public web for this exact query for the current task. Result pages will not be opened automatically.",
                Effect.PROJECT_CREATE: "Create and register the named project at the displayed folder. File changes require their own approval.",
            }
            self.decisions[key] = self.ask(effect, scope, titles[effect],
                descriptions[effect] + (f"\nRequested operation: {operation}" if operation else ""))
        return self.decisions[key] and not self.cancelled

    def create_project(self, name, description, parent_path=""):
        if self.cancelled or self.project_created:
            raise ValueError("This task cannot create another project")
        parent = memory.project_parent_path(parent_path)
        scope = f"New project: {memory.validate_project_name(name)}\nFolder: {parent / name.strip()}"
        if not self.decisions.get((Effect.PROJECT_CREATE, scope)):
            raise ValueError("This project folder has not been approved")
        with self.condition:
            if self.cancelled:
                raise ValueError("Task was cancelled before project creation")
            project = memory.create_project_folder(name, description, parent_path)
            project["resources"] = memory.list_project_resources(project["id"])
            self.project_created = True
            self.project = project
            self.project_id = project["id"]
            self.root = str(Path(project["root_path"]).resolve())
            self.roots = frozenset([self.root])
        return project

    def decide(self, request_id, approved):
        with self.condition:
            if (self.cancelled or self.pending is None or self.pending["id"] != request_id
                    or "approved" in self.pending or time.time() >= self.pending["expires_at"]):
                raise ValueError("This permission request has expired or was already answered")
            if type(approved) is not bool:
                raise ValueError("Choose Approve or Deny")
            self.pending["approved"] = approved
            self.condition.notify_all()

    def cancel(self):
        with self.condition:
            self.cancelled = True
            self.progress("cancelled", "Stopping after any operation already running")
            self.condition.notify_all()

    def snapshot(self):
        with self.condition:
            return dict(id=self.id, session_id=self.session_id, status=self.status,
                        cancelled=self.cancelled, pending={key: value for key, value in self.pending.items()
                            if key != "approved"} if self.pending and "approved" not in self.pending else None,
                        events=list(self.events), activity=list(self.activity), plan=deepcopy(self.plan), result=self.result)


class Application:
    def __init__(self, model_factory=None):
        memory.init_database()
        self.model_factory = model_factory or self.local_model
        self.lock = threading.RLock()
        self.jobs = {}
        self.active = None
        self.closing = False
        self.session_id = memory.create_session("Web chat", mode="auto")

    @staticmethod
    def local_model():
        from local_model import LocalAgentModel
        return LocalAgentModel()

    def idle(self):
        if self.closing:
            raise ValueError("Jarvis is shutting down; wait before reopening it")
        if self.active and self.active.status not in {"completed", "failed", "cancelled"}:
            raise ValueError("Finish or stop the current task before changing chats or projects")

    def active_project(self, session):
        if session["selection_mode"] == "project":
            project_id = session["project_id"]
        elif session["selection_mode"] == "auto":
            project_id = memory.last_session_project_id(self.session_id) or memory.recent_project_id()
        else:
            project_id = None
        project = memory.get_project(project_id) if project_id else None
        if project is not None:
            project["resources"] = memory.list_project_resources(project["id"])
        return project

    def _check_scope(self, expected_scope):
        session = memory.get_session(self.session_id)
        expected = {"id": self.session_id, "mode": session["selection_mode"],
                    "project_id": session["project_id"]}
        if expected_scope is not None and "displayed_project_id" in expected_scope:
            displayed = self.active_project(session)
            expected["displayed_project_id"] = displayed["id"] if displayed else None
        if expected_scope is not None and expected_scope != expected:
            raise ValueError("The chat or project changed in another tab. Refresh before continuing.")
        return session

    def state(self):
        with self.lock:
            session = memory.get_session(self.session_id)
            project = self.active_project(session)
            project_id = project["id"] if project else None
            with memory.connect() as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute("""SELECT r.id, r.task, r.result, r.status, r.verification, r.tool_calls, r.model_calls
                    FROM session_turns t JOIN task_runs r ON r.id=t.run_id
                    WHERE t.session_id=? AND (t.project_id IS ? OR ?='auto') ORDER BY t.sequence DESC LIMIT 100""",
                    (self.session_id, project_id, session["selection_mode"])).fetchall()
            files = files_for_runs(self.session_id, [row["id"] for row in rows])
            diagnostics = {}
            for event in memory.session_model_events(self.session_id):
                diagnostics.setdefault(event["run_id"], []).append(event)
            plans = memory.session_task_plans(self.session_id)
            return dict(closing=self.closing, session=session, sessions=memory.list_sessions(), projects=memory.list_projects(),
                        active_project=project,
                        history=[{**dict(row), "result": display_text(row["result"]), "files": files.get(row["id"], []), "diagnostics": diagnostics.get(row["id"], []), "plan": plans.get(row["id"])} for row in reversed(rows)],
                        active_job=self.active.id if self.active else None)

    def start(self, task, options, expected_scope=None):
        if not isinstance(task, str) or not task.strip() or len(task) > 6000:
            raise ValueError("Write a message of 1 to 6000 characters")
        if (not isinstance(options, dict) or set(options) - {"effort"}
                or options.get("effort", "auto") not in ("auto", "instant", "delegate")):
            raise ValueError("Choose Auto, Instant or Delegate; task details are inferred from the message")
        options = {"effort": options.get("effort", "auto")}
        with self.lock:
            self.idle()
            self._check_scope(expected_scope)
            # Keep only the latest job; an expired ID never approves a future task.
            self.jobs = {}
            job = Job(self.session_id, task, options)
            with memory.connect() as conn:
                conn.execute("""UPDATE chat_sessions SET title=? WHERE id=? AND title='Web chat'
                    AND NOT EXISTS (SELECT 1 FROM session_turns WHERE session_id=?)""",
                    (task.strip()[:60], self.session_id, self.session_id))
            self.jobs[job.id] = self.active = job
            job.worker = threading.Thread(target=self.work, args=(job,), daemon=True)
            job.worker.start()
            return job.snapshot()

    def pick_project_folder(self, expected_scope=None):
        from windows_dialogs import choose_directory
        with self.lock:
            self.idle()
            self._check_scope(expected_scope)
            return {"path": choose_directory("Choose an existing project folder")}

    def open_file_result(self, proposal_id, action, expected_scope):
        with self.lock:
            self.idle()
            session = self._check_scope(expected_scope)
            return open_result(proposal_id, action, session)

    def add_resources(self, kind, expected_scope=None):
        from windows_dialogs import choose_directory, choose_files
        with self.lock:
            self.idle()
            session = self._check_scope(expected_scope)
            project = self.active_project(session)
            if project is None:
                raise ValueError("Choose a project or add a project before attaching resources")
            if kind == "files":
                paths = choose_files("Choose files to attach to this project")
            elif kind == "folder":
                folder = choose_directory("Choose a folder to attach to this project")
                paths = [folder] if folder else []
            else:
                raise ValueError("Choose files or one folder")
            if paths:
                self._check_scope(expected_scope)
                current = self.active_project(memory.get_session(self.session_id))
                if current is None or current["id"] != project["id"]:
                    raise ValueError("The displayed project changed. Refresh before attaching resources.")
                memory.add_project_resources(project["id"], paths)
            return self.state()

    def remove_resource(self, resource_id, expected_scope=None):
        with self.lock:
            self.idle()
            session = self._check_scope(expected_scope)
            project = self.active_project(session)
            if project is None:
                raise ValueError("No project is active in this chat")
            memory.remove_project_resource(project["id"], resource_id)
            return self.state()

    def delete_chat(self, expected_scope=None):
        with self.lock:
            self.idle()
            self._check_scope(expected_scope)
            memory.delete_session(self.session_id)
            self.session_id = memory.create_session("Web chat", mode="auto")
            self.active = None
            self.jobs = {}
            return self.state()

    def delete_project(self, project_id, expected_scope=None):
        with self.lock:
            self.idle()
            session = self._check_scope(expected_scope)
            project = self.active_project(session)
            if project is None or project["id"] != project_id:
                raise ValueError("Choose the active project before deleting it")
            memory.delete_project(project_id)
            self.active = None
            self.jobs = {}
            return self.state()

    def stop_work(self):
        """Reject new work, deny pending approvals and settle dispatched operations."""
        with self.lock:
            self.closing = True
            jobs = list(self.jobs.values())
        for job in jobs:
            if job.status not in {"completed", "failed", "cancelled"}:
                job.cancel()
        for job in jobs:
            worker = getattr(job, "worker", None)
            if worker is not None and worker is not threading.current_thread():
                worker.join()

    def work(self, job):
        try:
            session = ChatSession(self.model_factory(), job.session_id, workspace_read=False)
            options = {"capability": "auto", "effort": job.options["effort"]}
            result = session.run_turn(job.task, permission_gate=job, **options)
            # The coordinator prepared one immutable review; tokens stay host-side.
            inference_result = result
            texts = [display_text(result.text)]
            for review in result.reviews:
                proposal_id, project_id = review.proposal_id, review.project_id
                job.progress("review", "Preparing the complete file review")
                approved = job.ask(Effect.FILE_WRITE, f"{review.root} | proposal {proposal_id}",
                                   "Apply this exact file change?", review.text)
                with job.condition:
                    if job.cancelled:
                        break
                    action = "approve" if approved else "reject"
                    job.progress("saving" if approved else "declined", "Saving the approved file" if approved else "File change declined")
                    written = perform_edit_action(action, proposal_id, project_id, job.session_id,
                                                  review.token if approved else None)
                    memory.save_session_turn(job.session_id, project_id, "File change decision", written)
                texts.append(written.text)
                result = written
            job.progress("completed", "Task finished")
            with job.condition:
                job.result = dict(text="\n\n".join(texts), status=result.status, verification=result.verification,
                                  tool_calls=inference_result.tool_calls, model_calls=inference_result.model_calls,
                                  diagnostics=[asdict(event) for event in inference_result.diagnostics],
                                  plan=memory.session_task_plans(job.session_id).get(inference_result.run_id))
                job.plan = job.result["plan"]
                job.status = "cancelled" if job.cancelled else "completed"
        except Exception as exc:
            job.progress("failed", "The task could not finish")
            with job.condition:
                job.result = dict(text=f"Task could not finish: {type(exc).__name__}: {exc}", status="failed",
                                  verification="unverified", tool_calls=0, model_calls=0)
                job.status = "cancelled" if job.cancelled else "failed"
        finally:
            # No decision cache survives a turn, including failures and cancellation.
            job.decisions.clear()

    def change(self, action, data):
        with self.lock:
            self.idle()
            if action == "new":
                self.session_id = memory.create_session("Web chat", mode="auto")
            elif action == "resume":
                if memory.get_session(data.get("session_id")) is None:
                    raise ValueError("Unknown chat")
                self.session_id = data["session_id"]
            elif action == "scope":
                ChatSession(None, self.session_id).select(data.get("mode"), data.get("project"))
            elif action == "register":
                if not isinstance(data.get("name"), str) or not isinstance(data.get("path", ""), (str, type(None))):
                    raise ValueError("Supply a project name and an optional existing folder")
                self._check_scope(data.get("scope"))
                if data.get("path"):
                    project_id = memory.register_project(data["name"], "Added through the local web app", data["path"])
                else:
                    project_id = memory.create_project_folder(data["name"], "Created through the local web app")["id"]
                from memory import select_session_project
                select_session_project(self.session_id, "project", project_id)
            else:
                raise ValueError("Unknown action")
            self.active = None
            self.jobs = {}
            return self.state()


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port, app):
        super().__init__(("127.0.0.1", port), Handler)
        self.app = app
        self.token = secrets.token_urlsafe(32)
        self.authorities = {f"127.0.0.1:{self.server_port}", f"localhost:{self.server_port}"}
        self.origins = {f"http://{authority}" for authority in self.authorities}

    def begin_shutdown(self):
        with self.app.lock:
            if self.app.closing:
                return
            self.app.closing = True
        def finish():
            self.app.stop_work()
            self.shutdown()
        threading.Thread(target=finish, name="Jarvis shutdown", daemon=False).start()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def valid_origin(self, mutation=False):
        origin = self.headers.get("Origin")
        if self.headers.get("Host") not in self.server.authorities:
            return False
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            return False
        return origin in self.server.origins if mutation or origin else True

    def authenticated(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            supplied = cookie.get("jarvis_ui")
            return supplied is not None and secrets.compare_digest(supplied.value, self.server.token)
        except Exception:
            return False

    def send(self, status, data, content_type="application/json; charset=utf-8", *, cookie=False):
        raw = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Jarvis-UI", "local")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if cookie:
            self.send_header("Set-Cookie", f"jarvis_ui={self.server.token}; HttpOnly; SameSite=Strict; Path=/")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if not self.valid_origin():
            return self.send(403, {"error": "This app accepts local, same-origin requests only"})
        path = urlsplit(self.path).path
        assets = {"/": ("index.html", "text/html; charset=utf-8"),
                  "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                  "/style.css": ("style.css", "text/css; charset=utf-8")}
        if path in assets:
            name, content_type = assets[path]
            return self.send(200, (STATIC / name).read_bytes(), content_type, cookie=path == "/")
        if not self.authenticated():
            return self.send(403, {"error": "Open the local Jarvis page first"})
        try:
            if path == "/api/instance":
                return self.send(200, {"root": str(Path(__file__).resolve().parent)})
            if path == "/api/state":
                return self.send(200, self.server.app.state())
            if path.startswith("/api/tasks/"):
                job = self.server.app.jobs.get(path.removeprefix("/api/tasks/"))
                if job:
                    return self.send(200, job.snapshot())
            self.send(404, {"error": "Not found"})
        except Exception:
            self.send(500, {"error": "The local app could not load this view"})

    def do_POST(self):
        if not self.valid_origin(mutation=True) or not self.authenticated():
            # Drain small rejected bodies so closing the socket does not reset
            # the connection before Windows delivers the 403 response.
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if 0 < length <= 32768:
                    self.connection.settimeout(1)
                    self.rfile.read(length)
            except (ValueError, OSError):
                pass
            return self.send(403, {"error": "A same-origin local browser session is required"})
        try:
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                raise ValueError("JSON is required")
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 32768:
                raise ValueError("Request exceeds the local app limit")
            self.connection.settimeout(5)
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object")
            path = urlsplit(self.path).path
            if path == "/api/shutdown":
                self.server.begin_shutdown()
                return self.send(202, {"status": "shutting_down"})
            if path == "/api/tasks":
                if not isinstance(data.get("scope"), dict):
                    raise ValueError("Refresh the chat before sending a message")
                return self.send(202, self.server.app.start(data.get("task"), data.get("options", {}), data["scope"]))
            if path == "/api/pick-project-folder":
                return self.send(200, self.server.app.pick_project_folder(data.get("scope")))
            if path == "/api/add-resources":
                if not isinstance(data.get("scope"), dict) or "displayed_project_id" not in data["scope"]:
                    raise ValueError("Refresh the page before attaching resources")
                return self.send(200, self.server.app.add_resources(data.get("kind"), data.get("scope")))
            if path == "/api/remove-resource":
                resource_id = data.get("resource_id")
                if type(resource_id) is not int or resource_id < 1:
                    raise ValueError("Choose a valid project resource")
                return self.send(200, self.server.app.remove_resource(resource_id, data.get("scope")))
            if path == "/api/open-result":
                if not isinstance(data.get("scope"), dict):
                    raise ValueError("Refresh the chat before opening a result")
                return self.send(200, self.server.app.open_file_result(
                    data.get("proposal_id"), data.get("action"), data["scope"]))
            if path == "/api/delete-chat":
                if not isinstance(data.get("scope"), dict):
                    raise ValueError("Refresh the chat before deleting it")
                return self.send(200, self.server.app.delete_chat(data["scope"]))
            if path == "/api/delete-project":
                project_id = data.get("project_id")
                if type(project_id) is not int or project_id < 1:
                    raise ValueError("Choose a valid project")
                if not isinstance(data.get("scope"), dict):
                    raise ValueError("Refresh the chat before deleting a project")
                return self.send(200, self.server.app.delete_project(project_id, data["scope"]))
            if path in {"/api/new", "/api/resume", "/api/scope", "/api/register"}:
                return self.send(200, self.server.app.change(path.removeprefix("/api/"), data))
            match = re.fullmatch(r"/api/tasks/([^/]+)/(decision|cancel)", path)
            if match and (job := self.server.app.jobs.get(match[1])):
                if match[2] == "decision":
                    job.decide(data.get("request_id"), data.get("approved"))
                else:
                    job.cancel()
                return self.send(200, job.snapshot())
            self.send(404, {"error": "Not found"})
        except (ValueError, TypeError, KeyError) as exc:
            self.send(400, {"error": str(exc)})
        except Exception:
            self.send(500, {"error": "The local app could not complete this request"})


def main():
    parser = argparse.ArgumentParser(description="Jarvis local chat web app")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    app = Application()
    server = LocalServer(args.port, app)
    url = f"http://127.0.0.1:{server.server_port}"
    print(f"Jarvis is ready at {url}", flush=True)
    if not args.no_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.stop_work()
        server.server_close()


if __name__ == "__main__":
    main()
