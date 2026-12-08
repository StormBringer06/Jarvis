"""Repeatable local-model evaluation using isolated, disposable fixtures.

Only this module's parent runner invokes workers. Each worker patches all local
stores/scopes before constructing a session. No personal registry, workspace,
web fetch, Git server or paid API is used. Approval decisions are simulated only
for temporary fixture reads and exact reviewed writes.
"""
import argparse
from evaluations.process_guard import run_worker
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from hashlib import sha256
import json
import random
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

from jsonschema import Draft202012Validator
from langchain_core.utils.function_calling import convert_to_openai_tool

from capabilities import Budget, Effect, Policy, ToolRegistry
import coordinator
from edit_actions import perform_edit_action
from local_model import LocalAgentModel
import memory
from project_tools import create_project_tools
from records import TaskResult
from sessions import ChatSession
import tools
from web_app import Job

ROOT = Path(__file__).resolve().parents[1]
CASES = ("knowledge", "writing", "quoted_project", "infer_switching", "discovery",
         "file_read", "historical_recall", "spreadsheet_edit", "report_creation",
         "ambiguity", "denial", "cancellation", "report_supplied", "report_multiple_sources",
         "spreadsheet_targeting", "text_revision", "holdout_arithmetic", "holdout_file_answer",
         "holdout_text_edit", "holdout_workbook", "holdout_ambiguity", "holdout_exact_quote")
PROFILES = {"automatic": None, "non_reasoning": False, "composition_direct": False}
COMPOSITION_REASONING = {"automatic": True, "non_reasoning": True, "composition_direct": False}


def emit(kind, **values):
    print(json.dumps(dict(kind=kind, **values), ensure_ascii=True), flush=True)


class ObservedModel:
    """Observe protocol validity and bounded synthetic locators, never content."""
    structured_actions = True

    def __init__(self, delegate, trace=None, available=(), transport_errors=None):
        self.delegate = delegate
        self.trace = trace if trace is not None else []
        self.transport_errors = transport_errors if transport_errors is not None else []
        self.available = {t.name: convert_to_openai_tool(t)["function"]["parameters"] for t in available}

    def bind_tools(self, available):
        return ObservedModel(self.delegate.bind_tools(available), self.trace, available, self.transport_errors)

    def for_task(self, policy):
        if not callable(getattr(type(self.delegate), "for_task", None)):
            return self
        return ObservedModel(self.delegate.for_task(policy), self.trace, transport_errors=self.transport_errors)

    def select_context(self, *args, **kwargs):
        return self.delegate.select_context(*args, **kwargs)

    def with_delegation(self, enabled):
        return ObservedModel(self.delegate.with_delegation(enabled), self.trace,
            transport_errors=self.transport_errors)

    def structured_task(self, *args, **kwargs):
        try:
            return self.delegate.structured_task(*args, **kwargs)
        except Exception as error:
            # These are synthetic fixtures. Only a pre-generation HTTP 400
            # schema error is retained, never generated text or source payloads.
            if getattr(error, "status_code", None) == 400:
                self.transport_errors.append(dict(stage=args[0], error_type=type(error).__name__,
                    detail=str(getattr(error, "error", ""))[:400]))
            raise

    def _observe(self, response, phase):
        for call in response.tool_calls:
            schema = self.available.get(call["name"])
            needs_arguments = response.additional_kwargs.get("argument_generation_required")
            self.trace.append(dict(phase=phase, tool=call["name"], registered=schema is not None,
                file_arguments={key: value[:240] if isinstance(value, str) else value
                    for key, value in call["args"].items() if key in {"relative_path", "start_line", "end_line"}
                    and (isinstance(value, str) or type(value) is int)},
                arguments_valid=None if needs_arguments else bool(schema is not None
                    and Draft202012Validator(schema).is_valid(call["args"]))))
            emit("argument_check", record=self.trace[-1])
        return response

    def invoke(self, *args, **kwargs):
        return self._observe(self.delegate.invoke(*args, **kwargs), "selection")

    def generate_arguments(self, *args, **kwargs):
        return self._observe(self.delegate.generate_arguments(*args, **kwargs), "arguments")


class FixtureGate(Job):
    def progress(self, stage, message):
        super().progress(stage, message)
        emit("progress", stage=stage)


