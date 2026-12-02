"""Bounded attachment metadata; never opens or verifies an attached file."""
import json
from pathlib import Path


def resource_inventory(resources):
    entries, size = [], 0
    for resource in resources:
        item = dict(name=Path(resource["path"]).name, kind=resource["kind"],
                    tool_prefix=f"attached_{resource['id']}", read_only=True)
        if resource["kind"] == "file":
            item["relative_path"] = item["name"]
        length = len(json.dumps(item, ensure_ascii=True))
        if len(entries) >= 30 or size + length > 4000:
            break
        entries.append(item)
        size += length
    return dict(resources=entries, complete=len(entries) == len(resources), contents_opened=False)


def render_resource_inventory(resources):
    inventory = resource_inventory(resources)
    lines = ["Registered read-only attachments (metadata only; contents not opened or verified):"]
    for item in inventory["resources"]:
        lines.append(json.dumps(item, ensure_ascii=True))
    if not inventory["resources"]:
        lines.append("None registered.")
    if not inventory["complete"]:
        lines.append("Attachment inventory is incomplete because of the context limit.")
    lines.append("Use each attachment's tool_prefix tools for that resource. "
                 "An empty main-folder listing does not exclude these attachments. "
                 "Attached files use the exact relative_path shown; folders use paths within that folder. "
                 "Each resource still needs its own read permission.")
    return "\n".join(lines)
