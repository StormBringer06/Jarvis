from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
LOADER = SourceFileLoader("jarvis_launcher", str(ROOT / "launch_jarvis.pyw"))
SPEC = spec_from_loader(LOADER.name, LOADER)
launcher = module_from_spec(SPEC)
LOADER.exec_module(launcher)


class LauncherTests(unittest.TestCase):
    def test_existing_jarvis_server_is_stopped_by_specific_process_id(self):
        with tempfile.TemporaryDirectory(prefix="Jarvis's-") as temporary:
            with patch.object(launcher.subprocess, "run",
                              return_value=subprocess.CompletedProcess([], 0, "", "")) as run:
                launcher.stop_existing_server(Path(temporary))

        command = run.call_args.args[0]
        self.assertEqual(command[:3], ["powershell.exe", "-NoProfile", "-NonInteractive"])
        self.assertIn("Get-NetTCPConnection -LocalPort 8765", command[-1])
        self.assertIn("web_app.py", command[-1])
        self.assertIn("Jarvis''s-", command[-1])
        self.assertIn("Stop-Process -Id $ownerId", command[-1])
        self.assertNotIn("taskkill", command[-1].casefold())

    def test_launcher_reports_when_port_is_owned_by_another_process(self):
        result = subprocess.CompletedProcess([], 1, "", "Port 8765 belongs to another process")
        with patch.object(launcher.subprocess, "run", return_value=result):
            with self.assertRaisesRegex(RuntimeError, "another process"):
                launcher.stop_existing_server(Path("C:/Jarvis"))

    def test_shortcut_restarts_before_launching_the_app(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            interpreter = root / ".venv/Scripts/python.exe"
            interpreter.parent.mkdir(parents=True)
            interpreter.touch()
            (root / "web_app.py").touch()
            process = Mock()
            with patch.object(launcher, "__file__", str(root / "launch_jarvis.pyw")), \
                    patch.object(launcher, "stop_existing_server") as stop_server, \
                    patch.object(launcher, "ready", side_effect=[False, True]), \
                    patch.object(launcher.subprocess, "Popen", return_value=process) as start_server, \
                    patch.object(launcher.time, "sleep"), \
                    patch.object(launcher.webbrowser, "open") as open_browser:
                launcher.launch()

            stop_server.assert_called_once_with(root.resolve())
            start_server.assert_called_once()
            open_browser.assert_called_once_with("http://127.0.0.1:8765")


if __name__ == "__main__":
    unittest.main()
