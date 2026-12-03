from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
import json
from unittest.mock import MagicMock
import tempfile
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
LOADER = SourceFileLoader("jarvis_launcher", str(ROOT / "launch_jarvis.pyw"))
SPEC = spec_from_loader(LOADER.name, LOADER)
launcher = module_from_spec(SPEC)
LOADER.exec_module(launcher)


class LauncherTests(unittest.TestCase):
    def responses(self, root):
        page = MagicMock()
        page.__enter__.return_value.headers = {"X-Jarvis-UI": "local"}
        instance = MagicMock()
        instance.__enter__.return_value.read.return_value = json.dumps({"root": str(root)}).encode()
        stopped = MagicMock()
        stopped.__enter__.return_value.status = 202
        return [page, instance, stopped]

    def test_existing_server_receives_authenticated_graceful_shutdown(self):
        root = Path("C:/Jarvis")
        opener = Mock()
        opener.open.side_effect = self.responses(root)
        with patch.object(launcher, "ready", side_effect=[True, True, False]), \
                patch.object(launcher, "build_opener", return_value=opener), \
                patch.object(launcher.time, "sleep"), patch.object(launcher.subprocess, "run") as terminate:
            launcher.stop_existing_server(root)
        request = opener.open.call_args_list[2].args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:8765/api/shutdown")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Origin"), "http://127.0.0.1:8765")
        terminate.assert_not_called()

    def test_another_installation_is_never_stopped(self):
        opener = Mock()
        opener.open.side_effect = self.responses(Path("C:/Another Jarvis"))
        with patch.object(launcher, "ready", return_value=True), \
                patch.object(launcher, "build_opener", return_value=opener):
            with self.assertRaisesRegex(RuntimeError, "another Jarvis installation"):
                launcher.stop_existing_server(Path("C:/Jarvis"))
        self.assertEqual(opener.open.call_count, 2)

    def test_active_operation_is_not_forcibly_terminated_on_timeout(self):
        root = Path("C:/Jarvis")
        opener = Mock()
        opener.open.side_effect = self.responses(root)
        with patch.object(launcher, "ready", return_value=True), \
                patch.object(launcher, "build_opener", return_value=opener), \
                patch.object(launcher.time, "monotonic", side_effect=[0, 21]), \
                patch.object(launcher.subprocess, "run") as terminate:
            with self.assertRaisesRegex(RuntimeError, "finishing an active operation safely"):
                launcher.stop_existing_server(root)
        terminate.assert_not_called()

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
