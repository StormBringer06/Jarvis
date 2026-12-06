"""Diagnostic traces preserve structured numeric arguments across partial output."""
import unittest
from evaluations.workbook_diagnostic import events


class WorkbookDiagnosticTests(unittest.TestCase):
    def test_partial_trace_keeps_completed_events_and_numeric_types(self):
        raw = b'noise\n{"kind":"diagnostic","stage":"worker_arguments","result":{"arguments":{"values":[[17]]}}}\n{"kind":"diagnostic"'
        parsed = events(raw)
        self.assertEqual(len(parsed), 1)
        value = parsed[0]["result"]["arguments"]["values"][0][0]
        self.assertEqual(value, 17)
        self.assertIs(type(value), int)
