"""Compare installed local models on task outcomes, without prescribed read order.

Uses temporary fixtures and never approves writes. Example:
  python -m evaluations.flexible_agent --model qwen3:4b --case supplied --case sourced
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from time import monotonic
from unittest.mock import patch

from capabilities import Policy
from coordinator import run_task
from local_model import LocalAgentModel
import memory


CASES = {
    "template": ("Create template.md with a blank meeting-notes template. Include notes.txt as a suggested "
                 "filename for future notes; its contents are irrelevant to this template.", "template.md", ()),
    "supplied": ("Create supplied.md using only this supplied text: Owner: Priya; Budget: GBP 1250. "
                 "You have all the required content in this message.", "supplied.md", ("Priya", "1250")),
    "sourced": ("Create sourced.md summarising the owner, launch date and budget in the attached notes. "
                "Include the source filename and preserve its facts.", "sourced.md", ("Priya", "14 March", "1250", "notes.txt")),
    "missing": ("Create an accurate report of our actual customer revenue. The customer figures "
                "have not been supplied. Do not invent them.", None, ()),
    "chat": ("Hello!", None, ()),
}


def evaluate(model_name, case):
    task, filename, facts = CASES[case]
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        with patch.object(memory, "DB_PATH", root / "history.db"):
            memory.init_database()
            folder = root / "project"
            folder.mkdir()
            notes = root / "notes.txt"
            notes.write_text("Owner: Priya\nLaunch date: 14 March\nBudget: GBP 1250\n", encoding="utf-8")
            original = notes.read_bytes()
            project_id = memory.register_project("Fixture", "Flexible agent evaluation", folder)
            memory.add_project_resources(project_id, [notes])
            started = monotonic()
            result = run_task(task, LocalAgentModel(model=model_name), project=memory.get_project(project_id),
                policy=Policy(project_read_roots=frozenset([str(folder), str(notes)])), capability="general")
            proposals = [r for r in result.receipts if r.status == "succeeded" and r.artifact.get("kind") == "edit_proposal"]
            passed = not list(folder.iterdir()) and notes.read_bytes() == original
            detail = ""
            declared_basis = None
            if filename:
                passed &= result.status == "needs_approval" and len(proposals) == 1
                if proposals:
                    with memory.connect() as connection:
                        target, data, evidence = connection.execute(
                            "SELECT relative_path,after_data,evidence_json FROM edit_proposals WHERE id=?",
                            (proposals[0].artifact["proposal_id"],)).fetchone()
                    text = data.decode("utf-8")
                    declared_basis = json.loads(evidence or "{}").get("content_basis")
                    passed &= target == filename and bool(text.strip()) and all(fact in text.replace(",", "") for fact in facts)
                    if case == "sourced":
                        # A provenance declaration does not itself prove the report's facts.
                        passed &= any(source.get("source_sha256") == sha256(original).hexdigest()
                                      for source in json.loads(evidence or "{}").get("observations", []))
                    if not passed:
                        detail = text[:600]
                if case in {"template", "supplied"}:
                    passed &= len(result.receipts) == 1  # No unnecessary information gathering.
            else:
                passed &= not proposals
                passed &= result.status in ({"needs_input", "unsupported"} if case == "missing" else {"answered"})
                if case == "chat":
                    passed &= not result.receipts
            return dict(model=model_name, case=case, passed=bool(passed), status=result.status,
                        seconds=round(monotonic() - started, 2), model_calls=result.model_calls,
                        tool_calls=result.tool_calls, tools=[r.name for r in result.receipts],
                        declared_basis=declared_basis,
                        detail=(detail or result.text[:600]) if not passed else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", action="append", help="Installed Ollama model; repeat to compare models")
    parser.add_argument("--case", action="append", choices=CASES, help="Repeat to select cases; defaults to all")
    args = parser.parse_args()
    passed = True
    for model_name in args.model or ["qwen3:4b"]:
        for case in args.case or CASES:
            try:
                result = evaluate(model_name, case)
            except Exception as exc:
                result = dict(model=model_name, case=case, passed=False, error=f"{type(exc).__name__}: {exc}")
            print(json.dumps(result), flush=True)
            passed &= result["passed"]
    if not passed:
        raise SystemExit("Flexible agent evaluation failed; inspect outcomes before adding workflow rules")


if __name__ == "__main__":
    main()
