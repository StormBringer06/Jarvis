"""Task-local source provenance and honest model-context coverage.

Observations describe tool returns, not truth, understanding or live freshness.
No observation grants access or prescribes which tool should run next.
"""
import json


def render_source_review(records):
    """Describe returned source coverage for a human reviewing a proposal."""
    lines = []
    for record in records:
        source = record.get("path") or record.get("final_url") or record.get("query") or record["tool"]
        lines.append(f"- {source} [{record.get('kind', 'tool result')}]\n  Observation: {record['id']}")
        scope = record.get("scope") or record.get("requested_url") or record.get("final_url")
        scope = scope or ("Jarvis workspace" if record.get("effect") == "workspace_read" else "approved public query")
        lines.append(f"  Scope: {scope}")
        lines.append(f"  Observed: {record['observed_at']}")
        if record.get("retained_from"):
            original = record["retained_from"]
            lines.append(f"  Recalled snapshot originally observed: {original['observed_at']} (source not refreshed)")
        if "start_line" in record:
            lines.append(f"  Returned lines: {record['start_line']}-{record['end_line']} of {record['total_lines']}; "
                         + ("complete file" if record.get("complete") else "partial file"))
        elif "returned_cells" in record:
            lines.append(f"  Sheet: {record['sheet']}; returned cells: {', '.join(record['returned_cells'])}")
            lines.append(f"  Requested range complete: {record.get('range_complete', False)}; formulas not recalculated")
        elif "selected_lines" in record:
            lines.append(f"  Selected static facts at lines: {record['selected_lines']}; not full file contents")
        if record.get("truncated"):
            lines.append("  Source result was truncated")
        digest = record.get("source_sha256") or record.get("captured_bytes_sha256")
        if digest:
            lines.append(f"  Source SHA-256: {digest}")
    lines.append("Snapshots have not been rechecked for freshness. Returned coverage may exceed the model's visible excerpt.")
    return "\n".join(lines)


def observation(receipt):
    """Expose bounded source metadata, keeping payloads in their tool results."""
    data = receipt.artifact
    record = dict(data.get("observation", {}))
    record.update(tool=receipt.name, status=receipt.status)
    if receipt.effect:
        record["effect"] = receipt.effect
    for key in ("kind", "path", "source_sha256", "captured_bytes_sha256", "final_url",
                "requested_url", "retrieved_at", "query", "sheet", "requested_range",
                "start_line", "end_line", "total_lines", "complete", "range_complete",
                "workbook_complete", "truncated", "formulas_recalculated"):
        if key in data:
            record[key] = data[key]
    if "cells" in data:
        record["returned_cells"] = [cell["cell"] for cell in data["cells"]]
    if data.get("kind") == "python_structure":
        record["selected_lines"] = data.get("lines", [])
    if data.get("retained_from"):
        record["retained_from"] = data["retained_from"]
    record["freshness"] = "Snapshot at observation time; current source has not been rechecked"
    return record


def model_tool_message(message, limit, *, include_header=True):
    """Bound content once and distinguish source coverage from visible coverage."""
    from records import Receipt
    original = str(message.content)
    visible = original[:limit]
    shortened = len(original) > limit
    record = observation(Receipt(message.tool_call_id, message.name, "", "failed" if message.status == "error" else "succeeded",
                                 original, message.artifact or {}))
    # Older specialist/legacy results may have no host observation certificate.
    if not record.get("id"):
        record = {}
    visibility = dict(returned_characters=len(original), visible_characters=len(visible),
                      excerpt_truncated=shortened)
    header = ("Source observation (provenance only): " + json.dumps(record, ensure_ascii=True) + "\n"
              if record and include_header else "")
    content = header + visible + ("\n[Excerpt truncated; only the visible excerpt is available]" if shortened else "")
    return message.model_copy(update={"content": content, "additional_kwargs": {
        **message.additional_kwargs, "source_observation": record, "evidence_visibility": visibility}})
