"""Render aggregate synthetic-evaluation results without prompts or model text."""
import argparse
from pathlib import Path
import json
import statistics


def render(report):
    profiles = report["configuration"]["profiles"]
    results = report["results"]
    layout_note = ("This run uses opaque sample directories so case/profile labels do not appear in project metadata. "
        "Absolute fixture paths and observation IDs can still differ between isolated runs."
        if report["configuration"].get("fixture_layout") == "opaque_sequence" else
        "This run used case/profile-labelled fixture directories, a possible prompt confound. "
        "Future runs use opaque sample directories to avoid those labels appearing in project metadata.")
    lines = ["# Local model evaluation results", "",
        f"Model: `{report['model']['name']}`; digest `{report['model']['digest']}`.", "",
        f"Fixture seed: `{report['seed']}`. Base revision: `{report['git_revision']}`. "
        f"Worktree changes present during the run: `{report['dirty_worktree']}`.", "",
        "Cases use temporary projects/files and simulated permission decisions. "
        "No personal registry, workspace, external web service or paid API is used.", "",
        "| Profile | Passed / runs | Deadline overruns | Harness errors | Median case seconds | Generation exhaustions | Schema-valid arguments |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for row in report["summary"]:
        lines.append(f"| {row['profile']} | {row['passed']} / {row['cases']} | {row['timed_out']} | "
            f"{row['harness_errors']} | {row['median_elapsed_seconds']:.1f} | {row['generation_exhaustions']} | "
            f"{row['valid_arguments']} / {row['checked_arguments']} |")
    lines += ["", "| Case | " + " | ".join(profiles) + " |", "| --- | " + " | ".join("---" for _ in profiles) + " |"]
    for case in dict.fromkeys(r["case"] for r in results):
        values = []
        for profile in profiles:
            group = [r for r in results if r["case"] == case and r["profile"] == profile]
            if not group:
                values.append("Not run")
                continue
            passed = sum(r["outcome"] == "passed" for r in group)
            median = statistics.median(r["elapsed_seconds"] for r in group)
            timeouts = sum(r["outcome"] == "timed_out" for r in group)
            values.append(f"{passed}/{len(group)}; {median:.1f}s" + (f"; {timeouts} deadline" if timeouts else ""))
        lines.append(f"| {case} | " + " | ".join(values) + " |")
    lines += ["", "These are mechanical fixture checks, not a general correctness certificate. "
        "Knowledge/writing checks cover only the specified facts and format. Tool-choice checks "
        "describe expected roles; other legitimate routes can exist. JSON-schema validity does "
        "not prove that a filename, range or proposed value satisfies the request.", "",
        "Deadline overruns have unknown final counters and answer quality. They are counted "
        "separately from completed failures. Median elapsed time includes the deadline value "
        "for those censored runs; generation/argument totals cover completed runs only.", "",
        "Profiles run serially with counterbalanced order on alternate repetitions. Seeded "
        "fixtures are paired across profiles; request wording varies between repetitions. "
        "Temperature is zero, but repeated local inference is not assumed to be deterministic. "
        "This measures the current machine and model, not universal performance.", "",
        layout_note, "",
        "The automatic profile retains the existing 2,048-token reasoning attempt and optional "
        "non-reasoning retry; non-reasoning action selection allows up to 4,096 generated tokens. "
        "Both profiles keep the same six-model-call and twenty-tool task limits.", "",
        "The source hashes in the JSON report identify the runtime and harness used, including "
        "uncommitted changes. Permission grants and exact review tokens are never copied into this summary.", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    text = render(json.loads(args.report.read_text(encoding="utf-8")))
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    main()
