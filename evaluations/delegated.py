"""Compare adaptive task trees with the existing agent at matched call budgets."""
import argparse
from evaluations.process_guard import run_worker
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from capabilities import Budget
from local_model import LocalAgentModel
from evaluations.suite import ROOT, CASES, emit, parse_events, run_case
from evaluations.reliability import aggregate


PROFILES = {
    "baseline_6": ("general", False, 6), "planned_6": ("delegated", True, 6),
    "baseline_12": ("general", False, 12), "planned_12": ("delegated", True, 12),
    "adaptive_12": ("general", True, 12),
    "auto_32": ("auto", True, 32),
    "instant_6": ("instant", True, 6),
    "delegate_32": ("delegate", True, 32),
}


def worker(args):
    capability, enabled, limit = PROFILES[args.worker_profile]
    model = LocalAgentModel(delegation_enabled=enabled)
    def configure(fixture):
        if capability in {"auto", "instant", "delegate"}:
            fixture.turn_options = lambda: dict(effort=capability, budget=Budget(
                max_models=6, max_delegated_models=limit))
        else:
            fixture.turn_options = lambda: dict(capability=capability, budget=Budget(max_models=limit))
    result = run_case(args.worker, "non_reasoning", args.repetition, args.seed, args.fixture_root,
        model=model, configure_fixture=configure)
    result["profile"] = args.worker_profile
    emit("result", result=result)


def run(args):
    import ollama
    installed = next((model for model in ollama.list().models if model.model == "qwen3:4b"), None)
    if installed is None:
        raise SystemExit("qwen3:4b is not installed; no model was downloaded")
    sources = ("delegation.py", "local_model.py", "coordinator.py", "capabilities.py", "records.py", "memory.py",
        "editing.py", "edit_tools.py", "workbook_changes.py", "proposal_review.py", "recovery.py", "evaluations/delegated.py", "evaluations/suite.py", "evaluations/process_guard.py")
    report = dict(started_at=datetime.now(timezone.utc).isoformat(), seed=args.seed,
        model=dict(name=installed.model, digest=installed.digest),
        git_revision=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        source_sha256={name: sha256((ROOT / name).read_bytes()).hexdigest() for name in sources},
        reference_sha256={name: sha256((args.reference_root / name).read_bytes()).hexdigest()
            if (args.reference_root / name).is_file() else None for name in sources}
            if args.reference_root else None,
        configuration=dict(profiles=args.profiles, cases=args.cases, repetitions=args.repetitions,
            timeout_seconds=args.timeout, context_tokens=12288, output_tokens=4096, max_tools=20,
            model_limits={name: PROFILES[name][2] for name in args.profiles},
            direct_model_limits={name: 6 if PROFILES[name][0] in {"auto", "instant", "delegate"}
                else PROFILES[name][2] for name in args.profiles},
            history_turns=0, manual_shortlist=[], fixture_layout="opaque_sequence", python_hash_seed=args.seed), results=[])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists():
        raise SystemExit("Evaluation output already exists; choose a new path")
    def save():
        report["summary"] = aggregate(report["results"])
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    save()
    with tempfile.TemporaryDirectory(prefix="jarvis-delegated-") as directory:
        for repetition in range(args.repetitions):
            for case in args.cases:
                variants = [(profile, profile, ROOT) for profile in args.profiles]
                if args.reference_root:
                    variants = [(f"{version}/{profile}", profile, root) for profile in args.profiles
                        for version, root in (("previous", args.reference_root), ("current", ROOT))]
                for label, profile, root in variants if repetition % 2 == 0 else list(reversed(variants)):
                    emit("progress", case=case, profile=label, repetition=repetition, stage="started")
                    command = [sys.executable, "-m", "evaluations.delegated", "--worker", case,
                        "--worker-profile", profile, "--repetition", str(repetition), "--seed", str(args.seed),
                        "--fixture-root", str(Path(directory) / f"sample-{len(report['results']):04d}")]
                    started = time.monotonic()
                    try:
                        completed = run_worker(command, cwd=root, timeout=args.timeout,
                            env={**os.environ, "PYTHONHASHSEED": str(args.seed)})
                        events = parse_events(completed.stdout)
                        result = next((event["result"] for event in reversed(events) if event["kind"] == "result"), None)
                        if completed.returncode or result is None:
                            result = dict(outcome="harness_error", elapsed_seconds=round(time.monotonic() - started, 3))
                    except subprocess.TimeoutExpired as exc:
                        events = parse_events(exc.output)
                        result = dict(outcome="timed_out", elapsed_seconds=round(time.monotonic() - started, 3),
                            model_calls=None, tool_calls=None, last_stage=next((event["stage"] for event in reversed(events)
                                if event["kind"] == "progress"), None))
                    result.update(case=case, profile=label, repetition=repetition)
                    result.setdefault("argument_checks", [event["record"] for event in events if event["kind"] == "argument_check"])
                    report["results"].append(result)
                    save()
                    emit("result", case=case, profile=label, repetition=repetition, outcome=result["outcome"])
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    save()
    print(json.dumps(report["summary"], indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profiles", nargs="+", choices=PROFILES, default=["baseline_6", "planned_6"])
    parser.add_argument("--cases", nargs="+", choices=CASES, default=["report_creation", "report_supplied"])
    parser.add_argument("--repetitions", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--seed", type=int, default=20261206)
    parser.add_argument("--output", type=Path, default=ROOT / "data/evaluations/delegated.json")
    parser.add_argument("--reference-root", type=Path, help="Read-only source snapshot for paired previous/current trials")
    parser.add_argument("--worker", choices=CASES)
    parser.add_argument("--worker-profile", choices=PROFILES)
    parser.add_argument("--repetition", type=int, default=0)
    parser.add_argument("--fixture-root", type=Path)
    args = parser.parse_args()
    if args.repetitions < 1 or args.timeout <= 0:
        parser.error("Repetitions and deadline must be positive")
    if args.reference_root:
        args.reference_root = args.reference_root.resolve()
        if args.reference_root == ROOT or not (args.reference_root / "evaluations/delegated.py").is_file():
            parser.error("Reference root must be a separate Jarvis source snapshot")
    if args.worker:
        if args.worker_profile is None or args.fixture_root is None:
            parser.error("Workers require a profile and fixture root")
        worker(args)
    else:
        run(args)


if __name__ == "__main__":
    main()
