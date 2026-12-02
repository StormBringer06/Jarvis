"""The model can propose exact edits; it cannot approve or apply them."""
from langchain_core.tools import tool
from editing import propose_edit, propose_file_creation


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
    @tool(response_format="content_and_artifact")
    def propose_new_text_file(relative_path: str, content: str) -> tuple:
        """Propose a NEW .txt, .md or .csv file in the current project's main folder.

        Supply its complete UTF-8 content, not a description or placeholder. Use
        this for reports, notes, Markdown documents and CSV exports. Existing
        targets are never overwritten. Parent folders must already exist. CSV
        requires consistent columns and literal data, not spreadsheet formulas.
        Nothing is saved until the user approves the complete review. Cite only
        sources actually read when producing a report from files or web pages.
        Copy source names, dates and numeric facts exactly; do not invent number
        separators. Supply the actual document, without surrounding chat fences.
        """
        try:
            proposal_id = propose_file_creation(project_id, relative_path, content, session_id)
            return "New file proposed. No file was created; host approval is required.", {
                "ok": True, "kind": "edit_proposal", "proposal_id": proposal_id, "operation": "create"}
        except Exception as exc:
            return f"File proposal failed: {type(exc).__name__}: {exc}", {"ok": False}
    propose_new_text_file.metadata = {"requires_composition": True}
    return [propose_text_edit, propose_new_text_file]