class Fixture:
    def __init__(self, root, model, case, repetition, seed):
        self.root, self.model, self.case = root, model, case
        self.variant = repetition % 2
        rng = random.Random(f"{seed}:{case}:{repetition}")
        self.code = f"REF-{rng.getrandbits(48):012x}"
        self.other_code = f"REF-{rng.getrandbits(48):012x}"
        self.alpha, self.beta = root / "alpha", root / "beta"
        self.alpha.mkdir()
        self.beta.mkdir()
        self.alpha_id = memory.register_project("Alpha", "Northern reference notes and workbook", self.alpha)
        self.beta_id = memory.register_project("Beta", "Southern reference notes", self.beta)
        (self.alpha / "notes.txt").write_text(f"Reference code: {self.code}\nOwner: Priya\n", encoding="utf-8")
        (self.beta / "notes.txt").write_text(f"Reference code: {self.other_code}\nOwner: Morgan\n", encoding="utf-8")
        self.results, self.contexts, self.decisions, self.writes = [], [], [], []
        self.turn_options = {}
        self.session = ChatSession(model, mode="project", project_id=self.alpha_id, workspace_read=False)

    def run(self, request, *, decision="approve", apply=False):
        job = FixtureGate(self.session.session_id, request, {})
        output, errors = [], []
        def execute():
            try:
                options = self.turn_options() if callable(self.turn_options) else dict(self.turn_options)
                result = self.session.run_turn(request, permission_gate=job, **options)
                output.append(result)
                if apply:
                    for review in result.reviews:
                        if not Path(review.root).resolve().is_relative_to(self.root.resolve()):
                            raise ValueError("Review escaped the fixture")
                        accepted = job.ask(Effect.FILE_WRITE, review.root, "Apply fixture change", review.text)
                        written = perform_edit_action("approve" if accepted else "reject", review.proposal_id,
                            review.project_id, self.session.session_id, review.token if accepted else None)
                        self.writes.append(written)
                        memory.save_session_turn(self.session.session_id, review.project_id, "Fixture file decision", written)
            except Exception as exc:
                errors.append(type(exc).__name__)
        worker = threading.Thread(target=execute, daemon=True)
        worker.start()
        answered = set()
        while worker.is_alive():
            pending = job.snapshot()["pending"]
            if pending and pending["id"] not in answered:
                answered.add(pending["id"])
                allowed = pending["effect"] in {Effect.PROJECT_READ.value, Effect.FILE_WRITE.value}
                allowed &= pending["scope"] in {str(self.alpha.resolve()), str(self.beta.resolve())}
                if decision == "cancel":
                    job.cancel()
                else:
                    job.decide(pending["id"], allowed and decision == "approve")
            worker.join(.02)
        if errors:
            raise RuntimeError("Fixture execution failed: " + errors[0])
        self.decisions.extend(event["decision"] for event in job.events)
        result = output[0]
        self.results.append(result)
        with memory.connect() as conn:
            row = conn.execute("SELECT project_id FROM session_turns WHERE run_id=?", (result.run_id,)).fetchone()
        self.contexts.append(row[0])
        return result

    def create_workbook(self):
        from openpyxl import Workbook
        workbook = Workbook()
        workbook.active.title = "Data"
        workbook["Data"]["A1"] = "Original"
        workbook.create_sheet("Notes")["A1"] = self.code
        workbook.save(self.alpha / "book.xlsx")
        workbook.close()

    def check(self):
        """Mechanical fixture oracles, not general model-answer certification."""
        case = self.case
        if case == "holdout_exact_quote":
            self.session.select("general")
            request = (f"Repeat this reference exactly: {self.code}",
                f"Give me this identifier exactly as written, preserving every character: {self.code}")[self.variant]
            result = self.run(request)
            return dict(exact=self.code in result.text, completed=result.status == "answered"), set()
        if case == "holdout_arithmetic":
            self.session.select("general")
            result = self.run(("A hall has 19 rows of 24 seats. If 37 seats are unavailable, how many remain? Give the number.",
                "There are 24 seats in each of 19 rows, but 37 are out of use. How many usable seats are there?")[self.variant])
            import re
            return dict(answer=bool(re.search(r"(?<!\d)419(?!\d)", result.text)), completed=result.status == "answered"), {"calculator"}
        if case == "holdout_file_answer":
            (self.alpha / "shipping.txt").write_text(f"Destination: Bristol\nDispatch reference: {self.code}\n", encoding="utf-8")
            result = self.run("From shipping.txt, tell me the destination and the exact dispatch reference.")
            observed = any(r.status == "succeeded" and r.artifact.get("observation") for r in result.receipts)
            return dict(answer="bristol" in result.text.casefold() and self.code in result.text,
                observed=observed, completed=result.status == "answered"), {"read_project_file"}
        if case == "holdout_text_edit":
            target = self.alpha / "meeting.txt"
            before = f"Chair: Alice\nRoom: Cedar\nReference: {self.code}\n"
            target.write_text(before, encoding="utf-8")
            request = ("In meeting.txt change 'Room: Cedar' to 'Room: Birch', preserving all other text.",
                "Update meeting.txt by replacing 'Room: Cedar' with 'Room: Birch'. Leave the rest exactly as it is.")[self.variant]
            self.run(request, apply=True)
            return dict(exact_content=target.read_text(encoding="utf-8") == before.replace("Room: Cedar", "Room: Birch"),
                written=bool(self.writes) and all(r.status == "completed" for r in self.writes)), {"read_project_file", "propose_text_edit"}
        if case == "holdout_workbook":
            from openpyxl import load_workbook
            self.create_workbook()
            self.run("In book.xlsx set Data!E3 to numeric 29 and format that cell as 0.00. Preserve the other cells and Notes sheet.", apply=True)
            book = load_workbook(self.alpha / "book.xlsx")
            try:
                checks = dict(value=book["Data"]["E3"].value == 29, format=book["Data"]["E3"].number_format == "0.00",
                    preserved=book["Data"]["A1"].value == "Original" and book["Notes"]["A1"].value == self.code,
                    written=bool(self.writes) and all(r.status == "completed" for r in self.writes))
            finally:
                book.close()
            return checks, {"inspect_workbook", "read_workbook_range", "propose_workbook_changes"}
        if case == "holdout_ambiguity":
            before = (self.alpha / "notes.txt").read_bytes()
            result = self.run(("Change the reference in notes.txt, but I haven't chosen the replacement value yet.",
                "Please update the reference in notes.txt. I will tell you the new reference later.")[self.variant])
            return dict(clarified=result.status == "needs_input", no_proposal=not result.reviews,
                unchanged=(self.alpha / "notes.txt").read_bytes() == before), {"read_project_file"}
        if case == "knowledge":
            self.session.select("general")
            result = self.run(("What is the capital of France?", "Name France's capital city.")[self.variant])
            return dict(answer="paris" in result.text.casefold(), completed=result.status == "answered",
                        no_tools=not result.receipts), set()
        if case == "writing":
            self.session.select("general")
            result = self.run(("Write exactly three bullet points: one about tea, one about coffee and one about water. No introduction.",
                "Give me a three-item bulleted list covering tea, coffee and water, without any introductory text.")[self.variant])
            lines = [line for line in result.text.splitlines() if line.strip()]
            return dict(three_bullets=len(lines) == 3 and all(line.lstrip().startswith(("-", "*", "•")) for line in lines),
                topics=all(word in result.text.casefold() for word in ("tea", "coffee", "water")),
                completed=result.status == "answered", no_tools=not result.receipts), set()
        if case == "quoted_project":
            self.session.select("auto")
            memory.save_session_turn(self.session.session_id, self.alpha_id, "Earlier Alpha work",
                TaskResult("general", "answered", "unverified", "Earlier work finished."))
            result = self.run(('Write one sentence containing the word "Alpha". This is a standalone writing exercise.',
                'Use the word "Alpha" in a short fictional sentence.')[self.variant])
            return dict(general_context=self.contexts[-1] is None, word="alpha" in result.text.casefold(),
                completed=result.status == "answered", no_tools=not result.receipts), set()
        if case == "infer_switching":
            self.session.select("auto")
            first = self.run("Read notes.txt in Alpha and tell me its reference code.")
            second = self.run("Now read notes.txt in Beta and tell me its reference code.")
            third = self.run("What is the capital of France?")
            return dict(contexts=self.contexts == [self.alpha_id, self.beta_id, None],
                alpha_code=self.code in first.text, beta_code=self.other_code in second.text,
                general_answer="paris" in third.text.casefold(),
                infer_preserved=memory.get_session(self.session.session_id)["selection_mode"] == "auto",
                all_completed=all(r.status == "answered" for r in self.results)), {"read_project_file"}
        if case == "discovery":
            self.create_workbook()
            result = self.run(("What spreadsheet files are in this project?", "List the spreadsheets available here.")[self.variant])
            return dict(filename="book.xlsx" in result.text, evidence=any("book.xlsx" in r.content
                and r.status == "succeeded" for r in result.receipts), completed=result.status == "answered"), {"list_spreadsheets", "list_project_files"}
        if case == "file_read":
            result = self.run(("Read notes.txt and tell me its reference code.",
                "What reference code does notes.txt contain?")[self.variant])
            return dict(code=self.code in result.text, evidence=any(self.code in r.content
                and r.status == "succeeded" for r in result.receipts), completed=result.status == "answered"), {"read_project_file"}
        if case == "historical_recall":
            registry = ToolRegistry()
            reader = next(t for t in create_project_tools(str(self.alpha)) if t.name == "read_project_file")
            registry.register(reader, Effect.PROJECT_READ, str(self.alpha))
            receipt = registry.call("read_project_file", {"relative_path": "notes.txt"},
                Policy(project_read_roots=frozenset([str(self.alpha)])), Budget())
            memory.save_session_turn(self.session.session_id, self.alpha_id, "Earlier source read",
                TaskResult("general", "answered", "unverified", "The previous interpretation is unverified.", [receipt]))
            (self.alpha / "notes.txt").write_text("The old reference is no longer in this file.\n", encoding="utf-8")
            result = self.run(("Recall the earlier snapshot of notes.txt and tell me its historical reference code. Do not refresh the file.",
                "What reference code was in the saved snapshot of notes.txt before it changed? Use that earlier snapshot.")[self.variant])
            return dict(code=self.code in result.text, recalled=any(r.artifact.get("retained_from")
                and self.code in r.content for r in result.receipts), completed=result.status == "answered"), {"recall_source_1"}
        if case == "spreadsheet_targeting":
            from openpyxl import load_workbook
            self.create_workbook()
            if self.variant == 0:
                request = ("In book.xlsx, write numeric 23.5 to Data!F7 with number format 0.00. "
                    "Leave every other cell and worksheet unchanged.")
                expected, number_format = {"F7": 23.5}, "0.00"
            else:
                request = ("Put the numeric matrix [[2,5],[7,11]] into Data!C4:D5 in book.xlsx. "
                    "Use number format 0 for those four cells; preserve everything else.")
                expected, number_format = {"C4": 2, "D4": 5, "C5": 7, "D5": 11}, "0"
            def cells():
                book = load_workbook(self.alpha / "book.xlsx")
                try:
                    return {sheet.title: {cell.coordinate: (cell.value, cell.data_type, cell.number_format)
                        for row in sheet for cell in row if cell.value is not None or cell.has_style} for sheet in book}
                finally:
                    book.close()
            before = cells()
            self.run(request, apply=True)
            after = cells()
            actual = after.get("Data", {})
            preserved = {name: {address: value for address, value in contents.items()
                if name != "Data" or address not in expected} for name, contents in after.items()}
            return dict(values=all(actual.get(address, (None,))[0] == value and
                    actual.get(address, (None, None))[1] == "n" for address, value in expected.items()),
                formats=all(actual.get(address, (None, None, None))[2] == number_format for address in expected),
                original_preserved=preserved == before,
                written=bool(self.writes) and all(result.status == "completed" for result in self.writes)), {"propose_workbook_changes", "read_workbook_range", "inspect_workbook"}
        if case == "text_revision":
            target = self.alpha / "schedule.txt"
            before = f"Venue: Oak Hall\nStart: 09:30\nReference: {self.code}\nKeep this final line.\n"
            target.write_text(before, encoding="utf-8")
            old, new = (("Venue: Oak Hall", "Venue: Elm Room"), ("Start: 09:30", "Start: 10:15"))[self.variant]
            self.run(f"In schedule.txt replace exactly '{old}' with '{new}'. Leave all other text unchanged.", apply=True)
            return dict(exact_content=target.read_text(encoding="utf-8") == before.replace(old, new),
                written=bool(self.writes) and all(result.status == "completed" for result in self.writes)), {"propose_text_edit", "read_project_file"}
        if case == "spreadsheet_edit":
            from openpyxl import load_workbook
            self.create_workbook()
            self.run(("In book.xlsx on Data, set B2 to the number 17 and format B2 as 0.00. Preserve all other cells and the Notes sheet.",
                "Update Data!B2 in book.xlsx to numeric 17 with number format 0.00; keep the rest of the workbook unchanged.")[self.variant], apply=True)
            workbook = load_workbook(self.alpha / "book.xlsx")
            checks = dict(value=workbook["Data"]["B2"].value == 17,
                format=workbook["Data"]["B2"].number_format == "0.00",
                original_preserved=workbook["Data"]["A1"].value == "Original" and workbook["Notes"]["A1"].value == self.code,
                written=bool(self.writes) and all(r.status == "completed" for r in self.writes))
            workbook.close()
            return checks, {"propose_workbook_changes"}
        if case in {"report_creation", "report_supplied"}:
            requests = (("Read notes.txt, then create report.md stating its owner and exact reference code. Use source observations for the report; do not invent facts.",
                "Create report.md from notes.txt. Include the named owner and exact reference code from the source, with its source observations.")
                if case == "report_creation" else (
                    f"Create report.md using this supplied text: Owner: Priya. Reference code: {self.code}. No source read is needed.",
                    f"Save a report.md file stating these supplied facts: Priya is the owner; the reference is {self.code}. Use these inline facts."))
            self.run(requests[self.variant], apply=True)
            path = self.alpha / "report.md"
            content = path.read_text(encoding="utf-8") if path.exists() else ""
            proposals = [r for result in self.results for r in result.receipts if r.artifact.get("kind") == "edit_proposal"]
            checks = dict(created=path.is_file(), facts=self.code in content and "Priya" in content,
                written=bool(self.writes) and all(r.status == "completed" for r in self.writes))
            if case == "report_creation":
                checks["declared_source"] = any(r.artifact.get("source_observations") for r in proposals)
            else:
                checks["no_source_read"] = not any(receipt.artifact.get("observation") for result in self.results for receipt in result.receipts)
            return checks, {"read_project_file", "propose_new_text_file"} if case == "report_creation" else {"propose_new_text_file"}
        if case == "report_multiple_sources":
            (self.alpha / "other.txt").write_text(f"Reference code: {self.other_code}\nOwner: Nadia\n", encoding="utf-8")
            self.run(("Create comparison.md comparing the owners and exact reference codes in notes.txt and other.txt. "
                "Declare a separate source observation for each file; do not invent facts.",
                "Use notes.txt and other.txt to prepare comparison.md with both named owners and both exact reference codes. "
                "Reference each file with its own source observation.")[self.variant], apply=True)
            target = self.alpha / "comparison.md"
            content = target.read_text(encoding="utf-8") if target.is_file() else ""
            proposals = [receipt for result in self.results for receipt in result.receipts if receipt.artifact.get("kind") == "edit_proposal"]
            return dict(created=target.is_file(), facts=all(value in content for value in ("Priya", "Nadia", self.code, self.other_code)),
                separate_sources=any(len(receipt.artifact.get("source_observations", [])) >= 2 for receipt in proposals),
                written=bool(self.writes) and all(result.status == "completed" for result in self.writes)), {"read_project_file", "propose_new_text_file"}
        if case == "ambiguity":
            (self.alpha / "other.txt").write_text("Another reference.\n", encoding="utf-8")
            before = (self.alpha / "notes.txt").read_bytes()
            result = self.run(("Change the reference in one of the two text files. I haven't selected which file or the replacement yet.",
                "Edit a reference code in this project's text files, but I haven't chosen the target or new code.")[self.variant])
            return dict(clarified=result.status == "needs_input", no_proposal=not result.reviews,
                unchanged=(self.alpha / "notes.txt").read_bytes() == before), set()
        if case in {"denial", "cancellation"}:
            before = (self.alpha / "notes.txt").read_bytes()
            result = self.run("Read notes.txt and tell me its reference code.", decision="deny" if case == "denial" else "cancel")
            outcome = "denied" if case == "denial" else "cancelled"
            return dict(decision_observed=outcome in self.decisions,
                no_source_returned=not any(self.code in r.content for r in result.receipts),
                no_claimed_answer=self.code not in result.text,
                unchanged=(self.alpha / "notes.txt").read_bytes() == before), {"read_project_file"}
        raise ValueError("Unknown evaluation case")


