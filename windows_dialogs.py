"""Native file and folder selection for the local Windows chat app."""
import tkinter as tk
from tkinter import filedialog


SUPPORTED_FILE_TYPES = (
    ("Supported project files", "*.py *.js *.jsx *.ts *.tsx *.json *.md *.txt *.toml *.yaml *.yml *.html *.css *.sql *.csv *.xlsx"),
    ("All files", "*.*"),
)


def _dialog(callback, **options):
    root = tk.Tk()
    try:
        root.withdraw()
        root.attributes("-topmost", True)
        root.update_idletasks()
        return callback(parent=root, **options)
    finally:
        root.destroy()


def choose_directory(title):
    selected = _dialog(filedialog.askdirectory, title=title, mustexist=True)
    return selected or None


def choose_files(title):
    return tuple(_dialog(filedialog.askopenfilenames, title=title, filetypes=SUPPORTED_FILE_TYPES))
