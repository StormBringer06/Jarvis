"""Permission-controlled recall of dated tool snapshots, never assistant prose."""
from collections import defaultdict
from copy import deepcopy
from pathlib import Path

from langchain_core.tools import tool

from capabilities import Effect
from evidence import observation
from web_tools import normalise_url, normalise_search_query


def register_retained_tools(registry, session_id, project, workspace):
    if session_id is None:
        return
    import memory
    records = memory.retained_sources(session_id, project["id"] if project else None)
    scopes = {(effect.value, str(Path(root).resolve()).casefold()) for effect, root in registry.read_scopes() if root}
    groups = defaultdict(list)
    for receipt in records:
        data = observation(receipt)
        effect, root = receipt.effect, data.get("scope")
        if effect in {Effect.PROJECT_READ.value, Effect.MCP_GIT_READ.value}:
            if not root or (effect, str(Path(root).resolve()).casefold()) not in scopes:
                continue
        elif effect == Effect.WORKSPACE_READ.value:
            if project is not None or (root and Path(root).resolve() != Path(workspace).resolve()):
                continue
            root = str(workspace)
        elif effect not in {Effect.NETWORK.value, Effect.WEB_SEARCH.value}:
            continue
        try:
            url = normalise_url(data["requested_url"]) if effect == Effect.NETWORK.value else None
            query = normalise_search_query(data["query"]) if effect == Effect.WEB_SEARCH.value else None
        except (KeyError, ValueError, TypeError):
            continue
        groups[(effect, root, url, query)].append(receipt)
    for index, ((effect, root, url, query), sources) in enumerate(groups.items(), 1):
        recall = _recall_tool(index, sources)
        registry.register(recall, Effect(effect), root, permission_url=url, permission_query=query)


def _recall_tool(index, sources):
    by_id = {r.call_id: r for r in sources}
    inventory = [dict(id=r.call_id, **{key: value for key, value in observation(r).items()
        if key in {"path", "kind", "sheet", "observed_at", "source_sha256", "requested_url", "query"}}) for r in sources]
    @tool(f"recall_source_{index}", response_format="content_and_artifact")
    def recall_source(observation_id: str) -> tuple:
        """Recall a dated source snapshot by ID. Does not re-open or refresh its source."""
        source = by_id.get(observation_id)
        if source is None:
            return "Unknown snapshot ID for this scope.", {"ok": False}
        artifact = deepcopy(source.artifact)
        artifact.pop("observation", None)
        original = observation(source)
        artifact["retained_from"] = original
        artifact["freshness"] = "Historical snapshot; source has not been rechecked"
        return ("Historical source snapshot. Its original observation time and version are retained; "
                "this is not a fresh read.\n" + source.content, artifact)
    recall_source.metadata = {"retained_context": True, "snapshot_inventory": inventory}
    recall_source.description += " Choose an observation ID from the retained-source index in the reference data. Historical data only; choose a normal read tool to refresh."
    return recall_source
