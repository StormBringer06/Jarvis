"""Trusted tool registration, permission enforcement, and per-task execution receipts.

Tool metadata is supplied by application code, never by a model or MCP annotation.
This is a host policy boundary, not an operating-system sandbox.
"""
from records import Receipt
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import uuid4
from pydantic import ValidationError

DEFAULT_COMPLEX_MODEL_CALLS = 32


class BudgetExceeded(RuntimeError):
    """A host limit, distinct from a model claim that information is missing."""


class Effect(StrEnum):
    COMPUTE = "compute"
    WORKSPACE_READ = "workspace_read"
    PROJECT_READ = "project_read"
    PROJECT_CREATE = "project_create"
    MCP_GIT_READ = "mcp_git_read"
    FILE_WRITE = "file_write"
    COMMAND = "command"
    NETWORK = "network"
    WEB_SEARCH = "web_search"
    EXTERNAL_WRITE = "external_write"


@dataclass(frozen=True)
class Policy:
    workspace_read: bool = True
    project_read_roots: frozenset[str] = frozenset()
    web_read_urls: frozenset[str] = frozenset()
    web_search_queries: frozenset[str] = frozenset()
    mcp_git_roots: frozenset[str] = frozenset()
    permission_gate: Any = field(default=None, repr=False, compare=False)

    def report_progress(self, stage, message):
        callback = getattr(self.permission_gate, "progress", None)
        if callable(callback):
            callback(stage, message)

    def available(self, effect: Effect, root=None) -> bool:
        """Advertising a requestable tool never grants or prompts for access."""
        return self.permits(effect, root) or bool(
            self.permission_gate and self.permission_gate.can_request(effect, root))

    def authorise(self, effect: Effect, root=None, *, url=None, query=None, operation=None) -> bool:
        if getattr(self.permission_gate, "cancelled", False) is True:
            return False
        if effect == Effect.NETWORK:
            if url is None:
                return False
            if self.permits_url(url):
                return True
        elif effect == Effect.WEB_SEARCH:
            from web_tools import normalise_search_query
            try:
                if normalise_search_query(query) in self.web_search_queries:
                    return True
            except (TypeError, ValueError):
                return False
        elif self.permits(effect, root):
            return True
        if self.permission_gate is None:
            return False
        if effect == Effect.MCP_GIT_READ and not self.authorise(Effect.PROJECT_READ, root, operation=operation):
            return False
        return self.permission_gate.authorise(effect, root, url=url, query=query, operation=operation)

    def permits_url(self, url) -> bool:
        from web_tools import normalise_url
        try:
            return normalise_url(url) in {normalise_url(grant) for grant in self.web_read_urls}
        except (ValueError, TypeError):
            return False

    def permits(self, effect: Effect, root: str | None = None) -> bool:
        if effect == Effect.COMPUTE:
            return True
        if effect == Effect.WORKSPACE_READ:
            return self.workspace_read
        if effect == Effect.NETWORK:
            return bool(self.web_read_urls)
        if effect == Effect.WEB_SEARCH:
            return bool(self.web_search_queries)
        if effect == Effect.MCP_GIT_READ and root:
            resolved = str(Path(root).resolve()).casefold()
            return self.permits(Effect.PROJECT_READ, root) and any(
                str(Path(grant).resolve()).casefold() == resolved for grant in self.mcp_git_roots)
        if effect == Effect.PROJECT_READ and root:
            resolved = str(Path(root).resolve()).casefold()
            return any(str(Path(grant).resolve()).casefold() == resolved
                       for grant in self.project_read_roots)
        # No write, command or submission grant exists in this release.
        return False


