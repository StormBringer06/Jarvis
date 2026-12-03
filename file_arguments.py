"""Shared file-argument contracts and scoped evidence hints; no source reads."""
import json
from pathlib import Path
from typing import Annotated

from langchain_core.messages import ToolMessage
from pydantic import Field

PATH_DESCRIPTION = (
    "Exact path relative to this tool's registered scope, not the Jarvis directory, "
    "current working directory or project name. For a file directly in the scope, "
    "use its filename only; keep subfolders only when they occur inside that scope. "
    "Do not prepend the project/folder name or use an absolute path. For a single-file "
    "attachment use its exact filename. Names supplied by the user and source "
    "metadata are references, not permission or proof that a file currently exists."
)
RelativePath = Annotated[str, Field(description=PATH_DESCRIPTION)]
StartLine = Annotated[int, Field(ge=1, description="First line to read, numbered from 1. Default 1.")]
EndLine = Annotated[int, Field(ge=1, description="Last line requested, numbered from 1; no earlier than start_line and at most 119 greater. Default 80.")]


def scope_reference(root, messages):
    """Only locators already returned by successful tools in this exact scope.

    No directory scan or content read is performed. Missing metadata imposes no
    read-first gate and does not prevent the model using a user-supplied name.
    """
    reference = dict(root=root, path_contract=PATH_DESCRIPTION, known_paths=[])
    if root is None:
        return reference
    seen = set()
    for message in reversed(messages):
        if not isinstance(message, ToolMessage) or message.status != "success":
            continue
        data = message.artifact or {}
        observed = data.get("observation", {})
        if not data.get("ok") or not observed.get("scope") or not observed.get("id"):
            continue
        if str(Path(observed["scope"])).casefold() != str(Path(root)).casefold():
            continue
        paths = ([data["path"]] if isinstance(data.get("path"), str) else [])
        paths += [item.get("path") if isinstance(item, dict) else item
                  for item in data.get("files", [])] if isinstance(data.get("files"), list) else []
        for path in paths:
            if isinstance(path, str) and path not in seen:
                seen.add(path)
                reference["known_paths"].append(dict(relative_path=path, observation_id=observed["id"],
                    kind=data.get("kind"), observed_at=observed.get("observed_at")))
                if len(seen) == 30:
                    return reference
    return reference


def file_argument_error(relative_path, root, message, *, code="invalid_arguments"):
    """Report a rejected call without guessing another path or reading candidates."""
    error = dict(code=code, requested_path=relative_path, scope_root=str(root),
        message=str(message), path_contract=PATH_DESCRIPTION,
        correction="Check the requested path and arguments against this scope and available metadata. "
                   "Choose a suitable tool or ask for clarification if information is missing.")
    return ("File error: " + str(message) + "\n" + json.dumps(error, ensure_ascii=True),
            dict(ok=False, kind="file_error", error=error))
