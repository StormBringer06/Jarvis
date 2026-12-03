"""Double-click launcher: start the local web app without a terminal window."""
from pathlib import Path
import subprocess
import time
from urllib.request import urlopen, build_opener, HTTPCookieProcessor, Request
from http.cookiejar import CookieJar
import json
import webbrowser


def ready(url):
    try:
        with urlopen(url, timeout=1) as response:
            return response.headers.get("X-Jarvis-UI") == "local"
    except Exception:
        return False


def stop_existing_server(root):
    url = "http://127.0.0.1:8765"
    if not ready(url):
        return
    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    with opener.open(url, timeout=3) as response:
        if response.headers.get("X-Jarvis-UI") != "local":
            raise RuntimeError("Port 8765 belongs to another process; it was not stopped.")
    with opener.open(url + "/api/instance", timeout=3) as response:
        instance = json.load(response)
    if Path(instance.get("root", "")).resolve() != Path(root).resolve():
        raise RuntimeError("Port 8765 belongs to another Jarvis installation; it was not stopped.")
    request = Request(url + "/api/shutdown", data=b"{}", method="POST",
        headers={"Content-Type": "application/json", "Origin": url})
    with opener.open(request, timeout=5) as response:
        if response.status != 202:
            raise RuntimeError("The existing Jarvis server could not begin shutdown.")
    deadline = time.monotonic() + 20
    while ready(url):
        if time.monotonic() >= deadline:
            raise RuntimeError("Jarvis is still finishing an active operation safely. Wait, then open Jarvis again.")
        time.sleep(.2)


def launch():
    root = Path(__file__).resolve().parent
    url = "http://127.0.0.1:8765"
    interpreter = root / ".venv/Scripts/python.exe"
    if not interpreter.is_file():
        raise RuntimeError("The Jarvis Python environment is missing. Install the project requirements first.")
    stop_existing_server(root)
    if not ready(url):
        # CREATE_NO_WINDOW hides the console while retaining working stdio for MCP.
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
