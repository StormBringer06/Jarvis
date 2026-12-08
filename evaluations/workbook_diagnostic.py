"""Trace synthetic workbook trials with normal and fixture-controlled allocation."""
import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from evaluations.process_guard import run_worker
SOURCES = ("delegation.py", "local_model.py", "coordinator.py", "memory.py", "workbook_changes.py",
    "capabilities.py", "editing.py", "proposal_review.py", "recovery.py", "evaluations/suite.py")


def allocation():
    return dict(goals=[dict(id="change", description="Set Data!B2 in book.xlsx to numeric 17 with 0.00 format; preserve other cells/sheets",
        kind="proposal", path="book.xlsx", requires_sources=False, minimum_sources=0, freshness="any", required_facts=[])],
        tasks=[dict(id="workbook", objective="Update Data!B2 in book.xlsx to numeric 17 with number format 0.00; preserve everything else",
            kind="tool", specialist="operate", tool="propose_workbook_changes",
            tools=["inspect_workbook", "read_workbook_range", "propose_workbook_changes"], depends_on=[], goal_ids=["change"])], clarification="")


def worker(args):
    # Invoked as a script so the selected runtime owns all package imports.
    sys.path.insert(0, str(args.runtime_root))
    from unittest.mock import patch
    from openpyxl import load_workbook
    from capabilities import Budget
    from delegation import Delegation
    from evaluations.suite import run_case
    original_failure, original_plan = Delegation.record_failure, Delegation.plan
    used = False
    def diagnostic(**event):
        print(json.dumps(dict(kind="diagnostic", **event), default=str), flush=True)
    def traced(original):
        def call(self, stage, *values, **options):
            diagnostic(stage=stage, phase="begin", tool=options.get("selected_tool"))
            try:
                result = original(self, stage, *values, **options)
                diagnostic(stage=stage, phase="returned", tool=options.get("selected_tool"), result=result)
                return result
            except Exception as error:
                diagnostic(stage=stage, phase="error", error_type=type(error).__name__, message=str(error)[:500])
                raise
        return call
    def failure(self, node, error):
        diagnostic(stage="host_rejection", code=error.code, message=str(error)[:500],
            tool=node.get("active_tool", node["tool"]), scope=node["tools"], goals=self.required(node))
        return original_failure(self, node, error)
    def plan(self, *values, **options):
        nonlocal used
        if not used:
            used = True
            return allocation()
        return original_plan(self, *values, **options)
    def accepted(self, proposal, allowed):
        return proposal["goals"], proposal["clarification"], False
    fixtures = []
    def configure(fixture):
        fixtures.append(fixture)
        fixture.turn_options = lambda: dict(capability="delegated", budget=Budget(max_models=args.budget))
    with tempfile.TemporaryDirectory(prefix="jarvis-workbook-diagnostic-") as directory:
        with ExitStack() as stack:
            stack.enter_context(patch.object(Delegation, "call", traced(Delegation.call)))
            stack.enter_context(patch.object(Delegation, "record_failure", failure))
            if (args.runtime_root / "proposal_review.py").is_file():
                from proposal_review import ProposalReviewer
                stack.enter_context(patch.object(ProposalReviewer, "call", traced(ProposalReviewer.call)))
            if args.mode == "controlled":
                if hasattr(Delegation, "extract_goals"):
                    stack.enter_context(patch.object(Delegation, "extract_goals", return_value=(allocation()["goals"], "", False)))
                with patch.object(Delegation, "plan", plan), patch.object(Delegation, "check_goals", accepted):
                    result = run_case("spreadsheet_edit", "non_reasoning", args.repetition, args.seed, Path(directory), configure_fixture=configure)
            else:
                result = run_case("spreadsheet_edit", "non_reasoning", args.repetition, args.seed, Path(directory), configure_fixture=configure)
        workbook = load_workbook(fixtures[0].alpha / "book.xlsx")
        try:
            cell = workbook["Data"]["B2"]
            result["observed_cell"] = dict(value=cell.value, data_type=cell.data_type, number_format=cell.number_format)
        finally:
            workbook.close()
    print(json.dumps(dict(kind="result", result=result), default=str), flush=True)


def events(raw):
    result = []
    for line in (raw or b"").decode("utf-8", errors="replace").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            result.append(event)
    return result


def run(args):
    import ollama
    installed = next(model for model in ollama.list().models if model.model == "qwen3:4b")
    roots = [("current", ROOT)] if not args.reference_root else [("previous", args.reference_root), ("current", ROOT)]
    report = dict(started_at=datetime.now(timezone.utc).isoformat(), model=dict(name=installed.model, digest=installed.digest),
        budget=args.budget, deadline_seconds=args.timeout, seed=args.seed, repetitions=args.repetitions,
        controlled_method="Injected accepted outcomes and one scoped worker; planning/checking generation excluded from its call count",
        diagnostic_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        source_sha256={label: {name: sha256((root / name).read_bytes()).hexdigest() if (root / name).is_file() else None
            for name in SOURCES} for label, root in roots}, trials=[])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    def save():
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    save()
    for repetition in range(args.repetitions):
        for mode in args.modes:
            for label, root in roots if repetition % 2 == 0 else list(reversed(roots)):
                print(json.dumps(dict(stage="started", version=label, mode=mode, repetition=repetition)), flush=True)
                command = [sys.executable, str(Path(__file__).resolve()), "--worker", "--runtime-root", str(root),
                    "--mode", mode, "--repetition", str(repetition), "--seed", str(args.seed), "--budget", str(args.budget)]
                started = time.monotonic()
                try:
                    completed = run_worker(command, cwd=root, timeout=args.timeout,
                        env={**os.environ, "PYTHONHASHSEED": str(args.seed)})
                    records = events(completed.stdout)
                    result = next((event["result"] for event in reversed(records) if event.get("kind") == "result"), None)
                    if completed.returncode or result is None:
                        result = dict(outcome="harness_error")
                except subprocess.TimeoutExpired as error:
                    records = events(error.output)
                    result = dict(outcome="timed_out", model_calls=None, tool_calls=None)
                trial = dict(version=label, mode=mode, repetition=repetition, elapsed_seconds=round(time.monotonic()-started, 3),
                    result=result, trace=[event for event in records if event.get("kind") == "diagnostic"])
                report["trials"].append(trial)
                save()
                print(json.dumps(dict(stage="finished", version=label, mode=mode, outcome=result["outcome"])), flush=True)
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--runtime-root", type=Path, default=ROOT)
    parser.add_argument("--reference-root", type=Path)
    parser.add_argument("--mode", choices=["normal", "controlled"], default="normal")
    parser.add_argument("--modes", nargs="+", choices=["normal", "controlled"], default=["normal", "controlled"])
    parser.add_argument("--repetition", type=int, default=0)
    parser.add_argument("--repetitions", type=int, default=2)
    parser.add_argument("--seed", type=int, default=20261206)
    parser.add_argument("--budget", type=int, default=12)
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--output", type=Path, default=ROOT / "data/evaluations/workbook-diagnostic.json")
    args = parser.parse_args()
    if args.repetitions < 1 or args.budget < 1 or args.timeout <= 0:
        parser.error("Repetitions, budget and deadline must be positive")
    if args.reference_root:
        args.reference_root = args.reference_root.resolve()
        if args.reference_root == ROOT or not (args.reference_root / "delegation.py").is_file():
            parser.error("Reference root must be a separate Jarvis source snapshot")
    args.runtime_root = args.runtime_root.resolve()
    worker(args) if args.worker else run(args)


if __name__ == "__main__":
    main()
