"""Semantic context decisions are separate from host-owned file authorisation."""


def resolve_project(task, projects, explicit=None, general=False):
    """Resolve an explicit UI/CLI selection; message text never selects a project."""
    if general or explicit is None:
        return None, None
    matches = [project for project in projects if project["name"].casefold() == explicit.casefold()]
    if len(matches) > 1:
        return None, "Project names are ambiguous; use distinct registered names."
    return (matches[0], None) if matches else (None, f"Unknown project: {explicit}")


def resolve_chat_project(task, projects, mode, selected_project=None, previous_project=None,
                         *, model=None, budget=None, history=(), diagnostics=None):
    """Infer a registered context with the LLM; never infer an access grant.

    Explicit modes are authoritative. Invalid or unfinished inference asks for
    clarification instead of falling back to a project selected by word matching.
    """
    if mode == "general":
        return None, None
    if mode == "project":
        return (selected_project, None) if selected_project else (None, "Selected project no longer exists")
    if mode != "auto":
        return None, "Unknown project selection mode"
    if not projects:
        return None, None
    from coordinator import literal_arithmetic_expression
    if literal_arithmetic_expression(task) is not None:
        return None, None
    if model is None or budget is None:
        return None, "Project inference is unavailable. Choose a project or General for this request."
    from diagnostics import model_step, invalid_context
    diagnostics = diagnostics if diagnostics is not None else []
    try:
        decision = model_step(budget, diagnostics, "context_selection",
            lambda: model.select_context(task, projects, previous_project=previous_project, history=history))
        if not isinstance(decision, dict) or set(decision) != {"action", "project_id", "text"}:
            raise ValueError("Invalid context decision")
        if not isinstance(decision["text"], str):
            raise ValueError("Invalid context clarification")
        action, project_id = decision["action"], decision["project_id"]
        if action in {"general", "clarify"} and project_id is None:
            return (None, None) if action == "general" else (
                None, decision["text"].strip() or "Which project should I use for this request?")
        if action == "project" and type(project_id) is int:
            project = next((item for item in projects if item["id"] == project_id), None)
            if project is not None:
                return project, None
        raise ValueError("The model selected an unregistered context")
    except Exception:
        invalid_context(diagnostics)
        return None, "I could not determine the project context. Choose a project or General, then retry."
