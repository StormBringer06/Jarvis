"""Live local-model workbook conversation using temporary data and simulated approvals."""
from dataclasses import asdict
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from capabilities import Policy
from coordinator import run_task
from editing import create_review, reject_edit, approve_edit, propose_rollback
from local_model import LocalAgentModel
import memory


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        with patch.object(memory, "DB_PATH", root / "store.db"):
            memory.init_database()
            folder = root / "project"
            folder.mkdir()
            path = folder / "book.xlsx"
            workbook = Workbook()
            workbook.active.title = "Data"
            workbook.create_sheet("Notes")["A1"] = "Keep this note"
            workbook.save(path)
            workbook.close()
            original = path.read_bytes()
            project_id = memory.register_project("Fixture", "Workbook conversation evaluation", folder)
            policy = Policy(project_read_roots=frozenset([str(folder)]))
            project = memory.get_project(project_id)
            model = LocalAgentModel()
            request = ('In book.xlsx on the Data sheet, create a native Excel table named Sales in A1:D3. '
                'Use headers Product, Quantity, Price, Total. The rows are Pens, 3, 2.5, blank and Paper, 4, 1.25, blank. '
                'Put =B2*C2 in D2 and =B3*C3 in D3. Make A1:D1 bold and format C2:D3 as £#,##0.00. '
                'Preserve the Notes sheet.')

            reviews = {}

            def propose(task, history=()):
                result = run_task(task, model, project=project, policy=policy, capability="general", conversation=history, session_id="evaluation")
                print(json.dumps(dict(request=task, status=result.status, tools=[r.name for r in result.receipts],
                    model_calls=result.model_calls, diagnostics=[asdict(event) for event in result.diagnostics], detail=result.text[:400] if result.status != "needs_approval" else None,
                    failed_arguments=[r.arguments for r in result.receipts if r.status == "failed"])), flush=True)
                if result.status != "needs_approval":
                    raise AssertionError("The local model did not prepare the requested workbook proposal")
                review = result.reviews[0]
                reviews[review.proposal_id] = review
                return review.proposal_id

            def approve(proposal):
                review = reviews.pop(proposal, None) or create_review(proposal, project_id, "evaluation")
                token = review.token
                approve_edit(proposal, token, project_id, "evaluation")

            denied = propose(request)
            reject_edit(denied, project_id, "evaluation")
            assert path.read_bytes() == original
            proposal = propose(request, [dict(task=request, result="The proposal was declined. No workbook changed.", status="completed", verification="proposal")])
            approve(proposal)
            applied = path.read_bytes()
            workbook = load_workbook(path)
            assert workbook["Data"]["A2"].value == "Pens"
            assert workbook["Data"]["B2"].value == 3
            assert workbook["Data"]["D2"].value == "=B2*C2"
            assert workbook["Data"]["A1"].font.bold
            assert workbook["Data"]["C2"].number_format == "£#,##0.00"
            assert workbook["Data"].tables["Sales"].ref == "A1:D3"
            assert workbook["Notes"]["A1"].value == "Keep this note"
            workbook.close()
            update = propose('In book.xlsx on Data, change B2 to 11 and format B2 as 0.00. Preserve the existing table and other cells.')
            approve(update)
            workbook = load_workbook(path)
            assert workbook["Data"]["B2"].value == 11
            assert workbook["Data"]["B2"].number_format == "0.00"
            assert workbook["Data"]["D2"].value == "=B2*C2"
            workbook.close()
            approve(propose_rollback(update, project_id, "evaluation"))
            assert path.read_bytes() == applied
            approve(propose_rollback(proposal, project_id, "evaluation"))
            assert path.read_bytes() == original
            print("PASS: semantic selection, rejection, approval, formulas, formatting, follow-up edit and exact rollback", flush=True)


if __name__ == "__main__":
    main()
