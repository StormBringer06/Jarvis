"""CLI for the general coordinator. See docs/architecture.md for capability boundaries."""
import argparse

from langchain_ollama import ChatOllama

from capabilities import Policy
from coordinator import CAPABILITIES, run_task
from memory import init_database, list_projects, register_project, list_sessions, save_run
from web_tools import normalise_url, requested_urls
from project_selection import resolve_project
from sessions import ChatSession, chat_loop, print_result


def cli():
    parser = argparse.ArgumentParser(description="Jarvis: local general-purpose assistant")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--project", help="Registered project name; does not grant filesystem permission")
    scope.add_argument("--general", action="store_true", help="Do not select a project")
    parser.add_argument("--allow-project-read", action="store_true", help="Authorise reads in the selected project's root for this task")
    parser.add_argument("--no-workspace-read", action="store_true", help="Disable general workspace text and workbook readers")
    parser.add_argument("--workbook", help="Relative .xlsx path in the selected project or general workspace")
    parser.add_argument("--sheet", help="Exact worksheet name to preview")
    parser.add_argument("--range", dest="cell_range", help="Bounded worksheet range, e.g. A1:F10")
    parser.add_argument("--url", action="append", default=[], help="Public HTTPS URL to read; repeat for multiple pages")
    parser.add_argument("--allow-web", action="store_true", help="Authorise reads of the explicitly supplied task URLs")
    parser.add_argument("--capability", default="auto", choices=["auto", *CAPABILITIES])
    management = parser.add_mutually_exclusive_group()
    management.add_argument("--list-capabilities", action="store_true")
    management.add_argument("--list-projects", action="store_true")
    management.add_argument("--register-project", metavar="NAME", help="Register an existing folder; grants no file access")
    management.add_argument("--list-sessions", action="store_true")
    parser.add_argument("--root", help="Existing folder for --register-project")
    parser.add_argument("--description", default="", help="Description for --register-project")
    parser.add_argument("--chat", action="store_true", help="Start or resume an interactive persistent chat")
    parser.add_argument("--session", help="Resume a session ID; with --task, run one turn and exit")
    parser.add_argument("--session-title", default="Chat session", help="Title for a new chat session")
    parser.add_argument("--task", help="Task text; otherwise prompt interactively")
    parser.add_argument("--model", default="qwen3:4b", help="Installed local Ollama model")
    args = parser.parse_args()
    if (args.list_capabilities or args.list_projects or args.register_project or args.list_sessions) and (args.task is not None or args.chat or args.session):
        parser.error("Run project/session management separately from task or chat options")
    if args.register_project and not args.root:
        parser.error("--register-project requires --root PATH")
    if not args.register_project and (args.root or args.description):
        parser.error("--root and --description require --register-project NAME")
    chatting = args.chat or args.session is not None
    if chatting and args.task is None and (args.workbook or args.sheet or args.cell_range or args.url or args.capability != "auto"):
        parser.error("Use --task with one-turn workbook, URL or capability options when starting chat")
    if (args.workbook or args.sheet or args.cell_range) and args.capability not in {"auto", "inspect_spreadsheet"}:
        parser.error("Workbook options require --capability auto or inspect_spreadsheet")
    if args.url and (args.workbook or args.sheet or args.cell_range):
        parser.error("Use workbook options and URL options in separate tasks")
    if args.url and args.capability not in {"auto", "read_web", "general"}:
        parser.error("URL options require --capability auto, read_web or general")
    if args.list_capabilities:
        for capability in CAPABILITIES.values():
            print(f"{capability.name}: {capability.description}")
        return
    init_database()
    if args.list_projects:
        for project in list_projects():
            print(f"{project['name']}: {project['root_path']}\n  {project['description']}")
        return
    if args.register_project:
        try:
            register_project(args.register_project, args.description, args.root)
        except ValueError as exc:
            parser.error(str(exc))
        print(f"Registered {args.register_project}. No file permissions were granted.")
        return
    if args.list_sessions:
        for session in list_sessions():
            print(f"{session['id']} | {session['title']} | {session['selection_mode']}"
                  + (f" | {session['project_name']}" if session["project_name"] else ""))
        return
    task = args.task if args.task is not None else (None if chatting else input("What would you like Jarvis to do? "))
    # Resumed chat owns its saved mode; do not reroute it before loading the session.
    project, error = resolve_project("" if chatting else (task or ""), list_projects(), args.project, args.general)
    if error:
        parser.error(error)
    if not chatting and args.allow_project_read and project is None:
        parser.error("--allow-project-read requires a selected project")
    urls = args.url or requested_urls(task or "")
    try:
        web_grants = frozenset(normalise_url(url) for url in urls) if args.allow_web else frozenset()
    except ValueError as exc:
        parser.error(str(exc))
    if args.allow_web and not urls:
        parser.error("--allow-web requires explicit URLs; it does not enable unrestricted browsing")
    model = ChatOllama(model=args.model, temperature=0, num_ctx=4096, reasoning=False,
                       num_predict=700, client_kwargs={"timeout": 120})
    options = dict(capability=args.capability, workbook=args.workbook, sheet=args.sheet,
                   cell_range=args.cell_range, urls=args.url)
    if chatting:
        mode = "project" if args.project else "general" if args.general else "auto"
        try:
            session = ChatSession(model, args.session, mode=mode,
                                  project_id=project["id"] if mode == "project" else None,
                                  title=args.session_title, workspace_read=not args.no_workspace_read)
            if args.session and args.project:
                session.select("project", args.project)
            elif args.session and args.general:
                session.select("general")
            if args.allow_project_read:
                session.allow_read()
            if args.allow_web:
                session.allow_web(urls)
            if args.chat or task is None:
                chat_loop(session, task, options)
            else:
                print(f"Session: {session.session_id}")
                print_result(session.run_turn(task, **options))
        except ValueError as exc:
            parser.error(str(exc))
        return
    policy = Policy(workspace_read=not args.no_workspace_read,
                    project_read_roots=frozenset([project["root_path"]]) if args.allow_project_read else frozenset(),
                    web_read_urls=web_grants)
    result = run_task(task, model, project=project, policy=policy, capability=args.capability,
                      workbook=args.workbook, sheet=args.sheet, cell_range=args.cell_range, urls=args.url)
    save_run(project["id"] if project else None, task, result)
    print_result(result)


if __name__ == "__main__":
    cli()
