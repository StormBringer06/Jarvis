"""Host-owned local MCP profile. Server descriptions and annotations grant nothing.

Only the pinned official Git server is launched, never a model-supplied command.
Output excerpts and wall-clock time are bounded; this is not an OS sandbox or a
hard memory limit on server output. Each call owns and closes its stdio process.
"""
import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib.metadata import version
import json
import os
from pathlib import Path
import shutil
import sys

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict, Field


ALLOWED_TOOLS = ("git_status", "git_diff_unstaged", "git_diff_staged", "git_log")
DEPENDENCIES = {"mcp": "2.3.0", "mcp-server-git": "2026.11.27", "GitPython": "3.2.1"}
CONFIG_PATH = Path(__file__).with_name("mcp_config.json")


@dataclass(frozen=True)
class GitProfile:
    tools: tuple[str, ...] = ALLOWED_TOOLS
    timeout_seconds: int = 15
    max_output_chars: int = 6000


def load_profile(path=CONFIG_PATH):
    path = Path(path)
    if path.stat().st_size > 8192:
        raise ValueError("MCP configuration exceeds 8192 bytes")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) != {"version", "servers"} or type(data["version"]) is not int or data["version"] != 1:
        raise ValueError("Unsupported MCP configuration")
    servers = data["servers"]
    if not isinstance(servers, dict) or set(servers) != {"git"}:
        raise ValueError("Only the reviewed Git profile is supported")
    entry = servers["git"]
    expected = {"enabled", "profile", "tools", "timeout_seconds", "max_output_chars"}
    if not isinstance(entry, dict) or set(entry) != expected or type(entry["enabled"]) is not bool or entry["profile"] != "official-git-stdio":
        raise ValueError("Invalid Git MCP profile")
    names = entry["tools"]
    if not isinstance(names, list) or not names or any(not isinstance(name, str) or name not in ALLOWED_TOOLS for name in names) or len(set(names)) != len(names):
        raise ValueError("Git MCP tools must be a non-empty subset of the read-only allowlist")
    for key, low, high in (("timeout_seconds", 1, 30), ("max_output_chars", 256, 12000)):
        if type(entry[key]) is not int or not low <= entry[key] <= high:
            raise ValueError(f"Invalid {key}")
    return GitProfile(tuple(names), entry["timeout_seconds"], entry["max_output_chars"]) if entry["enabled"] else None


def repository_root(root):
    root = Path(root).resolve(strict=True)
    metadata = root / ".git"
    if not metadata.is_dir() or metadata.is_symlink() or metadata.is_junction() or metadata.resolve() != metadata:
        raise ValueError("Git MCP requires a project rooted at an ordinary repository; linked worktrees are unsupported")
    # The server also checks opened metadata/index paths on every tool call.
    for relative in ("commondir", "objects/info/alternates", "objects/info/http-alternates"):
        if (metadata / relative).exists():
            raise ValueError("External Git metadata and object stores are unsupported")
    return root


def server_parameters(root):
    from mcp import StdioServerParameters
    from mcp.client.stdio import DEFAULT_INHERITED_ENV_VARS
    executable = shutil.which("git")
    if not executable or Path(executable).resolve().is_relative_to(root):
        raise ValueError("A trusted Git executable outside the selected project is required")
    executable = str(Path(executable).resolve())
    # Override every SDK inherited variable, then retain only OS/runtime essentials.
    env = {key: "" for key in DEFAULT_INHERITED_ENV_VARS}
    for key in ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP", "PATHEXT", "PROCESSOR_ARCHITECTURE"):
        if key in os.environ:
            env[key] = os.environ[key]
    env.update({
        "PATH": os.pathsep.join(dict.fromkeys([str(Path(executable).parent), str(Path(sys.executable).parent),
                     str(Path(os.environ.get("SYSTEMROOT", "/")) / "System32")])),
        "GIT_PYTHON_GIT_EXECUTABLE": executable,
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": str(root),
        "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1",
        "GIT_LFS_SKIP_SMUDGE": "1", "GIT_ATTR_NOSYSTEM": "1",
    })
    return StdioServerParameters(command=sys.executable,
        args=["-I", "-m", "mcp_server_git", "--repository", str(root)], env=env, cwd=sys.base_prefix)


