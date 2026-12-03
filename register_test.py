"""Manual fixture registration; importing this module creates no project or folder."""

from pathlib import Path
from memory import (
    init_database,
    register_project,
    list_projects,
)


def main():
    init_database()

    test_path = (
        Path(__file__).resolve().parent
        / "workspace"
        / "TestProject"
    )

    test_path.mkdir(parents=True, exist_ok=True)

    if not any(
        p["name"] == "TestProject"
        for p in list_projects()
    ):
        register_project(
            name="TestProject",
            description=(
                "A Python application for managing "
                "personal expenses, budgets and "
                "financial transactions."
            ),
            root_path=str(test_path)
        )

    for project in list_projects():
        print(
            project["id"],
            project["name"],
            project["root_path"]
        )


if __name__ == "__main__":
    main()
