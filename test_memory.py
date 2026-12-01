
from memory import (
    list_projects,
    save_task,
    get_recent_tasks
)

projects = {
    p["name"]: p
    for p in list_projects()
}

test_project = projects["TestProject"]

save_task(
    test_project["id"],
    "Design an expense tracker",
    "Use Python and SQLite",
    True
)

for name in ("Jarvis", "TestProject"):
    project = projects[name]

    history = get_recent_tasks(
        project["id"],
        limit=10
    )

    print(f"\n{name} history:")

    for item in history:
        print("-", item["task"])
