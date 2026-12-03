"""Bounded model-stage diagnostics. Never retain prompts, replies or reasoning."""
from time import monotonic
from dataclasses import replace
import re
from records import ModelDiagnostic


class ModelCancelled(RuntimeError):
    """Host cancellation, without exposing a partially generated reply."""


class GenerationFailure(ValueError):
    """A generation ended before its structured output could be used."""
    def __init__(self, response):
        super().__init__("Model generation exhausted its allowance")
        self.response_metadata = response.response_metadata
        self.usage_metadata = response.usage_metadata


class ContextChoice(dict):
    """Preserve the decision's mapping API and transport counters separately."""
    def __init__(self, response, **decision):
        super().__init__(decision)
        self.response_metadata = response.response_metadata
        self.usage_metadata = response.usage_metadata


def _tool_name(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,99}", value) else None


def model_step(budget, events, stage, operation, *, selected_tool=None, retry=False):
    """Count an attempt once and record only allowlisted operational metadata."""
    started = monotonic()
    response, error = None, None
    counted = False
    try:
        budget.model_call()
        counted = True
        response = operation()
        return response
    except Exception as exc:
        error = exc
        raise
    finally:
        metadata = getattr(response if error is None else error, "response_metadata", {})
        metadata = metadata if isinstance(metadata, dict) else {}
        usage = getattr(response if error is None else error, "usage_metadata", {})
        usage = usage if isinstance(usage, dict) else {}
        reason = metadata.get("done_reason")
        reason = reason if isinstance(reason, str) and reason in {"stop", "length", "load", "unload"} else None
        calls = getattr(response, "tool_calls", None)
        if isinstance(calls, list) and calls:
            selected_tool = calls[0].get("name")
        outcome = "completed"
        if error is not None:
            outcome = "invalid_output" if isinstance(error, ValueError) else "failed"
            if isinstance(error, ModelCancelled):
                outcome = "cancelled"
            if not counted:
                outcome = "budget_exhausted"
        if reason == "length":
            outcome = "generation_exhausted"
            flags = getattr(response, "additional_kwargs", {})
            if (stage == "action_selection" and isinstance(calls, list) and not calls
                    and not flags.get("retry_without_reasoning") and flags.get("jarvis_stage") != "action_selection"):
                stage = "final_answer"
        elif error is None and isinstance(calls, list):
            if calls:
                outcome = "tool_selected" if stage == "action_selection" else "completed"
            elif not str(getattr(response, "content", "")).strip():
                outcome = "empty_output"
            else:
                if stage == "action_selection":
                    stage = "final_answer"
                outcome = "completed"
        def count(key):
            value = usage.get(key)
            return value if type(value) is int and value >= 0 else None
        context = metadata.get("jarvis_context_budget", {})
        context = context if isinstance(context, dict) else {}
        estimate = context.get("estimated_input_tokens")
        estimate = estimate if type(estimate) is int and estimate >= 0 else None
        events.append(ModelDiagnostic(stage, outcome, _tool_name(selected_tool), reason,
            int((monotonic() - started) * 1000), count("input_tokens"), count("output_tokens"),
            type(error).__name__ if error is not None else None, retry, estimate, context.get("shortened") is True))


def invalid_context(events):
    if events and events[-1].stage == "context_selection" and events[-1].outcome == "completed":
        events[-1] = replace(events[-1], outcome="invalid_output", error_type="ValueError")
