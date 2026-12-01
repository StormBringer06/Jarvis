"""Double-click launcher: start the local web app without a terminal window."""
from pathlib import Path
import subprocess
import time
from urllib.request import urlopen
import webbrowser


def ready(url):
    try:
        with urlopen(url, timeout=1) as response:
            return response.headers.get("X-Jarvis-UI") == "local"
    except Exception:
        return False


def launch():
    root = Path(__file__).resolve().parent
    url = "http://127.0.0.1:8765"
    if not ready(url):
        # CREATE_NO_WINDOW hides the console while retaining working stdio for MCP.
        interpreter = root / ".venv/Scripts/python.exe"
        if not interpreter.is_file():
            raise RuntimeError("The Jarvis Python environment is missing. Install the project requirements first.")
        (root / "data").mkdir(exist_ok=True)
        with (root / "data/ui-server.log").open("ab") as log:
            process = subprocess.Popen([str(interpreter), str(root / "web_app.py"), "--no-browser"],
                cwd=root, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                creationflags=subprocess.CREATE_NO_WINDOW)
        for _ in range(120):
            if ready(url):
                break
            if process.poll() is not None:
                raise RuntimeError("Jarvis could not start. Check data/ui-server.log; port 8765 may already be in use.")
            time.sleep(.5)
        else:
            raise RuntimeError("Jarvis is taking longer to start. Check data/ui-server.log.")
    webbrowser.open(url)


if __name__ == "__main__":
    try:
        launch()
    except Exception as exc:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(exc), "Jarvis", 0x10)
