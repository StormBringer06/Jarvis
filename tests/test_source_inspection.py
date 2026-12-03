import unittest

from langchain_core.messages import ToolMessage

import source_helpers as main
from source_inspection import python_evidence


class SourceEvidenceTests(unittest.TestCase):
    def test_reads_relevant_function_beyond_first_page_without_executing_code(self):
        text = "raise RuntimeError('must never execute')\n" + "# padding\n" * 150
        text += "def get_recent_tasks(project_id):\n    return db.execute('SELECT * FROM task_history WHERE project_id = ?', (project_id,))\n"
        evidence, lines = python_evidence(text, "Explain memory retrieval")
        self.assertIn("WHERE project_id", evidence)
        self.assertIn(152, lines)
        self.assertNotIn("must never execute", evidence)

    def test_graph_wiring_from_bottom_of_file(self):
        text = "# padding\n" * 150 + "workflow.add_edge('planner', 'executor')\nworkflow.add_conditional_edges('executor', route_executor)\n"
        evidence, lines = python_evidence(text, "Explain orchestration")
        self.assertIn("add_conditional_edges", evidence)
        self.assertEqual(lines, [151, 152])

    def test_incidental_request_words_do_not_displace_memory_retrieval(self):
        text = "def inspect_requested_files():\n    return {}\n\ndef load_project_memory():\n    return get_recent_tasks(project_id, limit=3)\n"
        evidence, _ = python_evidence(text, "Inspect files in my project then explain routing, memory retrieval and orchestration based on files inspected.")
        self.assertIn("get_recent_tasks", evidence)
        self.assertNotIn("inspect_requested_files", evidence)

    def test_excerpts_are_bounded_and_have_whole_facts(self):
        text = "\n".join(f"def route_{i}():\n    return '{'a' * 300}'" for i in range(40))
        evidence, lines = python_evidence(text, "routing", max_chars=500)
        self.assertLessEqual(len(evidence), 500)
        self.assertEqual(len(lines), len(evidence.splitlines()))
        self.assertTrue(all(line.startswith("L") for line in evidence.splitlines()))

    def test_citations_reject_unknown_files_unseen_lines_and_wide_ranges(self):
        reads = [dict(path="router.py", kind="python_structure", lines=[10, 20])]
        self.assertEqual(main.citation_errors("[router.py:20]", reads, ["router.py"]), [])
        for answer in ("[other.py:10]", "[router.py:15]", "[router.py:10-20]", "No citations"):
            self.assertTrue(main.citation_errors(answer, reads, ["router.py"]))

    def test_compaction_marks_hidden_facts_without_mutating_the_receipt(self):
        from evidence import model_tool_message
        message = ToolMessage(content="a.py\nL1: def route()\n" + "padding\n" * 20 + "L999: hidden",
            tool_call_id="1", artifact=dict(ok=True, path="a.py", kind="python_structure", lines=[1, 999]))
        visible = model_tool_message(message, 50)
        self.assertTrue(visible.additional_kwargs["evidence_visibility"]["excerpt_truncated"])
        self.assertNotIn("L999", visible.content)
        self.assertEqual(message.artifact["lines"], [1, 999])

    def test_source_summary_uses_only_supplied_evidence_and_correction(self):
        from unittest.mock import Mock
        message = ToolMessage(content="L1: def select_project()", tool_call_id="1",
            artifact=dict(ok=True, path="router.py", kind="python_structure", lines=[1]))
        model = Mock()
        model.with_structured_output.return_value = model
        model.invoke.return_value = main.SourceAnswer(points=[
            main.SourcePoint(explanation="Selects a project", file="router.py", line=1)], limitations=[])
        main.summarise_source_file(message, "Explain routing", "Cite the condition", model=model)
        prompt = str(model.invoke.call_args)
        self.assertIn("Cite the condition", prompt)
        self.assertIn("select_project", prompt)

    def test_file_summary_schema_rejects_mixed_files_and_invalid_lines(self):
        from unittest.mock import Mock
        message = ToolMessage(content="router.py\nL10: return None", tool_call_id="1",
            artifact=dict(ok=True, path="router.py", kind="python_structure", lines=[10]))
        for path, line in [("memory.py", 10), ("router.py", 999)]:
            model = Mock()
            model.with_structured_output.return_value = model
            model.invoke.return_value = main.SourceAnswer(points=[
                main.SourcePoint(explanation="Unsupported", file=path, line=line)], limitations=[])
            with self.assertRaises(ValueError):
                main.summarise_source_file(message, "Explain routing", "", model=model)
