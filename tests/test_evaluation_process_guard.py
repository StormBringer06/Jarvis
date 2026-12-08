"""Real process-tree tests; no model server or personal files are used."""
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from evaluations.process_guard import run_worker


class EvaluationProcessGuardTests(unittest.TestCase):
    def test_completed_worker_preserves_output_and_exit_status(self):
        result = run_worker([sys.executable, "-c", "print('ready')"], cwd=Path.cwd(), timeout=10)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), b"ready")

    def test_timeout_terminates_descendants_and_retains_partial_output(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "survived"
            child = "import pathlib,sys,time; time.sleep(3); pathlib.Path(sys.argv[1]).write_text('alive')"
            parent = ("import subprocess,sys,time; "
                "subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]]); "
                "print('started',flush=True); time.sleep(30)")
            started = time.monotonic()
            with self.assertRaises(subprocess.TimeoutExpired) as caught:
                run_worker([sys.executable, "-c", parent, child, str(marker)], cwd=directory, timeout=1.5)
            self.assertLess(time.monotonic() - started, 7)
            self.assertIn(b"started", caught.exception.output)
            time.sleep(3.5)
            self.assertFalse(marker.exists(), "A descendant survived the timed-out worker")


if __name__ == "__main__":
    unittest.main()
