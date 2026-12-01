"""Persistent conversational turns; grants live only in the current process/next task."""
import shlex
import argparse

from capabilities import Policy
from coordinator import run_task, CAPABILITIES
from memory import (create_session, get_session, get_project, list_projects, register_project,
                    select_session_project, save_session_turn, session_history)
from project_selection import resolve_project
from web_tools import normalise_url


class ChatSession:
    def __init__(self, model, session_id=None, *, mode="auto", project_id=None,
                 title="Chat session", workspace_read=True):
        self.model = model
        self.workspace_read = workspace_read
        self.session_id = session_id or create_session(title, mode, project_id)
        if get_session(self.session_id) is None:
            raise ValueError("Unknown session; use --list-sessions to find its full ID")
        self._clear_grants()

    def _clear_grants(self):
        self._read_roots = frozenset()
        self._web_urls = frozenset()

    def select(self, mode, project_name=None):
        project = None
        if mode == "project":
            project, error = resolve_project("", list_projects(), explicit=project_name)
            if error:
                raise ValueError(error)
        select_session_project(self.session_id, mode, project["id"] if project else None)
        self._clear_grants()

    def allow_read(self):
        session = get_session(self.session_id)
        if session["selection_mode"] != "project":
            raise ValueError("Select a project with /project NAME before granting a read")
        project = get_project(session["project_id"])
        if project is None:
            raise ValueError("Selected project no longer exists")
        self._read_roots = frozenset([project["root_path"]])
        return project

    def allow_web(self, urls):
        if not urls:
            raise ValueError("Supply the exact HTTPS URLs for the next task")
        self._web_urls = frozenset(normalise_url(url) for url in urls)

    def run_turn(self, task, **options):
        # Consume before routing/execution, even if a task fails or is ambiguous.
        policy = Policy(workspace_read=self.workspace_read, project_read_roots=self._read_roots,
                        web_read_urls=self._web_urls)
        self._clear_grants()
        session = get_session(self.session_id)
        explicit = get_project(session["project_id"]) if session["selection_mode"] == "project" else None
        if session["selection_mode"] == "project" and explicit is None:
            raise ValueError("Selected project no longer exists; choose /general or another project")
        if explicit:
            named, conflict = resolve_project(task, list_projects())
            if conflict or (named and named["id"] != explicit["id"]):
                raise ValueError(f"This chat is pinned to {explicit['name']}. Use /project NAME or /auto before requesting another project.")
        project, error = resolve_project(task, list_projects(), explicit=explicit["name"] if explicit else None,
                                         general=session["selection_mode"] == "general")
        if error:
            raise ValueError(error)
        project_id = project["id"] if project else None
        history = session_history(self.session_id, project_id)
        result = run_task(task, self.model, project=project, policy=policy, conversation=history, **options)
        save_session_turn(self.session_id, project_id, task, result)
        return result

    def status(self):
        session = get_session(self.session_id)
        project = get_project(session["project_id"]) if session["project_id"] else None
        return (f"Session: {self.session_id}\nMode: {session['selection_mode']}"
                + (f" | Project: {project['name']} | Root: {project['root_path']}" if project else "")
                + f"\nNext-task grants: project read={'yes' if self._read_roots else 'no'}, web URLs={len(self._web_urls)}")


HELP = """/project NAME           Select a project until you switch again
/general                General scope; project history is excluded
/auto                   Match project names independently for each task
/projects               List registered projects and roots
/register NAME PATH [DESCRIPTION]  Register an existing folder (quote spaces)
/allow-read             Allow selected-project reads for the next task only
/allow-web URL [URL...]  Allow exact URLs for the next task only
/revoke                 Clear pending grants
/task [OPTIONS] -- REQUEST  Run one turn with --workbook/--sheet/--range/--url/--capability
/status                 Show session, scope and pending grants
/help                   Show commands
/exit                   Save and leave; resume with --session ID
Use a normal message to run a task. Commands are never sent to the model."""


