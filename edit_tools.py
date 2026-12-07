"""The model can propose exact edits; it cannot approve or apply them."""
from file_arguments import RelativePath
from langchain_core.tools import tool
from typing import Literal, Annotated
from pydantic import Field
from editing import propose_edit, propose_file_creation


def create_edit_tools(project_id, session_id=None, *, evidence_resolver=None):
    @tool(response_format="content_and_artifact")
    def propose_text_edit(relative_path: RelativePath,
            old_text: Annotated[str, Field(description="Exact existing UTF-8 substring to replace; it must occur once. Preserve whitespace and line breaks. Use supplied text or observed contents; never guess an unknown original.")],
            new_text: Annotated[str, Field(description="Complete replacement for old_text only, preserving the user's exact supplied values. Text outside the matched substring remains unchanged; do not include an unrelated whole-file rewrite.")]) -> tuple:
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
    def propose_new_text_file(relative_path: RelativePath, content: Annotated[str, Field(
                              description="Complete output text, using facts already supplied or actually obtained. This tool cannot read sources or gather missing information.")],
                              content_basis: Annotated[Literal["user_supplied", "generated", "source_based", "mixed"], Field(
                                  description="user_supplied: actual facts/text inline in the user message, not source filenames or instructions. source_based: facts obtained from files/pages. generated: requested hypothetical examples/templates. mixed: sources plus generated material.")],
                              source_observations: Annotated[list[str] | None, Field(
                                  description="Exact current-task observation IDs supporting source-based/mixed content. Not filenames or invented IDs. Empty is allowed for user-supplied/generated content.")] = None) -> tuple:
        """Propose a NEW .txt, .md or .csv file in the current project's main folder.

        Stores supplied content only: never opens, reads or summarises sources.
        If required facts are missing, use suitable information-gathering tools.
        Declare content_basis honestly. Source-based/mixed content requires
        source_observations from actual successful tool results. Supplied text
        and generated examples/templates need no source observations.

        Supply its complete UTF-8 content, not a description or placeholder. Use
        this for reports, notes, Markdown documents and CSV exports. Existing
        targets are never overwritten. Parent folders must already exist. CSV
        requires consistent columns and literal data, not spreadsheet formulas.
        Nothing is saved until the user approves the complete review. Declare
        content_basis as user_supplied, generated, source_based or mixed.
        Source-based or mixed content requires source_observations with actual
        observation IDs. Leave empty for user-supplied text or generated content. No read sequence
        is required. Source references identify snapshots, not verified claims.
        Copy source names, dates and numeric facts exactly; do not invent number
        separators. Supply the actual document, without surrounding chat fences.
        """
        try:
            identifiers = source_observations or []
            if content_basis in {"source_based", "mixed"} and not identifiers:
                message = ("Source-based content needs source observation IDs. Available evidence is insufficient; "
                           "obtain the missing information with suitable tools, then retry")
                return message, {"ok": False, "kind": "proposal_input_error", "error": {
                    "code": "missing_source_evidence", "message": message,
                    "correction": "Gather missing facts and their actual observation IDs, or ask for missing information. "
                                  "A rejected proposal has not gathered those facts. No file was proposed."}}
            if identifiers and evidence_resolver is None:
                raise ValueError("No current-task source observations are available")
            sources = evidence_resolver(identifiers) if evidence_resolver else []
            proposal_id = propose_file_creation(project_id, relative_path, content, session_id,
                                                source_observations=sources, content_basis=content_basis)
            return "New file proposed. No file was created; host approval is required.", {
                "ok": True, "kind": "edit_proposal", "proposal_id": proposal_id, "operation": "create",
                "source_observations": sources,
                "evidence_note": "Declared snapshots only; factual support has not been verified" if sources
                                 else "No tool-source references declared; factual support has not been verified"}
        except Exception as exc:
            return f"File proposal failed: {type(exc).__name__}: {exc}", {"ok": False}
    propose_new_text_file.metadata = {"requires_composition": True, "composition_fields": ["content"]}
    return [propose_text_edit, propose_new_text_file]