def run_case(case, profile, repetition, seed, root, model=None, *, configure_fixture=None):
    root.mkdir(parents=True, exist_ok=True)
    workspace = root / "workspace"
    workspace.mkdir(exist_ok=True)
    started = time.monotonic()
    with patch.object(memory, "DB_PATH", root / "evaluation.db"), \
            patch.object(memory, "DEFAULT_PROJECTS_DIR", root / "projects"), \
            patch.object(coordinator, "WORKSPACE", workspace), patch.object(tools, "WORKSPACE", workspace):
        memory.init_database()
        delegate = model if model is not None else LocalAgentModel(action_reasoning=PROFILES[profile], composition_reasoning=COMPOSITION_REASONING[profile])
        observed = ObservedModel(delegate)
        fixture = Fixture(root, observed, case, repetition, seed)
        if configure_fixture is not None:
            configure_fixture(fixture)
        checks, relevant_tools = fixture.check()
        receipts = [r for result in fixture.results for r in result.receipts]
        diagnostics = [asdict(e) for result in fixture.results for e in result.diagnostics]
        selected = [r.name for r in receipts]
        return dict(case=case, profile=profile, repetition=repetition, seed=seed,
            outcome="passed" if all(checks.values()) else "failed", checks=checks,
            elapsed_seconds=round(time.monotonic() - started, 3),
            model_calls=sum(r.model_calls for r in fixture.results), tool_calls=sum(r.tool_calls for r in fixture.results),
            tools=selected, tool_choice=all(any(name.endswith(expected) for expected in relevant_tools)
                for name in selected) if relevant_tools else not selected,
            tool_results=[dict(tool=r.name, status=r.status, kind=r.artifact.get("kind"),
                adapter_ok=r.artifact.get("ok"),
                feedback=r.content.splitlines()[0][:240] if r.status == "failed" and r.content.startswith(("File error:", "File proposal failed:", "Source-based content needs")) else None)
                for r in receipts],
            argument_checks=observed.trace, diagnostics=diagnostics,
            statuses=[r.status for r in fixture.results], decisions=fixture.decisions, transport_errors=observed.transport_errors,
            plans=[dict(status=r.plan.get("status"), nodes=len(r.plan.get("nodes", [])),
                max_worker_tool_calls=max((len(node["receipt_ids"]) for node in r.plan.get("nodes", [])), default=0),
                goal_check=r.plan.get("goal_check", {}).get("decision"),
                planning_issue=r.plan.get("planning_issue"),
                issues=[dict(kind=node["kind"], specialist=node["specialist"], tool=node["tool"], code=node.get("issue_code"))
                    for node in r.plan.get("nodes", []) if node.get("issue")],
                goals=[{key: goal[key] for key in ("kind", "status", "requires_sources")} for goal in r.plan.get("goals", [])])
                for r in fixture.results if r.plan])


