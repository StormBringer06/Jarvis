"""The model can propose exact edits; it cannot approve or apply them."""
from langchain_core.tools import tool
from editing import propose_edit


def create_edit_tools(project_id, session_id=None):
    @tool(response_format="content_and_artifact")
    def propose_text_edit(relative_path: str, old_text: str, new_text: str) -> tuple:
        """Prepare one exact text replacement matching once in an existing UTF-8 project file.

        No project file is changed. The host will display a full diff for separate
        human approval. This tool cannot approve, apply, run tests or execute code.
        """
        try:
            proposal_id = propose_edit(project_id, relative_path, old_text, new_text, session_id)
            return f"Edit proposal {proposal_id} created. No file changed; host review and approval are required.", {
                "ok": True, "kind": "edit_proposal", "proposal_id": proposal_id}
        except Exception as exc:
            return f"Edit proposal failed: {type(exc).__name__}: {exc}", {"ok": False}
    return [propose_text_edit]