def command(session, text):
    """Return (continue_chat, output). Parsed only from direct terminal input."""
    # Windows-friendly tokenisation preserves backslashes and quoted spaces.
    tokens = shlex.split(text, posix=False)
    tokens = [token[1:-1] if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'" else token for token in tokens]
    if not tokens:
        return True, ""
    name, args = tokens[0].lower(), tokens[1:]
    if name == "/task":
        if "--" not in args:
            raise ValueError("Use /task [OPTIONS] -- REQUEST; /allow-read and /allow-web grant access separately.")
        boundary = args.index("--")
        class TurnParser(argparse.ArgumentParser):
            def error(self, message):
                raise ValueError(message)
        parser = TurnParser(add_help=False)
        parser.add_argument("--capability", default="auto", choices=["auto", *CAPABILITIES])
        parser.add_argument("--workbook")
        parser.add_argument("--sheet")
        parser.add_argument("--range", dest="cell_range")
        parser.add_argument("--url", action="append", default=[])
        options = vars(parser.parse_args(args[:boundary]))
        workbook = options["workbook"] or options["sheet"] or options["cell_range"]
        if workbook and (options["url"] or options["capability"] not in {"auto", "inspect_spreadsheet"}):
            raise ValueError("Workbook options require spreadsheet inspection and a separate task from URLs")
        if options["url"] and options["capability"] not in {"auto", "read_web", "general"}:
            raise ValueError("URL options require auto, read_web or general")
        request = " ".join(args[boundary + 1:])
        if not request.strip():
            raise ValueError("Supply a request after --")
        result = session.run_turn(request, **options)
        output = []
        print_result(result, output.append)
        return True, "\n".join(output)
    if name == "/exit" and not args:
        session._clear_grants()
        return False, f"Saved session {session.session_id}."
    if name == "/help" and not args:
        return True, HELP
    if name == "/status" and not args:
        return True, session.status()
    if name == "/projects" and not args:
        return True, "\n".join(f"{p['name']}: {p['root_path']}" for p in list_projects()) or "No projects registered."
    if name == "/register" and 2 <= len(args) <= 3:
        register_project(args[0], args[2] if len(args) == 3 else "", args[1])
        return True, f"Registered {args[0]}. No file permissions were granted."
    if name == "/project" and args:
        session.select("project", " ".join(args))
        return True, session.status()
    if name in {"/general", "/auto"} and not args:
        session.select(name[1:])
        return True, session.status()
    if name == "/allow-read" and not args:
        project = session.allow_read()
        return True, f"Read access to {project['root_path']} is authorised for the next task only."
    if name == "/allow-web" and args:
        session.allow_web(args)
        return True, "Exact URL grants set for the next task only; include the URLs in your request."
    if name == "/revoke" and not args:
        session._clear_grants()
        return True, "Pending grants cleared."
    raise ValueError("Unknown command or arguments. Use /help.")


def print_result(result, output=print):
    output("\n" + result.text)
    output(f"\nStatus: {result.status} | Verification: {result.verification}")
    output(f"Capability: {result.capability} | Model calls: {result.model_calls} | Tool calls: {result.tool_calls}")
    output(f"Run: {result.run_id}")


def chat_loop(session, initial_task=None, initial_options=None, read=input, output=print):
    output(session.status())
    output("Use /help for commands. Grants expire after one task and are never restored on resume.")
    pending = initial_task
    try:
        while True:
            try:
                text = pending if pending is not None else read("You> ")
                options = (initial_options or {}) if pending is not None else {}
                pending = None
                if not text.strip():
                    continue
                if text.startswith("/"):
                    keep_going, reply = command(session, text)
                    output(reply)
                    if not keep_going:
                        return
                else:
                    print_result(session.run_turn(text, **options), output)
            except ValueError as exc:
                output(str(exc))
    except (EOFError, KeyboardInterrupt):
        session._clear_grants()
        output(f"\nSaved session {session.session_id}.")