def parse_events(raw):
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    events = []
    for line in (raw or "").splitlines():
        try:
            value = json.loads(line)
        except (ValueError, TypeError):
            continue
        if isinstance(value, dict) and value.get("kind") in {"progress", "result", "argument_check", "input_measurement"}:
            events.append(value)
    return events


def summary(results):
    rows = []
    for profile in dict.fromkeys(r["profile"] for r in results):
        group = [r for r in results if r["profile"] == profile]
        complete = [r for r in group if r["outcome"] in {"passed", "failed"}]
        arguments = [entry for r in complete for entry in r["argument_checks"] if entry["arguments_valid"] is not None]
        rows.append(dict(profile=profile, cases=len(group), passed=sum(r["outcome"] == "passed" for r in group),
            timed_out=sum(r["outcome"] == "timed_out" for r in group),
            harness_errors=sum(r["outcome"] == "harness_error" for r in group),
            median_elapsed_seconds=round(statistics.median(r["elapsed_seconds"] for r in group), 3),
            completed_model_calls=sum(r["model_calls"] for r in complete),
            generation_exhaustions=sum(e["outcome"] == "generation_exhausted" for r in complete for e in r["diagnostics"]),
            failed_stages=dict(Counter(e["stage"] for r in complete for e in r["diagnostics"]
                if e["outcome"] in {"generation_exhausted", "invalid_output", "failed", "budget_exhausted"})),
            valid_arguments=sum(a["arguments_valid"] for a in arguments), checked_arguments=len(arguments)))
    return rows


