"""Direct human host actions. Never registered with the model tool registry."""
from uuid import uuid4

from capabilities import Receipt, Effect
from records import TaskResult
from editing import create_review, approve_edit, propose_rollback, reject_edit, edit_status


def perform_edit_action(action, proposal_id, project_id, session_id=None, token=None):
    effect = Effect.FILE_WRITE if action == "approve" else Effect.PROJECT_READ
    try:
        if action == "review":
            review = create_review(proposal_id, project_id, session_id)
            text = review.text
            result = TaskResult("edit_review", "needs_approval", "proposal", text)
            data = dict(proposal_id=proposal_id, state="pending")
        elif action == "approve":
            if not token:
                raise ValueError("Review the proposal and supply its approval token")
            data = approve_edit(proposal_id, token, project_id, session_id)
            ok = data["state"] == "applied"
            workbook_note = (f"{'New worksheet' if data.get('new_worksheet', True) else 'Worksheet'}: {data['worksheet']} | Table: {data['table']} | Cells: {data['cell_range']}\n"
                             if "worksheet" in data else "")
            if data.get("recalculated") is False:
                workbook_note += "Formulas were not calculated by Jarvis. Open the workbook in Excel to recalculate.\n"
            backup_note = ("No existing file was overwritten.\n" if data["operation"] == "create" else
                           "Original bytes retained in the private backup record.\n")
            result = TaskResult("apply_edit", "completed" if ok else "failed", "file_write_evidence" if ok else "unverified",
                f"Proposal {proposal_id}: {data['state']}.\nFile: {data['path']}\n"
                + workbook_note +
                f"Written SHA-256: {data['after_sha256']}\n" + backup_note +
                "Byte verification and supported syntax checks only; no runtime tests were executed.")
        elif action == "rollback":
            rollback_id = propose_rollback(proposal_id, project_id, session_id)
            review = create_review(rollback_id, project_id, session_id)
            text = review.text
            result = TaskResult("edit_review", "needs_approval", "proposal", "Rollback is proposed, not applied.\n\n" + text)
            data = dict(proposal_id=rollback_id, parent_id=proposal_id, state="pending")
        elif action == "reject":
            data = reject_edit(proposal_id, project_id, session_id)
            result = TaskResult("edit_review", "completed", "proposal", f"Proposal {proposal_id} rejected. No file changed.")
        elif action == "status":
            data = edit_status(proposal_id, project_id, session_id)
            result = TaskResult("edit_review", "completed", "edit_record", f"Proposal {proposal_id}: {data['state']}\nFile: {data['path']}")
        else:
            raise ValueError("Unknown edit action")
        if action in {"review", "rollback"}:
            result.reviews = [review]
        result.receipts = [Receipt(str(uuid4()), f"host_edit_{action}", effect.value, "succeeded", result.text,
                                   {"ok": True, **data}, {"proposal_id": proposal_id})]
        return result
    except Exception as exc:
        text = f"Edit action failed: {type(exc).__name__}: {exc}"
        return TaskResult("edit_review", "failed", "unverified", text,
            [Receipt(str(uuid4()), f"host_edit_{action}", effect.value, "failed", text,
                     {"ok": False}, {"proposal_id": proposal_id})])
