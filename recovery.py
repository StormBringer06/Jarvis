"""Host failure categories and bounded attempt context, without intent matching."""
import json


CATEGORIES = {
    "invalid_arguments": "invalid_arguments", "missing_arguments": "invalid_arguments",
    "path_mismatch": "invalid_arguments", "invalid_source_ids": "invalid_arguments",
    "not_found": "missing_information", "missing_sources": "missing_information",
    "missing_fact": "missing_information", "worker_blocked": "missing_information",
    "missing_tool": "allocation", "incompatible_goal_kind": "allocation", "no_progress": "allocation",
    "blocked_dependency": "missing_information", "invalid_schema": "invalid_model_output",
    "invalid_json": "invalid_model_output", "unsupported_fact": "requirement_mismatch",
    "omitted_fact": "requirement_mismatch", "missing_answer_evidence": "requirement_mismatch",
    "missing_fact_sources": "requirement_mismatch", "requirement_mismatch": "requirement_mismatch",
    "access_denied": "access_denied", "budget_exhausted": "budget_exhausted", "cancelled": "cancelled",
}


def category(code):
    return CATEGORIES.get(code, code if code in CATEGORIES.values() else "tool_failure")


def bounded(value, limit=5000):
    """Keep small typed arguments intact; mark large payloads as incomplete."""
    raw = json.dumps(value, ensure_ascii=False, default=str)
    if len(raw) <= limit:
        return dict(value=value, complete=True)
    return dict(excerpt=raw[:limit], complete=False, total_characters=len(raw))
