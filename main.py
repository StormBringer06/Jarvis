"""CLI for the general coordinator. See docs/architecture.md for capability boundaries."""
import argparse

from local_model import LocalAgentModel

from capabilities import Budget, Policy, DEFAULT_COMPLEX_MODEL_CALLS
from records import TaskResult
from coordinator import CAPABILITIES, run_task
from memory import (init_database, list_projects, register_project, list_sessions, save_run,
                    list_project_resources, recent_project_id)
from web_tools import normalise_url, normalise_search_query, requested_urls
from project_selection import resolve_project, resolve_chat_project
from sessions import ChatSession, chat_loop, print_result


def cli():
    parser = argparse.ArgumentParser(description="Jarvis: local general-purpose assistant")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--project", help="Registered project name; does not grant filesystem permission")
    scope.add_argument("--general", action="store_true", help="Do not select a project")
    parser.add_argument("--allow-project-read", action="store_true", help="Authorise reads in the selected project's root for this task")
    parser.add_argument("--allow-mcp-git", action="store_true", help="Authorise read-only Git MCP; also requires a project read grant")
    parser.add_argument("--git-view", choices=["status", "diff", "staged", "log", "overview"])
    parser.add_argument("--no-workspace-read", action="store_true", help="Disable general workspace text and workbook readers")
    parser.add_argument("--workbook", help="Relative .xlsx path in the selected project or general workspace")
    parser.add_argument("--sheet", help="Exact worksheet name to preview")
    parser.add_argument("--range", dest="cell_range", help="Bounded worksheet range, e.g. A1:F10")
    parser.add_argument("--url", action="append", default=[], help="Public HTTPS URL to read; repeat for multiple pages")
    parser.add_argument("--allow-web", action="store_true", help="Authorise reads of the explicitly supplied task URLs")
    parser.add_argument("--edit-file", help="Existing relative text/source file for an exact replacement proposal")
    parser.add_argument("--find", dest="old_text", help="Exact old text, matching once")
    parser.add_argument("--replace", dest="new_text", help="Replacement text; empty string removes the match")
    edits = parser.add_mutually_exclusive_group()
    edits.add_argument("--review-edit", metavar="ID")
    edits.add_argument("--approve-edit", metavar="ID")
    edits.add_argument("--rollback-edit", metavar="ID")
    edits.add_argument("--reject-edit", metavar="ID")
    edits.add_argument("--edit-status", metavar="ID")
    parser.add_argument("--review-token", help="Token printed by the full proposal review")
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
    if args.git_view and (args.capability not in {"auto", "inspect_git"} or args.workbook or args.sheet or args.cell_range or args.url or args.edit_file):
        parser.error("Use --git-view in a separate Git inspection task")
    edit_action = next(((action, proposal) for action, proposal in [
        ("review", args.review_edit), ("approve", args.approve_edit), ("rollback", args.rollback_edit),
        ("reject", args.reject_edit), ("status", args.edit_status)] if proposal), None)
    edit_options = any(value is not None for value in (args.edit_file, args.old_text, args.new_text))
    if edit_options and (any(value is None for value in (args.edit_file, args.old_text, args.new_text))
                         or args.workbook or args.sheet or args.cell_range or args.url
                         or args.capability not in {"auto", "propose_edit"}):
        parser.error("Use --edit-file, --find and --replace together, in a separate edit task")
    if args.review_token and not args.approve_edit:
        parser.error("--review-token requires --approve-edit")
    if edit_action and (not args.project or args.chat or args.session or args.task is not None or edit_options
                        or args.list_projects or args.list_sessions or args.list_capabilities or args.register_project):
        parser.error("Edit review/approval actions require --project NAME in a separate command; chat proposals use chat commands")
    if (args.list_capabilities or args.list_projects or args.register_project or args.list_sessions) and (args.task is not None or args.chat or args.session):
        parser.error("Run project/session management separately from task or chat options")
    if args.register_project and not args.root:
        parser.error("--register-project requires --root PATH")
    if not args.register_project and (args.root or args.description):
        parser.error("--root and --description require --register-project NAME")
    chatting = args.chat or args.session is not None
    if not chatting and (args.allow_project_read or args.allow_mcp_git) and not args.project:
        parser.error("CLI project pre-grants require --project NAME; model-inferred context never grants access")
    if chatting and args.task is None and (args.git_view or args.workbook or args.sheet or args.cell_range or args.url or edit_options or args.capability != "auto"):
        parser.error("Use --task with one-turn workbook, URL or capability options when starting chat")
    if (args.workbook or args.sheet or args.cell_range) and args.capability not in {"auto", "inspect_spreadsheet", "propose_spreadsheet_table"}:
        parser.error("Workbook options require auto, inspect_spreadsheet or propose_spreadsheet_table")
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
    if edit_action:
        project, error = resolve_project("", list_projects(), explicit=args.project)
        if error:
            parser.error(error)
        from edit_actions import perform_edit_action
        action, proposal_id = edit_action
        result = perform_edit_action(action, proposal_id, project["id"], token=args.review_token)
        save_run(project["id"], f"{action} edit {proposal_id}", result)
        print_result(result)
        return
    task = args.task if args.task is not None else (None if chatting else "Propose an exact text replacement" if edit_options else input("What would you like Jarvis to do? "))
    # Resumed chat owns its saved mode; do not reroute it before loading the session.
    project, error = resolve_project("" if chatting else (task or ""), list_projects(), args.project, args.general)
    if error:
        parser.error(error)
    model = LocalAgentModel(model=args.model)
    budget = Budget(max_delegated_models=DEFAULT_COMPLEX_MODEL_CALLS)
    diagnostics = []
    if not chatting:
        projects = [{**p, "resources": list_project_resources(p["id"])} for p in list_projects()]
        project, error = resolve_chat_project(task, projects,
            "general" if args.general else "project" if args.project else "auto", project,
            recent_project_id(), model=model, budget=budget, diagnostics=diagnostics)
        if error:
            result = TaskResult("general", "needs_input", "unverified", error, model_calls=budget.models, diagnostics=diagnostics)
            save_run(None, task, result)
            print_result(result)
            return
    urls = args.url or requested_urls(task or "")
    try:
        search_queries = [normalise_search_query(task)] if args.allow_web and args.capability == "search_web" and task else []
        web_grants = frozenset(normalise_url(url) for url in urls) if args.allow_web else frozenset()
        search_grants = frozenset(search_queries)
    except ValueError as exc:
        parser.error(str(exc))
    if args.allow_web and not urls and not search_grants:
        parser.error("--allow-web requires explicit URLs, or --capability search_web with --task containing the exact query")
    options = dict(capability=args.capability, workbook=args.workbook, sheet=args.sheet,
                   cell_range=args.cell_range, urls=args.url, edit_file=args.edit_file,
                   old_text=args.old_text, new_text=args.new_text, git_view=args.git_view)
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
            if args.allow_mcp_git:
                session.allow_mcp_git()
            if args.allow_web:
                session.allow_web(urls, search_grants)
            if args.chat or task is None:
                chat_loop(session, task, options)
            else:
                print(f"Session: {session.session_id}")
                print_result(session.run_turn(task, **options))
        except ValueError as exc:
            parser.error(str(exc))
        return
    policy = Policy(workspace_read=not args.no_workspace_read,
                    project_read_roots=frozenset([project["root_path"]] +
                        [item["path"] for item in list_project_resources(project["id"])])
                        if args.allow_project_read else frozenset(),
                    web_read_urls=web_grants,
                    web_search_queries=search_grants,
                    mcp_git_roots=frozenset([project["root_path"]]) if args.allow_mcp_git else frozenset())
    result = run_task(task, model, project=project, policy=policy, capability=args.capability, budget=budget, diagnostics=diagnostics,
                      workbook=args.workbook, sheet=args.sheet, cell_range=args.cell_range, urls=args.url,
                      edit_file=args.edit_file, old_text=args.old_text, new_text=args.new_text, git_view=args.git_view)
    save_run(project["id"] if project else None, task, result)
    print_result(result)


if __name__ == "__main__":
    cli()
