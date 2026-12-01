"""Temporary single-user, loopback-only chat UI with task-bound host approvals."""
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
from coordinator import TaskResult, arithmetic_expression
from edit_actions import perform_edit_action
from editing import review_edit
import memory
from sessions import ChatSession
from tools import WORKSPACE
from web_tools import normalise_url, normalise_search_query, requested_search_queries, requested_urls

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
        self.root = None
        self.project_id = None
        self.bound = False
        self.urls = frozenset(normalise_url(url) for url in requested_urls(task))
        self.search_queries = frozenset(requested_search_queries(task))

    def bind(self, project):
        if self.bound:
            raise ValueError("A task's project scope cannot be rebound")
        self.bound = True
        self.project_id = project["id"] if project else None
        self.root = str(Path(project["root_path"]).resolve()) if project else None

    def can_request(self, effect, root=None, *, url=None, query=None):
        if self.cancelled or effect not in READ_EFFECTS or not self.bound:
            return False
        if effect in {Effect.PROJECT_READ, Effect.MCP_GIT_READ}:
            return bool(root and self.root and str(Path(root).resolve()).casefold() == self.root.casefold())
        if effect == Effect.WORKSPACE_READ:
            return self.root is None
        if effect == Effect.NETWORK:
            try:
                return bool(self.urls) if url is None else normalise_url(url) in self.urls
            except (TypeError, ValueError):
                return False
        if effect == Effect.WEB_SEARCH:
            try:
                return bool(self.search_queries) if query is None else normalise_search_query(query) in self.search_queries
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
        scope = (normalise_url(url) if effect == Effect.NETWORK and url is not None else
                 normalise_search_query(query) if effect == Effect.WEB_SEARCH and query is not None else
                 str(WORKSPACE.resolve()) if effect == Effect.WORKSPACE_READ else self.root)
        if scope is None:
            return False
        key = (effect, scope)
        if key not in self.decisions:
            titles = {Effect.PROJECT_READ: "Allow project file access?", Effect.MCP_GIT_READ: "Allow Git inspection?",
                      Effect.WORKSPACE_READ: "Allow workspace file access?", Effect.NETWORK: "Allow this web page to be read?",
                      Effect.WEB_SEARCH: "Allow public web search?"}
            descriptions = {
                Effect.PROJECT_READ: "Read supported files within this project for the current task. This does not authorise changes.",
                Effect.MCP_GIT_READ: "Start the reviewed local Git server to read status, diffs and recent commits. No Git writes or remote operations.",
                Effect.WORKSPACE_READ: "Read supported text files and spreadsheets in Jarvis's general workspace for the current task.",
                Effect.NETWORK: "Retrieve this exact public HTTPS URL for the current task. No authentication or form submission.",
                Effect.WEB_SEARCH: "Search the public web for this exact query for the current task. Result pages will not be opened automatically.",
            }
            self.decisions[key] = self.ask(effect, scope, titles[effect],
                descriptions[effect] + (f"\nRequested operation: {operation}" if operation else ""))
        return self.decisions[key] and not self.cancelled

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
            self.condition.notify_all()

    def snapshot(self):
        with self.condition:
            return dict(id=self.id, session_id=self.session_id, status=self.status,
                        cancelled=self.cancelled, pending={key: value for key, value in self.pending.items()
                            if key != "approved"} if self.pending and "approved" not in self.pending else None,
                        events=list(self.events), result=self.result)


