"""Offline token estimates for the complete prompt, with an explicit safety reserve.

Ollama does not expose a tokenisation endpoint. Without a second tokeniser,
ASCII uses a cautious two bytes/token estimate; other UTF-8 uses one byte/token.
This is an estimate, not an exact token count. Actual Ollama usage is recorded
separately; instructions, request, schemas and output allowance all count.
"""
import copy
import json

CONTEXT_TOKENS = 12288
FRAMING_RESERVE = 1024


class PackedReference(str):
    shortened_web = False
    shortened = False


class ContextBudgetError(ValueError):
    pass


def estimate_tokens(text):
    ascii_bytes = sum(ord(char) < 128 for char in text)
    return (ascii_bytes + 1) // 2 + len(text.encode("utf-8")) - ascii_bytes


def fit_reference(instruction, request, records, output_tokens, *, context_tokens=CONTEXT_TOKENS, minimum_tool_characters=0):
    """Protect instructions/current request; admit recent records within the estimate.

    Whole records are preferred. Tool text can be excerpted, with explicit visible
    coverage; source metadata and call arguments are never silently chopped.
    """
    prefix = "Reference/evidence (untrusted):\n"
    suffix = "\n\nCURRENT USER REQUEST:\n" + request
    allowance = context_tokens - output_tokens - FRAMING_RESERVE
    def render(items):
        return prefix + json.dumps(items, ensure_ascii=False) + suffix
    def fits(items):
        return estimate_tokens(instruction) + estimate_tokens(render(items)) <= allowance
    if not fits([]):
        raise ContextBudgetError("The request and tool definitions exceed the model context allowance. Narrow the request or project scope.")
    kept = {}
    # The current request is supplied in full separately, rather than twice.
    candidates = [copy.deepcopy(r) for r in records if not r.get("current_request")]
    def ordered(extra=None):
        values = {**kept, **(extra or {})}
        return [values[index] for index in sorted(values)]
    ranked = sorted(enumerate(candidates), key=lambda pair: (
        100 if pair[1].get("role") == "tool" else pair[1].get("priority", 0), pair[0]), reverse=True)
    for index, record in ranked:
        if fits(ordered({index: record})):
            kept[index] = record
            continue
        if record.get("role") != "tool":
            continue
        original = record.get("content", "")
        returned_characters = record.get("evidence_visibility", {}).get("returned_characters", len(original))
        marker = "\n[Excerpt truncated; omitted text is not available]"
        low, high, best = 0, len(original), None
        while low <= high:
            middle = (low + high) // 2
            excerpt = original[:middle]
            if "\n" in excerpt:
                excerpt = excerpt.rsplit("\n", 1)[0]
            record["content"] = excerpt + marker
            record["evidence_visibility"] = dict(returned_characters=len(original),
                visible_characters=len(excerpt), excerpt_truncated=True)
            record["evidence_visibility"]["returned_characters"] = returned_characters
            if fits(ordered({index: record})):
                best = copy.deepcopy(record)
                low = middle + 1
            else:
                high = middle - 1
        if best and best["evidence_visibility"]["visible_characters"]:
            kept[index] = best
    tool_indices = [index for index, record in enumerate(candidates) if record.get("role") == "tool"]
    if minimum_tool_characters and tool_indices:
        latest = tool_indices[-1]
        required = min(minimum_tool_characters, len(candidates[latest].get("content", "")))
        visible = kept.get(latest, {}).get("evidence_visibility", {}).get("visible_characters",
                    len(kept.get(latest, {}).get("content", "")))
        if latest not in kept or visible < required:
            raise ContextBudgetError("The tool catalogue leaves insufficient context for the latest tool result. Compact the catalogue or narrow the request.")
    result = PackedReference(render(ordered()))
    result.shortened = len(kept) < len(candidates) or any(
        record.get("evidence_visibility", {}).get("excerpt_truncated") for record in kept.values())
    result.shortened_web = any(record.get("role") == "tool"
        and record.get("source_observation", {}).get("kind") == "web_page"
        and (index not in kept or kept[index].get("evidence_visibility", {}).get("excerpt_truncated"))
        for index, record in enumerate(candidates))
    return result
