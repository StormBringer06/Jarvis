"""Manual registration of the Jarvis project; importing this module changes no registry."""

from pathlib import Path
from memory import (
    init_database,
    register_project,
    list_projects,
    set_active_project
)


def main():
    init_database()

    jarvis_path = Path(__file__).resolve().parent

    if not any(
        p["name"] == "Jarvis"
        for p in list_projects()
    ):
        register_project(
            name="Jarvis",
            description=(
                "A local general-purpose multi-agent AI "
                "assistant using Python, LangGraph, "
                "Ollama and Qwen3 4B."
            ),
            root_path=str(jarvis_path)
        )

    projects = list_projects()

    for project in projects:
        print(
            f"{project['id']}: {project['name']} "
            f"({project['root_path']})"
        )

    jarvis = next(
        p for p in projects
        if p["name"] == "Jarvis"
    )

    set_active_project(jarvis["id"])

    print("\nActive project: Jarvis")


if __name__ == "__main__":
    main()