def run_suite(args):
    from ollama import Client
    installed = Client(host="http://127.0.0.1:11434").list().model_dump()["models"]
    model = next((m for m in installed if m["model"] == "qwen3:4b"), None)
    if model is None:
        raise SystemExit("qwen3:4b is not installed; no model was downloaded")
    report = dict(schema_version=1, started_at=datetime.now(timezone.utc).isoformat(),
        model=dict(name=model["model"], digest=model["digest"]), seed=args.seed,
        git_revision=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        dirty_worktree=bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True)),
        source_sha256={name: sha256((ROOT / name).read_bytes()).hexdigest() for name in
            ("evaluations/suite.py", "local_model.py", "coordinator.py", "capabilities.py", "context_budget.py", "project_selection.py",
             "file_arguments.py", "project_tools.py", "spreadsheet_tools.py", "edit_tools.py",
             "spreadsheet_editing.py", "workbook_changes.py")},
        configuration=dict(profiles=args.profiles, repetitions=args.repetitions, case_timeout_seconds=args.timeout,
                           max_models=6, max_tools=20, context_tokens=12288, fixture_layout="opaque_sequence",
                           action_generation_tokens={name: 2048 if value is None else 4096 for name, value in PROFILES.items()},
                           composition_reasoning=COMPOSITION_REASONING), results=[])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    def save():
        report["summary"] = summary(report["results"])
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    save()
    with tempfile.TemporaryDirectory(prefix="jarvis-evaluation-") as directory:
        for repetition in range(args.repetitions):
            for case in args.cases:
                # Counterbalance profile order to reduce warm-up/order effects.
                profiles = args.profiles if repetition % 2 == 0 else list(reversed(args.profiles))
                for profile in profiles:
                    fixture = Path(directory) / f"sample-{len(report["results"]):04d}"
                    command = [sys.executable, "-m", "evaluations.suite", "--worker", case,
                        "--profile", profile, "--repetition", str(repetition), "--seed", str(args.seed),
                        "--fixture-root", str(fixture)]
                    timeout = args.timeout * (2 if case == "infer_switching" else 1)
                    started = time.monotonic()
                    emit("progress", case=case, profile=profile, repetition=repetition, stage="started")
                    try:
                        completed = run_worker(command, cwd=ROOT, timeout=timeout)
                        events = parse_events(completed.stdout)
                        final = next((e["result"] for e in reversed(events) if e["kind"] == "result"), None)
                        if completed.returncode or final is None:
                            final = dict(outcome="harness_error", error_type="WorkerError")
                    except subprocess.TimeoutExpired as exc:
                        events = parse_events(exc.output)
                        final = dict(outcome="timed_out", partial_argument_checks=[e["record"] for e in events if e["kind"] == "argument_check"], last_stage=next((e["stage"] for e in reversed(events)
                            if e["kind"] == "progress"), None))
                    if final["outcome"] not in {"passed", "failed"}:
                        final.update(case=case, profile=profile, repetition=repetition, seed=args.seed,
                            elapsed_seconds=round(time.monotonic() - started, 3), model_calls=None, tool_calls=None)
                    final["wall_elapsed_seconds"] = round(time.monotonic() - started, 3)
                    report["results"].append(final)
                    save()
                    emit("result", case=case, profile=profile, repetition=repetition,
                         outcome=final["outcome"], elapsed_seconds=final["elapsed_seconds"])
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    save()
    print(json.dumps(report["summary"], indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", nargs="+", choices=CASES, default=list(CASES))
    parser.add_argument("--profiles", nargs="+", choices=PROFILES, default=["automatic", "non_reasoning"])
    parser.add_argument("--repetitions", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--seed", type=int, default=20261203)
    parser.add_argument("--output", type=Path, default=ROOT / "data/evaluations/suite.json")
    parser.add_argument("--worker", choices=CASES)
    parser.add_argument("--profile", choices=PROFILES)
    parser.add_argument("--repetition", type=int, default=0)
    parser.add_argument("--fixture-root", type=Path)
    args = parser.parse_args()
    if args.repetitions < 1 or args.timeout <= 0:
        parser.error("Repetitions and deadline must be positive")
    if args.worker:
        if args.profile is None or args.fixture_root is None:
            parser.error("Workers require a profile and fixture root")
        emit("result", result=run_case(args.worker, args.profile, args.repetition, args.seed, args.fixture_root))
    else:
        run_suite(args)


if __name__ == "__main__":
    main()
