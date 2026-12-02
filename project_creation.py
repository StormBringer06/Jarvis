"""Host-mediated project creation requested by the local agent."""
from langchain_core.tools import tool


def create_project_tool(permission_gate):
    @tool(response_format="content_and_artifact")
    def request_new_project(name: str, description: str = "", parent_path: str = "") -> tuple:
        """Create a named project folder after the host asks for permission.

        Use for a substantial new artifact that should live in its own project,
        such as a new budget spreadsheet. Leave parent_path empty to use Jarvis/projects.
        Only supply an absolute parent_path when the user explicitly specifies a
        different existing parent folder. Continue the original task after creation.
        """
        try:
            if len(description) > 300:
                raise ValueError("Project description must be 300 characters or fewer")
            project = permission_gate.create_project(name, description, parent_path)
            return (f"Created project {project['name']} at {project['root_path']}. "
                    "Continue the original request using the project tools.",
                    dict(ok=True, kind="project_created", project=project))
        except (ValueError, OSError) as exc:
            return f"Project creation failed: {exc}", {"ok": False, "kind": "project_creation"}

    return request_new_project
