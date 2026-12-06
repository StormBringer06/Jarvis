"""Export aggregate reliability measurements without prompts or model payloads."""
import argparse
from pathlib import Path

import json


def render(report):
    config = report["configuration"]
    lines = ["# Local orchestration comparison", "",
        f"Model: `{report['model']['name']}`; digest `{report['model']['digest']}`.", "",
        f"Seed: `{report['seed']}`. Base revision: `{report['git_revision']}`.", "",
        "Temporary project fixtures use simulated permission decisions and separate exact-write approval. "
        "No personal files, external service or paid API is used. Runtime defaults are unchanged.", "",
        "| Profile | Passed / runs | Deadlines | Estimated native overflow | Median seconds |",
        "| --- | ---: | ---: | ---: | ---: |"]
    allowance = config["context_tokens"] - config["output_tokens"] - 1024
    for row in report["summary"]:
        group = [result for result in report["results"] if result["profile"] == row["profile"]]
        overflow = sum(any(item.get("stage") == "native_preflight" and
            item.get("estimated_catalogue_tokens", 0) + item.get("estimated_instruction_tokens", 0) > allowance
            for item in result.get("input_measurements", [])) for result in group)
        lines.append(f"| {row['profile']} | {row['passed']}/{row['cases']} | {row['timed_out']} | "
                     f"{overflow} | {row['median_seconds']:.1f} |")
    profiles = config["profiles"]
    lines += ["", "| Case | " + " | ".join(profiles) + " |",
              "| --- | " + " | ".join("---" for _ in profiles) + " |"]
    for case in config["cases"]:
        values = []
        for profile in profiles:
            group = [result for result in report["results"] if result["case"] == case and result["profile"] == profile]
            values.append(f"{sum(result['outcome'] == 'passed' for result in group)}/{len(group)}")
        lines.append(f"| {case} | " + " | ".join(values) + " |")
    lines += ["", "`full`/`reduced` describe the catalogue; the final `full`/`short` describes conversation history. "
        "The manually reduced catalogue is an experimental upper bound, identical for all requests; "
        "it is not a production routing policy. Short history omits human/assistant ledger entries, "
        "including selected-call bookkeeping, while preserving scope, retained-source inventory, "
        "the current request and actual tool results. It tests a compression configuration, not token count alone.", "",
        "Native profiles request tool calls with arguments in one generation, with reasoning disabled. "
        "Split profiles retain separate action and argument calls; composition reasoning remains enabled "
        "unless the profile contains `direct`. Both use the same evidence-ledger representation, "
        "coordinator, tool schemas, validation, permissions and six-call task budget. "
        "Native and split prompts differ, so these compare adapter configurations, not protocol alone.", "",
        "Estimated native catalogue overflow stops before inference. It is a context-feasibility failure "
        "under the host's conservative estimator, not a measured server-context limit or evidence of an incorrect model answer. Deadline observations are censored and final counters "
        "are unknown. A fast incomplete task is a failure. Temperature zero does not establish determinism. "
        "Small fixture counts do not establish broad intelligence or factual reliability.", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.write_text(render(json.loads(args.report.read_text(encoding="utf-8"))), encoding="utf-8")


if __name__ == "__main__":
    main()
