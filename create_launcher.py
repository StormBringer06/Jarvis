"""Create a machine-local Windows shortcut without requiring file associations."""
from pathlib import Path


def create_shortcut(root=None):
    from win32com.client.dynamic import Dispatch
    root = Path(root or Path(__file__).resolve().parent).resolve()
    interpreter = root / ".venv/Scripts/pythonw.exe"
    launcher = root / "launch_jarvis.pyw"
    if not interpreter.is_file() or not launcher.is_file():
        raise RuntimeError("The Jarvis Python environment or launcher is missing")
    destination = root / "Jarvis.lnk"
    shortcut = Dispatch("WScript.Shell").CreateShortcut(str(destination))
    shortcut.TargetPath = str(interpreter)
    shortcut.Arguments = f'"{launcher}"'
    shortcut.WorkingDirectory = str(root)
    shortcut.Description = "Open the local Jarvis chat app"
    shortcut.IconLocation = f"{interpreter},0"
    shortcut.Save()
    return destination


if __name__ == "__main__":
    print(f"Created {create_shortcut()}. Double-click Jarvis to open the app.")
