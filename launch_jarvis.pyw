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


def stop_existing_server(root):
    server_script = str((Path(root) / "web_app.py").resolve()).replace("'", "''")
    command = f"""
$ErrorActionPreference = 'Stop'
try {{
    $serverScript = '{server_script}'
    $listeners = @(Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue)
    $ownerIds = @($listeners | Select-Object -ExpandProperty OwningProcess -Unique)
    foreach ($ownerId in $ownerIds) {{
        $processInfo = Get-CimInstance Win32_Process -Filter "ProcessId = $ownerId"
        $commandLine = if ($processInfo) {{ [string]$processInfo.CommandLine }} else {{ '' }}
        if (-not $processInfo -or $processInfo.Name -notmatch '^pythonw?\\.exe$' -or
            $commandLine.IndexOf($serverScript, [System.StringComparison]::OrdinalIgnoreCase) -lt 0) {{
            throw 'Port 8765 belongs to another process; it was not stopped.'
        }}
        Stop-Process -Id $ownerId -ErrorAction Stop
    }}
    $deadline = (Get-Date).AddSeconds(5)
    while ($true) {{
        $remaining = @($ownerIds | Where-Object {{ Get-Process -Id $_ -ErrorAction SilentlyContinue }})
        if ($remaining.Count -eq 0) {{ break }}
        if ((Get-Date) -ge $deadline) {{ throw 'The existing Jarvis server did not stop in time.' }}
        Start-Sleep -Milliseconds 100
    }}
}} catch {{
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}}
"""
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True, text=True, timeout=10,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if completed.returncode:
        detail = (completed.stderr or completed.stdout).strip()
        raise RuntimeError(detail or "The existing Jarvis server could not be stopped.")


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