class Application:
    def __init__(self, model_factory=None):
        memory.init_database()
        with memory.connect() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS ui_permissions (
                job_id TEXT, session_id TEXT, request_id TEXT, effect TEXT,
                scope TEXT, decision TEXT, created_at TEXT)""")
        self.model_factory = model_factory or self.local_model
        self.lock = threading.RLock()
        self.jobs = {}
        self.active = None
        self.session_id = memory.create_session("Web chat", mode="general")

    @staticmethod
    def local_model():
        from local_model import LocalAgentModel
        return LocalAgentModel()

    def idle(self):
        if self.active and self.active.status not in {"completed", "failed", "cancelled"}:
            raise ValueError("Finish or stop the current task before changing chats or projects")

    def state(self):
        with self.lock:
            session = memory.get_session(self.session_id)
            project_id = session["project_id"] if session["selection_mode"] == "project" else None
            with memory.connect() as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute("""SELECT r.task, r.result, r.status, r.verification, r.tool_calls, r.model_calls
                    FROM session_turns t JOIN task_runs r ON r.id=t.run_id
                    WHERE t.session_id=? AND (t.project_id IS ? OR ?='auto') ORDER BY t.sequence DESC LIMIT 100""",
                    (self.session_id, project_id, session["selection_mode"])).fetchall()
            return dict(session=session, sessions=memory.list_sessions(), projects=memory.list_projects(),
                        history=[{**dict(row), "result": display_text(row["result"])} for row in reversed(rows)],
                        active_job=self.active.id if self.active else None)

    def start(self, task, options, expected_scope=None):
        if not isinstance(task, str) or not task.strip() or len(task) > 6000:
            raise ValueError("Write a message of 1 to 6000 characters")
        if not isinstance(options, dict) or set(options) - {"workbook", "sheet", "cell_range", "git_view"}:
            raise ValueError("Unknown task options")
        if any(not isinstance(value, str) or len(value) > 512 for value in options.values()):
            raise ValueError("Invalid task option")
        if options.get("git_view") and options["git_view"] not in {"status", "diff", "staged", "log", "overview"}:
            raise ValueError("Unknown Git view")
        if options.get("git_view") and any(options.get(key) for key in ("workbook", "sheet", "cell_range")):
            raise ValueError("Choose Git inspection or workbook inspection for one task")
        with self.lock:
            self.idle()
            selected = memory.get_session(self.session_id)
            if expected_scope is not None and expected_scope != {
                    "id": self.session_id, "mode": selected["selection_mode"], "project_id": selected["project_id"]}:
                raise ValueError("The chat or project changed in another tab. Refresh before sending this message.")
            # Keep only the latest job; an expired ID never approves a future task.
            self.jobs = {}
            job = Job(self.session_id, task, options)
            with memory.connect() as conn:
                conn.execute("""UPDATE chat_sessions SET title=? WHERE id=? AND title='Web chat'
                    AND NOT EXISTS (SELECT 1 FROM session_turns WHERE session_id=?)""",
                    (task.strip()[:60], self.session_id, self.session_id))
            self.jobs[job.id] = self.active = job
            threading.Thread(target=self.work, args=(job,), daemon=True).start()
            return job.snapshot()

    def work(self, job):
        try:
            session = ChatSession(self.model_factory(), job.session_id, workspace_read=False)
            options = dict(job.options)
            options["capability"] = "inspect_git" if options.get("git_view") else "auto" if arithmetic_expression(job.task) else "general"
            result = session.run_turn(job.task, permission_gate=job, **options)
            # Writes are host actions: fresh review, exact diff, separate human decision.
            proposals = list(dict.fromkeys(r.artifact["proposal_id"] for r in result.receipts
                if r.status == "succeeded" and r.artifact.get("kind") == "edit_proposal"))
            texts = [display_text(result.text)]
            for proposal_id in proposals:
                project_id = job.project_id
                review = review_edit(proposal_id, project_id, job.session_id)
                token = re.search(r"(?m)^Approval token: ([0-9a-f]+)$", review)[1]
                approved = job.ask(Effect.FILE_WRITE, f"{job.root} | proposal {proposal_id}",
                                   "Apply this exact file change?", display_text(review))
                with job.condition:
                    if job.cancelled:
                        break
                    action = "approve" if approved else "reject"
                    written = perform_edit_action(action, proposal_id, project_id, job.session_id,
                                                  token if approved else None)
                    memory.save_session_turn(job.session_id, project_id, "File change decision", written)
                texts.append(written.text)
                result = written
            with job.condition:
                job.result = dict(text="\n\n".join(texts), status=result.status, verification=result.verification,
                                  tool_calls=result.tool_calls, model_calls=result.model_calls)
                job.status = "cancelled" if job.cancelled else "completed"
        except Exception as exc:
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
                self.session_id = memory.create_session("Web chat", mode="general")
            elif action == "resume":
                if memory.get_session(data.get("session_id")) is None:
                    raise ValueError("Unknown chat")
                self.session_id = data["session_id"]
            elif action == "scope":
                ChatSession(None, self.session_id).select(data.get("mode"), data.get("project"))
            elif action == "register":
                if not all(isinstance(data.get(key), str) for key in ("name", "path")):
                    raise ValueError("Supply a project name and existing folder")
                memory.register_project(data["name"], "Added through the local web app", data["path"])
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
            if path == "/api/tasks":
                if not isinstance(data.get("scope"), dict):
                    raise ValueError("Refresh the chat before sending a message")
                return self.send(202, self.server.app.start(data.get("task"), data.get("options", {}), data["scope"]))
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
        if app.active:
            app.active.cancel()
        server.server_close()


if __name__ == "__main__":
    main()