@dataclass
class Budget:
    max_tools: int = 20
    max_models: int = 6
    tools: int = 0
    models: int = 0
    max_delegated_models: int | None = None
    max_plan_nodes: int = 128
    _delegating: bool = field(default=False, init=False, repr=False)

    def enter_delegation(self):
        """Allocate the host-configured complex-task ceiling once; never reset usage."""
        if not self._delegating:
            if self.max_delegated_models is not None:
                self.max_models = max(self.max_models, self.max_delegated_models)
            self._delegating = True

    def model_call(self):
        if self.models >= self.max_models:
            raise BudgetExceeded("Model-call budget exhausted")
        self.models += 1


@dataclass(frozen=True)
class RegisteredTool:
    tool: Any
    effect: Effect
    root: str | None = None
    permission_url: str | None = None
    permission_query: str | None = None


class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, RegisteredTool] = {}
        self.history: list[Receipt] = []
        self.proposal_review = None

    def register(self, tool, effect: Effect, root: str | None = None, *, permission_url=None, permission_query=None):
        if tool.name in self._tools:
            raise ValueError(f"Duplicate tool: {tool.name}")
        if not isinstance(effect, Effect):
            raise ValueError("A trusted effect classification is required")
        if effect in {Effect.PROJECT_READ, Effect.MCP_GIT_READ} and not root:
            raise ValueError("Project tools require a root")
        self._tools[tool.name] = RegisteredTool(tool, effect, root, permission_url, permission_query)

    def available(self, policy: Policy):
        # Bind model-visible scope from trusted registration, not adapter claims.
        # Copy the view so shared tool objects cannot retain another registry's root.
        result = []
        for entry in self._tools.values():
            if not policy.available(entry.effect, entry.root):
                continue
            selected = entry.tool
            if entry.root and "relative_path" in selected.args:
                selected = selected.model_copy(update={"metadata": {
                    **(selected.metadata or {}), "file_scope": {"root": entry.root}}})
            if "source_observations" in selected.args:
                from evidence import observation
                references = {receipt.call_id: observation(receipt) for receipt in self.history
                              if receipt.status == "succeeded" and receipt.artifact.get("observation")}
                selected = selected.model_copy(update={"metadata": {
                    **(selected.metadata or {}), "source_references": list(references.values())[-20:], "source_observation_ids": list(references)}})
            result.append(selected)
        return result

    def retained_inventory(self):
        """Metadata only; recalled payloads still require normal dispatch permission."""
        return [{"tool": entry.tool.name, **item} for entry in self._tools.values()
                for item in (entry.tool.metadata or {}).get("snapshot_inventory", [])]

    def read_scopes(self):
        """Host-owned current registrations, for validating retained source scopes."""
        return [(entry.effect, entry.root) for entry in self._tools.values()]

    def retire_file_scopes(self):
        """Host-only scope transition after approved project creation; retain receipts."""
        file_effects = {Effect.PROJECT_READ, Effect.WORKSPACE_READ, Effect.MCP_GIT_READ}
        self._tools = {name: entry for name, entry in self._tools.items() if entry.effect not in file_effects
                       and not (entry.tool.metadata or {}).get("retained_context")}

    def source_observations(self, identifiers):
        """Resolve declared references in this task; never infer factual support."""
        from evidence import observation
        if len(identifiers) > 20 or len(set(identifiers)) != len(identifiers):
            raise ValueError("Use at most 20 distinct observation IDs")
        records = {r.call_id: observation(r) for r in self.history
                   if r.status == "succeeded" and r.artifact.get("observation")}
        if any(identifier not in records for identifier in identifiers):
            raise ValueError("Unknown source observation; use IDs from successful current-task evidence")
        return [records[identifier] for identifier in identifiers]

    def call_batch(self, calls: list[dict], policy: Policy, budget: Budget, *, proposal_sources=()) -> list[Receipt]:
        # Resolve every requested ID, including rejected batches; never partially execute one.
        over_budget = len(calls) > budget.max_tools - budget.tools
        results = []
        for call in calls:
            name = call["name"]
            entry = self._tools.get(name)
            effect = entry.effect.value if entry else "unknown"
            error = ("Tool budget exceeded" if over_budget else
                     "Unknown tool" if entry is None else
                     "Permission denied" if not policy.authorise(entry.effect,
                          call.get("args", {}).get("parent_path") if entry.effect == Effect.PROJECT_CREATE else entry.root,
                          url=(entry.permission_url or call.get("args", {}).get("url")) if entry.effect == Effect.NETWORK else None,
                          query=(entry.permission_query or call.get("args", {}).get("query")) if entry.effect == Effect.WEB_SEARCH else None,
                          operation=(f"{name}: {call.get('args', {}).get('name', '')}"
                                     if entry and entry.effect == Effect.PROJECT_CREATE else name)) else None)
            if error:
                policy.report_progress("blocked", "An operation was blocked by access or task limits")
                failure_kind = "budget_exhausted" if over_budget else "missing_tool" if entry is None else "access_denied"
                results.append(Receipt(call["id"], name, effect, "denied", error,
                    dict(ok=False, failure_kind=failure_kind)))
                results[-1].arguments = dict(call.get("args", {}))
                self.history.append(results[-1])
                continue
            budget.tools += 1
            stage = ("preparing" if name.startswith(("propose_", "request_new_")) else
                     "searching" if entry.effect == Effect.WEB_SEARCH else
                     "calculating" if entry.effect == Effect.COMPUTE else "reading")
            target = call.get("args", {}).get("relative_path")
            label = {"preparing": "Preparing a reviewable result", "searching": "Searching the approved query",
                     "calculating": "Calculating", "reading": "Reading authorised evidence"}[stage]
            policy.report_progress(stage, label + (f": {target}" if isinstance(target, str) else ""))
            try:
                output = entry.tool.invoke({**call, "type": "tool_call"})
                artifact = output.artifact if isinstance(output.artifact, dict) else {}
                content = str(output.content)
                # Built-in adapters supply an explicit receipt; legacy text tools have no
                # success certificate and cannot be used for deterministic verification.
                failed = output.status == "error" or artifact.get("ok") is False
                if not failed and artifact.get("ok") and entry.effect in {
                        Effect.PROJECT_READ, Effect.WORKSPACE_READ, Effect.NETWORK,
                        Effect.WEB_SEARCH, Effect.MCP_GIT_READ} and artifact.get("kind") != "edit_proposal":
                    artifact = {**artifact, "observation": dict(id=call["id"], scope=entry.root, effect=effect,
                        observed_at=datetime.now(timezone.utc).isoformat())}
                results.append(Receipt(call["id"], name, effect,
                    "failed" if failed else "succeeded", content, artifact))
            except Exception as exc:
                results.append(Receipt(call["id"], name, effect, "failed",
                    f"{type(exc).__name__}: {exc}", dict(ok=False,
                        failure_kind="invalid_arguments" if isinstance(exc, ValidationError) else "tool_failure")))
            results[-1].arguments = dict(call.get("args", {}))
            if results[-1].status == "succeeded" and results[-1].artifact.get("kind") == "edit_proposal" and self.proposal_review:
                results[-1].artifact["delegation_sources"] = list(proposal_sources)
                self.proposal_review(results[-1])
            policy.report_progress("tool_complete" if results[-1].status == "succeeded" else "tool_failed",
                                   "Operation finished" if results[-1].status == "succeeded" else "Operation could not finish")
            results[-1].arguments = dict(call.get("args", {}))
            self.history.append(results[-1])
        return results

    def call(self, name, args, policy, budget):
        return self.call_batch([dict(name=name, args=args, id=str(uuid4()))], policy, budget)[0]

    def deny_batch(self, calls, reason):
        """Resolve every ID when a host execution guard stops a whole batch."""
        results = []
        for call in calls:
            entry = self._tools.get(call["name"])
            results.append(Receipt(call["id"], call["name"], entry.effect.value if entry else "unknown",
                                   "denied", reason, arguments=dict(call.get("args", {}))))
        self.history.extend(results)
        return results
