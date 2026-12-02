"""Live attachment reads against temporary fixtures, with no personal file access."""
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
        with patch.object(memory, "DB_PATH", root / "history.db"):
            memory.init_database()
            folder = root / "project"
            folder.mkdir()
            workbook_path = root / "test.xlsx"
            workbook = Workbook()
            workbook.active.title = "Data"
            workbook.active.append(["Item", "Quantity"])
            workbook.active.append(["Pens", 17])
            workbook.save(workbook_path)
            workbook.close()
            original = workbook_path.read_bytes()
            project_id = memory.register_project("Fixture", "Attachment regression", folder)
            resource = memory.add_project_resources(project_id, [workbook_path])[0]
            project = memory.get_project(project_id)
            policy = Policy(project_read_roots=frozenset([str(folder), str(workbook_path)]))
            model = LocalAgentModel()
            # Stale conversation must not hide a newly registered attachment.
            history = [dict(task="Can you see the spreadsheet?", result="No spreadsheet files were found.",
                            status="answered", verification="unverified")]
            tasks = ["Can you see the test spreadsheet I attached? Inspect its worksheets.",
                     "Read A1:B2 on Data in the attached test.xlsx."]
            for index, task in enumerate(tasks):
                result = run_task(task, model, project=project, policy=policy, capability="general", conversation=history)
                attached = [r for r in result.receipts if r.name.startswith(f"attached_{resource['id']}_")
                            and r.status == "succeeded"]
                if index == 0:
                    passed = any(r.artifact.get("kind") == "workbook_info" for r in attached)
                else:
                    passed = any(cell.get("value") == 17 for r in attached for cell in r.artifact.get("cells", []))
                passed &= workbook_path.read_bytes() == original
                print(json.dumps(dict(task=task, passed=passed, status=result.status,
                    tools=[r.name for r in result.receipts], model_calls=result.model_calls,
                    detail=result.text[:700] if not passed else None)), flush=True)
                if not passed:
                    raise AssertionError("The model did not read the separately scoped attachment")
                history = [dict(task=task, result=result.text, status=result.status, verification=result.verification)]
            print("PASS: attached workbook inspection and cell reads with an empty main folder", flush=True)


if __name__ == "__main__":
    main()
