"""General XLSX edits, preservation, formula safety and approval integrity."""
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.comments import Comment

from editing import approve_edit, review_edit, propose_rollback, reject_edit
import memory
from spreadsheet_editing import package
from workbook_changes import build_changes, review_plan, create_workbook_edit_tools, validate_formula


class GeneralWorkbookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.db_patch = patch.object(memory, "DB_PATH", self.root / "store.db")
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)
        memory.init_database()
        self.folder = self.root / "project"
        self.folder.mkdir()
        self.project_id = memory.register_project("Fixture", "General workbook fixture", self.folder)
        self.path = self.folder / "book.xlsx"
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = "Data"
        worksheet.append(["Item", "Quantity", "Price", "Total"])
        worksheet.append(["Original", 2, 3.5, "=B2*C2"])
        worksheet["A2"].comment = Comment("Keep this note", "Fixture")
        worksheet["B2"].number_format = "0.00"
        worksheet.column_dimensions["A"].width = 25
        chart = BarChart()
        chart.add_data(Reference(worksheet, min_col=2, min_row=1, max_row=2), titles_from_data=True)
        worksheet.add_chart(chart, "G1")
        other = workbook.create_sheet("Other sheet")
        other["A1"] = "Unrelated text"
        other.sheet_state = "hidden"
        workbook.save(self.path)
        workbook.close()
        self.before = self.path.read_bytes()

    def request(self, **updates):
        return dict(sheet_name="Data", **updates)

    def plan(self, request):
        return dict(version=1, kind="worksheet_changes", request=request)

    def proposal(self, request, session="chat"):
        tool = create_workbook_edit_tools(self.project_id, session)[0]
        result = tool.invoke(dict(name=tool.name, args={"relative_path": "book.xlsx", "changes": request}, id="edit", type="tool_call"))
        self.assertTrue(result.artifact.get("ok"), result.content)
        return result.artifact["proposal_id"]

    def token(self, proposal, session="chat"):
        return re.search(r"(?m)^Approval token: ([0-9a-f]+)$", review_edit(proposal, self.project_id, session))[1]

    def open(self, raw):
        workbook = load_workbook(BytesIO(raw))
        self.addCleanup(workbook.close)
        return workbook

    def test_cell_values_preserve_notes_charts_other_sheets_and_parts(self):
        request = self.request(start_cell="B2", values=[[7, 4.25]])
        after, summary = build_changes(self.before, request)
        workbook = self.open(after)
        self.assertEqual((workbook["Data"]["B2"].value, workbook["Data"]["C2"].value), (7, 4.25))
        self.assertEqual(workbook["Data"]["D2"].value, "=B2*C2")
        self.assertEqual(workbook["Data"]["A2"].comment.text, "Keep this note")
        self.assertEqual(workbook["Data"]["B2"].number_format, "0.00")
        self.assertEqual(workbook["Other sheet"].sheet_state, "hidden")
        self.assertEqual(workbook["Other sheet"]["A1"].value, "Unrelated text")
        original, changed = package(self.before), package(after)
        for name in original:
            if name not in summary["changed_parts"]:
                self.assertEqual(original[name], changed[name], name)
        self.assertEqual(original["xl/charts/chart1.xml"], changed["xl/charts/chart1.xml"])
        self.assertEqual(original["xl/worksheets/sheet2.xml"], changed["xl/worksheets/sheet2.xml"])

    def test_custom_table_formulas_and_formats_reopen(self):
        request = dict(sheet_name="Expenses", create_sheet=True, start_cell="B3",
            values=[["Description", "Quantity", "Cost", "Total"], ["Coffee", 2, 3.25, None], ["Paper", 4, 1.5, None]],
            formulas={"E4": "=C4*D4", "E5": "=C5*D5"}, as_table=True, table_name="ExpensesTable",
            formats=[dict(cell_range="B3:E3", bold=True), dict(cell_range="D4:E5", number_format="£#,##0.00")],
            column_widths={"B": 24, "D": 18})
        after, summary = build_changes(self.before, request)
        workbook = self.open(after)
        sheet = workbook["Expenses"]
        self.assertEqual(sheet["B4"].value, "Coffee")
        self.assertEqual(sheet["E4"].value, "=C4*D4")
        self.assertEqual(sheet.tables["ExpensesTable"].ref, "B3:E5")
        self.assertTrue(sheet["B3"].font.bold)
        self.assertEqual(sheet["D4"].number_format, "£#,##0.00")
        self.assertEqual(sheet.column_dimensions["B"].width, 24)
        self.assertTrue(workbook.calculation.fullCalcOnLoad)
        self.assertEqual(workbook.calculation.calcMode, "auto")
        self.assertEqual(len(summary["cells"]), 12)
        self.assertIn("new", review_plan(self.before, after, self.plan(request)).lower())

    def test_literal_equals_text_is_not_a_formula_and_types_are_preserved(self):
        request = self.request(start_cell="A5", values=[["=SUM(1,2)", True, 12.5, None]])
        after, _ = build_changes(self.before, request)
        sheet = self.open(after)["Data"]
        self.assertEqual(sheet["A5"].data_type, "s")
        self.assertEqual(sheet["A5"].value, "=SUM(1,2)")
        self.assertIs(sheet["B5"].value, True)
        self.assertEqual(sheet["C5"].value, 12.5)
        self.assertIsNone(sheet["D5"].value)

    def test_formula_validation_refuses_external_and_executable_features(self):
        for formula in ('=WEBSERVICE("https://example.com/")', '=HYPERLINK("https://example.com/","x")',
                        '=INDIRECT("A1")', "=[other.xlsx]Sheet1!A1", "=SUM(A1", "=1+", "=SUM(A1) garbage"):
            with self.subTest(formula=formula), self.assertRaises(Exception):
                validate_formula(formula, "Data", ["Data"])
        self.assertTrue(validate_formula("=IF(B2>0,SUM(B2:C2),0)", "Data", ["Data"]))
        self.assertTrue(validate_formula("='Other sheet'!A1", "Data", ["Data", "Other sheet"]))

    def test_circular_and_conflicting_formulas_are_rejected(self):
        for request in (self.request(formulas={"B2": "=B2+1"}),
                        self.request(formulas={"B2": "=C2", "C2": "=B2"}),
                        self.request(start_cell="A5", values=[[4]], formulas={"A5": "=1+2"})):
            with self.assertRaises(ValueError):
                build_changes(self.before, request)

    def test_cached_formula_results_are_removed_and_reviewed(self):
        parts = package(self.before)
        raw = re.sub(rb'(<f>B2\*C2</f>)<v(?:\s*/>|></v>)', rb'\1<v>7</v>', parts["xl/worksheets/sheet1.xml"])
        self.assertIn(b"<v>7</v>", raw)
        stream = BytesIO()
        with ZipFile(BytesIO(self.before)) as source, ZipFile(stream, "w") as destination:
            for info in source.infolist():
                destination.writestr(info, raw if info.filename == "xl/worksheets/sheet1.xml" else source.read(info))
        before = stream.getvalue()
        request = self.request(start_cell="B2", values=[[9]])
        after, summary = build_changes(before, request)
        self.assertEqual(summary["cleared_caches"], [dict(sheet="Data", cell="D2", cached="7")])
        cached = load_workbook(BytesIO(after), data_only=True)
        self.addCleanup(cached.close)
        self.assertIsNone(cached["Data"]["D2"].value)
        review = review_plan(before, after, self.plan(request))
        self.assertIn("Cached result Data!D2", review)
        self.assertIn("not calculated", review)

    def test_formatting_alone_does_not_modify_other_parts_or_recalculate(self):
        after, summary = build_changes(self.before, self.request(formats=[dict(cell_range="A1:D1", bold=True)]))
        self.assertFalse(summary["recalculation"])
        self.assertEqual(set(summary["changed_parts"]), {"xl/styles.xml", "xl/worksheets/sheet1.xml"})
        self.assertEqual(package(self.before)["xl/workbook.xml"], package(after)["xl/workbook.xml"])

    def test_complete_review_approval_backup_and_exact_rollback(self):
        request = self.request(start_cell="B2", values=[[8]], formats=[dict(cell_range="B2", bold=True)])
        proposal = self.proposal(request)
        self.assertEqual(self.path.read_bytes(), self.before)
        review = review_edit(proposal, self.project_id, "chat")
        self.assertIn("Data!B2", review)
        self.assertIn("'value': 2", review)
        self.assertIn("'value': 8", review)
        token = self.token(proposal)
        self.assertEqual(approve_edit(proposal, token, self.project_id, "chat")["state"], "applied")
        rollback = propose_rollback(proposal, self.project_id, "chat")
        self.assertIn("ROLL BACK", review_edit(rollback, self.project_id, "chat"))
        approve_edit(rollback, self.token(rollback), self.project_id, "chat")
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_denial_stale_files_and_tampered_plan_never_overwrite(self):
        proposal = self.proposal(self.request(start_cell="B2", values=[[8]]))
        reject_edit(proposal, self.project_id, "chat")
        self.assertEqual(self.path.read_bytes(), self.before)
        proposal = self.proposal(self.request(start_cell="B2", values=[[8]]))
        token = self.token(proposal)
        with memory.connect() as connection:
            connection.execute("UPDATE edit_proposals SET plan_json=? WHERE id=?", ('{}', proposal))
        with self.assertRaises(ValueError):
            approve_edit(proposal, token, self.project_id, "chat")
        self.assertEqual(self.path.read_bytes(), self.before)
        proposal = self.proposal(self.request(start_cell="B2", values=[[8]]))
        token = self.token(proposal)
        workbook = load_workbook(self.path)
        workbook["Data"]["B2"] = 100
        workbook.save(self.path)
        workbook.close()
        changed = self.path.read_bytes()
        with self.assertRaises(ValueError):
            approve_edit(proposal, token, self.project_id, "chat")
        self.assertEqual(self.path.read_bytes(), changed)

    def test_plan_and_generated_bytes_survive_a_separate_process(self):
        proposal = self.proposal(self.request(start_cell="B2", values=[[13]], formats=[dict(cell_range="B2", bold=True)]))
        script = ("import sys,re; from pathlib import Path; import memory; memory.DB_PATH=Path(sys.argv[1]); "
                  "from editing import review_edit,approve_edit; p=sys.argv[2]; pid=int(sys.argv[3]); "
                  "review=review_edit(p,pid,'chat'); token=re.search(r'Approval token: ([0-9a-f]+)',review)[1]; "
                  "print(approve_edit(p,token,pid,'chat')['state'])")
        result = subprocess.run([sys.executable, "-c", script, str(memory.DB_PATH), proposal, str(self.project_id)],
                                capture_output=True, text=True, check=True, timeout=60)
        self.assertIn("applied", result.stdout)
        self.assertEqual(self.open(self.path.read_bytes())["Data"]["B2"].value, 13)

    def test_legacy_proposals_survive_plan_column_migration(self):
        from spreadsheet_editing import create_spreadsheet_edit_tools
        tool = create_spreadsheet_edit_tools(self.project_id, "chat")[0]
        result = tool.invoke(dict(name=tool.name, args={"relative_path": "book.xlsx"}, id="legacy", type="tool_call"))
        self.assertTrue(result.artifact.get("ok"), result.content)
        with memory.connect() as connection:
            connection.execute("ALTER TABLE edit_proposals DROP COLUMN plan_json")
        proposal = result.artifact["proposal_id"]
        self.assertIn("ADD worksheet", review_edit(proposal, self.project_id, "chat"))

    def test_bounds_merged_cells_duplicate_headers_and_invalid_formats(self):
        for request in (self.request(values=[[1], [2, 3]]), self.request(start_cell="A10001", values=[[1]]),
                        self.request(values=[[str(i) for i in range(21)]]),
                        self.request(values=[["Name", "name"], [1, 2]], as_table=True),
                        self.request(formats=[dict(cell_range="A1:D51", bold=True)]),
                        self.request(column_widths={"A": 1000}), self.request(values=[[float("inf")]])):
            with self.subTest(request=request), self.assertRaises(Exception):
                build_changes(self.before, request)
        workbook = load_workbook(self.path)
        workbook["Data"].merge_cells("A5:B5")
        buffer = BytesIO()
        workbook.save(buffer)
        workbook.close()
        with self.assertRaises(ValueError):
            build_changes(buffer.getvalue(), self.request(start_cell="A5", values=[["No"]]))

    def test_protected_worksheets_and_existing_table_headers_are_preserved(self):
        from openpyxl.worksheet.table import Table
        workbook = load_workbook(self.path)
        worksheet = workbook["Data"]
        worksheet.add_table(Table(displayName="OriginalTable", ref="A1:D2"))
        buffer = BytesIO()
        workbook.save(buffer)
        with self.assertRaises(ValueError):
            build_changes(buffer.getvalue(), self.request(values=[["New header"]]))
        with self.assertRaises(ValueError):
            build_changes(buffer.getvalue(), self.request(values=[["A", "B"], [1, 2]], as_table=True))
        worksheet.protection.sheet = True
        buffer = BytesIO()
        workbook.save(buffer)
        workbook.close()
        with self.assertRaises(ValueError):
            build_changes(buffer.getvalue(), self.request(start_cell="B2", values=[[3]]))


if __name__ == "__main__":
    unittest.main()
