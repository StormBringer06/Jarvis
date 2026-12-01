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
