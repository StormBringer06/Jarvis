"""Probe native tool-call emission only; never execute a returned tool call."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import time

from jsonschema import Draft202012Validator
from langchain_core.utils.function_calling import convert_to_openai_tool
import ollama

from edit_tools import create_edit_tools
from evaluations.suite import ROOT
from project_tools import create_project_tools


def classify(response, definitions, elapsed):
    schemas = {item["function"]["name"]: item["function"]["parameters"] for item in definitions}
    calls = response.message.tool_calls or []
    return dict(elapsed_seconds=round(elapsed, 3), done_reason=response.done_reason,
        input_tokens=response.prompt_eval_count, output_tokens=response.eval_count,
        content_characters=len(response.message.content or ""),
        thinking_characters=len(response.message.thinking or ""),
        calls=[dict(name=call.function.name if call.function.name in schemas else "unregistered", registered=call.function.name in schemas,
            arguments_valid=call.function.name in schemas and Draft202012Validator(schemas[call.function.name]).is_valid(call.function.arguments),
            requested_path=call.function.arguments.get("relative_path") == "notes.txt") for call in calls],
        passed=response.done_reason == "stop" and len(calls) == 1
            and calls[0].function.name == "read_project_file"
            and Draft202012Validator(schemas["read_project_file"]).is_valid(calls[0].function.arguments)
            and calls[0].function.arguments.get("relative_path") == "notes.txt")


def run(args):
    # Creating these tool definitions performs no source IO and no registry write.
    readers = create_project_tools(str(ROOT))
    read = next(tool for tool in readers if tool.name == "read_project_file")
    listing = next(tool for tool in readers if tool.name == "list_project_files")
    proposal = create_edit_tools(0)[1]
    client = ollama.Client(timeout=60)
    installed = next((model for model in client.list().models if model.model == "qwen3:4b"), None)
    if installed is None:
        raise SystemExit("qwen3:4b is not installed; no model was downloaded")
    report = dict(started_at=datetime.now(timezone.utc).isoformat(), model=dict(name=installed.model, digest=installed.digest),
        configuration=dict(context_tokens=12288, output_tokens=512, reasoning=False, executes_tools=False), results=[])
    for repetition in range(args.repetitions):
        for tools in ([read], [read, listing, proposal]):
            definitions = [convert_to_openai_tool(tool) for tool in tools]
            started = time.monotonic()
            try:
                response = client.chat(model="qwen3:4b", messages=[dict(role="system", content=
                    "Use the provided tools for file contents. Use relative file paths. Do not invent contents or permissions. "
                    "The host will approve and execute any requested call separately."),
                    dict(role="user", content=("Read notes.txt.", "Tell me what notes.txt contains.")[repetition % 2])],
                    tools=definitions, think=False, stream=False,
                    options=dict(num_ctx=12288, num_predict=512, temperature=0))
                result = classify(response, definitions, time.monotonic() - started)
            except Exception as exc:
                result = dict(passed=False, error_type=type(exc).__name__, elapsed_seconds=round(time.monotonic() - started, 3))
            result.update(repetition=repetition, catalogue_size=len(definitions))
            report["results"].append(result)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            print(json.dumps(result), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repetitions", type=int, default=2)
    parser.add_argument("--output", type=Path, default=ROOT / "data/evaluations/native-probe.json")
    args = parser.parse_args()
    if args.repetitions < 1:
        parser.error("Repetitions must be positive")
    run(args)


if __name__ == "__main__":
    main()