def validate_schema(schema, arguments):
    from jsonschema import Draft202012Validator
    if len(json.dumps(schema)) > 24000:
        raise ValueError("MCP input schema exceeds the host limit")
    def check(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"$ref", "$dynamicRef"} and (not isinstance(item, str) or not item.startswith("#")):
                    raise ValueError("External schema references are forbidden")
                check(item)
        elif isinstance(value, list):
            for item in value:
                check(item)
    check(schema)
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(arguments)


async def exchange(parameters, name, arguments, profile):
    from mcp import Client
    import anyio
    # AnyIO cancellation allows the SDK's shielded, bounded process-tree cleanup.
    with anyio.fail_after(profile.timeout_seconds):
        async with Client(parameters, read_timeout_seconds=profile.timeout_seconds) as client:
            listing = await client.list_tools()
            advertised = [tool for tool in listing.tools if tool.name == name]
            if len(advertised) != 1:
                raise ValueError("Allowlisted tool missing or duplicated in MCP discovery")
            validate_schema(advertised[0].input_schema, arguments)
            return await client.call_tool(name, arguments)


def read_git(root, profile, name, arguments):
    if name not in ALLOWED_TOOLS or name not in profile.tools:
        raise ValueError("Git MCP tool is not allowlisted")
    # A second, host-owned schema check also protects direct adapter callers.
    schema = LogInput if name == "git_log" else DiffInput if "diff" in name else EmptyInput
    arguments = schema.model_validate(arguments).model_dump()
    for package, expected in DEPENDENCIES.items():
        if version(package) != expected:
            raise ValueError(f"Reviewed MCP profile requires {package}=={expected}")
    root = repository_root(root)
    result = asyncio.run(exchange(server_parameters(root), name, {"repo_path": str(root), **arguments}, profile))
    pieces = []
    unsupported = False
    remaining = profile.max_output_chars
    truncated = False
    for block in result.content:
        if block.type != "text":
            unsupported = True
            continue
        if block.text and pieces and remaining:
            pieces.append("\n")
            remaining -= 1
        if block.text and remaining:
            pieces.append(block.text[:remaining])
        truncated |= len(block.text) > remaining
        remaining = max(0, remaining - len(block.text))
    text = "".join(pieces)
    ok = not result.is_error and not unsupported
    if unsupported:
        text += "\nUnsupported MCP content was refused."
    if truncated:
        text += "\n[Git output excerpt truncated]"
    artifact = dict(ok=ok, kind="mcp_git", server="official-git-stdio", tool=name,
        root=str(root), retrieved_at=datetime.now(timezone.utc).isoformat(), truncated=truncated,
        versions=DEPENDENCIES)
    return text, artifact


class EmptyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DiffInput(EmptyInput):
    context_lines: int = Field(default=3, ge=0, le=5, strict=True)


class LogInput(EmptyInput):
    max_count: int = Field(default=10, ge=1, le=20, strict=True)


class StrictMCPTool(StructuredTool):
    def _to_args_and_kwargs(self, tool_input, tool_call_id):
        # LangChain skips validation for zero-field schemas; enforce it here too.
        validated = self.args_schema.model_validate(tool_input)
        return (), validated.model_dump()


def create_git_tools(root):
    profile = load_profile()
    if profile is None:
        return []
    root = str(repository_root(root))
    tools = []
    descriptions = {
        "git_status": "Read the selected project's Git status.",
        "git_diff_unstaged": "Read the selected project's unstaged Git diff (bounded excerpt).",
        "git_diff_staged": "Read the selected project's staged Git diff (bounded excerpt).",
        "git_log": "Read the selected project's recent commits (bounded excerpt).",
    }
    for name in profile.tools:
        def invoke(_name=name, **arguments):
            return read_git(root, profile, _name, arguments)
        tools.append(StrictMCPTool.from_function(func=invoke, name="mcp_" + name,
            description=descriptions[name], args_schema=LogInput if name == "git_log" else DiffInput if "diff" in name else EmptyInput,
            response_format="content_and_artifact"))
    return tools
