"""Project selection is independent of tool authorisation and conversation history."""
import re


def resolve_project(task, projects, explicit=None, general=False):
    """Recognise unambiguous names; an active-project hint grants nothing."""
    if general:
        return None, None
    if explicit:
        matches = [project for project in projects if project["name"].casefold() == explicit.casefold()]
        if len(matches) > 1:
            return None, "Project names are ambiguous; use distinct registered names."
        return (matches[0], None) if matches else (None, f"Unknown project: {explicit}")
    matches = [project for project in projects
               if re.search(r"(?<!\w)" + re.escape(project["name"]) + r"(?!\w)", task, re.I)]
    if len(matches) > 1:
        return None, "Multiple projects match. Select one with --project NAME."
    return (matches[0] if matches else None), None


def requests_new_project(task):
    """Recognise new, substantial artifacts that should get their own folder."""
    creation = re.search(r"\b(?:create|make|build|generate|start|set\s+up)\b", task, re.I)
    artifact = re.search(
        r"\b(?:new\s+)?(?:budget(?:t?ing)?\s+)?(?:spreadsheet|workbook|"
        r"presentation|report|website|web\s+app|application|app|project)\b", task, re.I)
    existing = re.search(
        r"\b(?:in|inside|within|under|for)\s+(?:this|the|my|our|existing|current)\s+"
        r"(?:project|folder|workbook|spreadsheet)\b", task, re.I)
    return bool(creation and artifact and not existing)


def needs_project_context(task):
    """Distinguish project/file work and contextual follow-ups from general questions."""
    if re.search(r"\b[\w./\\-]+\.(?:py|js|jsx|ts|tsx|json|md|txt|toml|ya?ml|html|css|sql|csv|xlsx)\b", task, re.I):
        return True
    object_mention = re.search(
        r"\b(?:file|folder|project|spreadsheet|workbook|worksheet|sheet|"
        r"codebase|repository|repo|source\s+code|document|notes|bug|test|"
        r"app|application|website|site|code|function|feature|script|module|"
        r"interface|component|page)\b", task, re.I)
    action = re.search(
        r"\b(?:read|open|inspect|see|edit|update|change|fix|debug|review|search|"
        r"find|list|add|remove|implement|refactor|continue|modify|summari[sz]e)\b", task, re.I)
    reference = re.search(r"\b(?:this|that|it|same|previous|continue)\b", task, re.I)
    return bool((object_mention and action) or (reference and action))


def resolve_chat_project(task, projects, mode, selected_project=None, previous_project=None):
    """Choose conversational context without treating selection as file permission."""
    if mode == "general":
        return None, None
    named, error = resolve_project(task, projects)
    if error or named:
        return named, error
    if requests_new_project(task):
        return None, None
    if mode == "project":
        if selected_project is None:
            return None, "Selected project no longer exists"
        return selected_project, None
    if mode == "auto" and needs_project_context(task):
        if previous_project is not None:
            project = next((project for project in projects if project["id"] == previous_project), None)
            if project is not None:
                return project, None
        if len(projects) == 1:
            return projects[0], None
        if len(projects) > 1:
            return None, "I couldn't infer which project you mean. Mention its name or choose one for this chat."
        return None, "No project is available for this file task. Add a project folder first."
    return None, None
