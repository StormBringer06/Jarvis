"""CLI for the general coordinator. See docs/architecture.md for capability boundaries."""
import argparse
import re

from langchain_ollama import ChatOllama

from capabilities import Policy
from coordinator import CAPABILITIES, run_task
from memory import init_database, list_projects, save_run


def resolve_project(task, projects, explicit=None, general=False):
    """Recognise unambiguous project names; an active-project hint grants nothing."""
    if general:
        return None, None
    if explicit:
        matches = [project for project in projects if project["name"].casefold() == explicit.casefold()]
        return (matches[0], None) if matches else (None, f"Unknown project: {explicit}")
    matches = [project for project in projects
               if re.search(r"(?<!\w)" + re.escape(project["name"]) + r"(?!\w)", task, re.I)]
    if len(matches) > 1:
        return None, "Multiple projects match. Select one with --project NAME."
    return (matches[0] if matches else None), None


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
    parser.add_argument("--capability", default="auto", choices=["auto", *CAPABILITIES])
    parser.add_argument("--list-capabilities", action="store_true")
    parser.add_argument("--task", help="Task text; otherwise prompt interactively")
    parser.add_argument("--model", default="qwen3:4b", help="Installed local Ollama model")
    args = parser.parse_args()
    if (args.workbook or args.sheet or args.cell_range) and args.capability not in {"auto", "inspect_spreadsheet"}:
        parser.error("Workbook options require --capability auto or inspect_spreadsheet")
    if args.list_capabilities:
        for capability in CAPABILITIES.values():
            print(f"{capability.name}: {capability.description}")
        return
    init_database()
    task = args.task or input("What would you like Jarvis to do? ")
    project, error = resolve_project(task, list_projects(), args.project, args.general)
    if error:
        parser.error(error)
    if args.allow_project_read and project is None:
        parser.error("--allow-project-read requires a selected project")
    policy = Policy(workspace_read=not args.no_workspace_read,
                    project_read_roots=frozenset([project["root_path"]]) if args.allow_project_read else frozenset())
    model = ChatOllama(model=args.model, temperature=0, num_ctx=4096, reasoning=False,
                       num_predict=700, client_kwargs={"timeout": 120})
    result = run_task(task, model, project=project, policy=policy, capability=args.capability,
                      workbook=args.workbook, sheet=args.sheet, cell_range=args.cell_range)
    save_run(project["id"] if project else None, task, result)
    print("\n" + result.text)
    print(f"\nStatus: {result.status} | Verification: {result.verification}")
    print(f"Capability: {result.capability} | Model calls: {result.model_calls} | Tool calls: {result.tool_calls}")
    print(f"Run: {result.run_id}")


if __name__ == "__main__":
    cli()
