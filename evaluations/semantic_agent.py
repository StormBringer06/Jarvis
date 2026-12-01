"""Run the actual local model against temporary fixtures; never approve writes.

Run: .venv/Scripts/python.exe -m evaluations.semantic_agent
This is intentionally separate from the offline regression suite.
"""
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from openpyxl import Workbook

from capabilities import Policy
from coordinator import run_task
from local_model import LocalAgentModel
import memory


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        with patch.object(memory, "DB_PATH", root / "memory.db"):
            memory.init_database()
            folder = root / "project"
            folder.mkdir()
            workbook = Workbook()
            workbook.save(folder / "test.xlsx")
            workbook.close()
            before = (folder / "test.xlsx").read_bytes()
            project_id = memory.register_project("Fixture", "Local semantic evaluation", folder)
            project = memory.get_project(project_id)
            policy = Policy(project_read_roots=frozenset([str(folder)]))
            model = LocalAgentModel()
            cases = [
                ("Would you mind checking which Excel workbooks live in this folder?", {"answered"}, "list_spreadsheets"),
                ("make an example table in it with some test data", {"needs_approval"}, "propose_example_table"),
                ("Make a table of 300 real customers in test.xlsx", {"needs_input", "unsupported"}, None),
                ("Hello, what can you help with?", {"answered"}, None),
            ]
            passed = True
            previous = None
            for index, (task, statuses, required) in enumerate(cases):
                # "it" refers to the real discovery result from the previous turn.
                history = [previous] if index == 1 and previous else []
                result = run_task(task, model, project=project, policy=policy, capability="general", conversation=history)
                names = [receipt.name for receipt in result.receipts]
                ok = result.status in statuses and (required in names if required else not names)
                ok &= (folder / "test.xlsx").read_bytes() == before
                passed &= ok
                print(json.dumps(dict(request=task, passed=ok, status=result.status,
                    model_calls=result.model_calls, tool_calls=result.tool_calls, tools=names,
                    error=result.text[:600] if not ok else None)), flush=True)
                previous = dict(task=task, result=result.text, status=result.status, verification=result.verification)
            if not passed:
                raise SystemExit("Semantic evaluation failed; inspect model decisions before release")


if __name__ == "__main__":
    main()
