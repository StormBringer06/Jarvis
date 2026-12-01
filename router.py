
from pydantic import BaseModel, Field
from langchain_ollama import ChatOllama

from memory import list_projects, get_active_project


llm = ChatOllama(
    model="qwen3:4b",
    temperature=0,
    num_ctx=4096
)


class ProjectSelection(BaseModel):
    project_id: int | None = Field(
        description="Matching project ID, or null"
    )
    confidence: str = Field(
        description="high, medium, or low"
    )
    reason: str = Field(
        description="Brief explanation of why the project matches"
    )


router_llm = llm.with_structured_output(
    ProjectSelection,
    method="json_schema"
)


def select_project(task):
    projects = list_projects()
    active = get_active_project()

    if not projects:
        return None

    descriptions = "\n".join(
        f"{p['id']}: {p['name']} - {p['description']}"
        for p in projects
    )

    response = router_llm.invoke([

        (
            "system",
            """
            You are a project context classification system.

            Your task is to determine whether a user request
            refers to one of the registered projects.

            Rules:

            1. Select a project only when the request
            clearly relates to its name, purpose,
            or established project context.

            2. General knowledge questions, unrelated
            requests and standalone tasks must return
            project_id = null.

            3. The active project is only a weak hint.
            Never select it merely because it is active.

            4. If multiple projects could match,
            return project_id = null.

            5. Never invent project IDs.

            Examples:

            "Improve Jarvis orchestration"
            -> Select Jarvis

            "Add expense categorisation to my budgeting app"
            -> Select the budgeting project

            "What is the capital of France?"
            -> project_id = null

            "Explain quantum mechanics"
            -> project_id = null

            "Help me fix this code"
            -> project_id = null unless the project
            is explicitly established by context.

            Return your selection using the required schema.
            """
        ),
        (
            "human",
            f"Registered projects:\n{descriptions}\n\n"
            f"Active project: "
            f"{active['name'] if active else 'None'}\n\n"
            f"User task: {task}"
        )
    ])

    valid_ids = {p["id"] for p in projects}

    if (
        response.project_id not in valid_ids
        or response.confidence != "high"
    ):
        return None

    return next(
        p for p in projects
        if p["id"] == response.project_id
    )
