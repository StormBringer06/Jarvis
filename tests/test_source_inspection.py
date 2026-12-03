import unittest
from unittest.mock import patch

from langchain_core.messages import AIMessage, ToolMessage

import source_workflow as main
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

    def test_compaction_does_not_authorise_citations_to_hidden_facts(self):
        call = dict(name="inspect_python_file", args={}, id="1", type="tool_call")
        artifact = dict(ok=True, path="a.py", kind="python_structure", lines=[1, 999])
        messages = [AIMessage(content="", tool_calls=[call]), ToolMessage(
            content="a.py\nL1: def route()\n" + "padding\n" * 20 + "L999: return 'hidden'",
            tool_call_id="1", artifact=artifact)]
        with patch.object(main, "MAX_EVIDENCE_CHARS", 50):
            visible = main.compact_tool_messages(messages)
        self.assertEqual(visible[-1].artifact["lines"], [1])
        self.assertEqual(messages[-1].artifact["lines"], [1, 999])

    def test_reviewer_rejects_bad_citations_before_asking_model(self):
        call = dict(name="inspect_python_file", args={}, id="1", type="tool_call")
        state = main.initial_state("Inspect router.py", inspect_sources=True)
        state.update(project_id=1, result="Uses SQLite [router.py:999]", messages=[
            AIMessage(content="", tool_calls=[call]), ToolMessage(content="L1: def select_project()",
                tool_call_id="1", artifact=dict(ok=True, path="router.py", kind="python_structure", lines=[1]))])
        with patch.object(main, "review_llm") as review:
            update = main.reviewer(state)
        self.assertFalse(update["approved"])
        review.invoke.assert_not_called()

    def test_source_revision_uses_fresh_evidence_prompt(self):
        from unittest.mock import Mock
        call = dict(name="inspect_python_file", args={}, id="1", type="tool_call")
        state = main.initial_state("Inspect router.py", inspect_sources=True)
        state.update(project_id=1, feedback="Cite the condition", messages=[
            AIMessage(content="", tool_calls=[call]), ToolMessage(content="L1: def select_project()",
                tool_call_id="1", artifact=dict(ok=True, path="router.py", kind="python_structure", lines=[1])),
            AIMessage(content="previous invented answer")])
        model = Mock()
        model.with_structured_output.return_value = model
        model.invoke.return_value = main.SourceAnswer(points=[
            main.SourcePoint(explanation="Selects a project", file="router.py", line=1)
        ], limitations=[])
        with patch.object(main, "llm", model):
            main.executor(state)
        prompt = str(model.invoke.call_args)
        self.assertNotIn("previous invented answer", prompt)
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
            with patch.object(main, "llm", model), self.assertRaises(ValueError):
                main.summarise_source_file(message, "Explain routing", "")

    def test_rejected_explanation_is_replaced_by_actual_source_evidence(self):
        call = dict(name="inspect_python_file", args={}, id="1", type="tool_call")
        state = main.initial_state("Inspect router.py", inspect_sources=True)
        state.update(result="Invented architecture claim", feedback="Unsupported claim", messages=[
            AIMessage(content="", tool_calls=[call]), ToolMessage(content="router.py\nL10: return None",
                tool_call_id="1", artifact=dict(ok=True, path="router.py", kind="python_structure",
                                               lines=[10], complete=False, total_lines=10))])
        result = main.finalize(state)["result"]
        self.assertNotIn("Invented architecture claim", result)
        self.assertIn("L10: return None", result)
        self.assertIn("could not be verified", result)
