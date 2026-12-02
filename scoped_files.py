"""Shared application-level path policy for registered read-only tools."""
from pathlib import Path

IGNORED_DIRS = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".next", "dist",
    "build", "data", ".aws", ".ssh", ".codex", ".agents",
}


def resolve_unlinked_path(path: str | Path) -> Path:
    selected = Path(path).expanduser()
    if not selected.is_absolute():
        raise ValueError("Choose an absolute file or folder path")
    current = selected
    while current != current.parent:
        if current.is_symlink() or current.is_junction():
            raise ValueError("Symbolic links and junctions are forbidden")
        current = current.parent
    return selected.resolve(strict=True)


def resolve_read_path(root: Path, relative_path: str) -> Path:
    candidate = Path(relative_path)
    if candidate.is_absolute() or candidate.drive or not candidate.parts:
        raise ValueError("Provide a relative path within the selected root")
    current = root
    for part in candidate.parts:
        if (part == ".." or part.startswith(".") or ":" in part
                or part.endswith((" ", ".")) or part.casefold() in IGNORED_DIRS):
            raise ValueError("Protected path")
        current = current / part
        if current.is_symlink() or current.is_junction():
            raise ValueError("Linked paths are forbidden")
    resolved = current.resolve()
    if not resolved.is_relative_to(root):
        raise ValueError("Path outside the selected root")
    if any(word in resolved.name.casefold() for word in ("secret", "credential", "password", "token")):
        raise ValueError("Protected filename")
    return resolved
