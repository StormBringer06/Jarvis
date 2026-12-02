"""Modern Windows Common Item Dialogs, owned by the foreground browser window."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import os
from uuid import UUID


SUPPORTED_FILE_TYPES = (
    ("Supported project files", "*.py;*.js;*.jsx;*.ts;*.tsx;*.json;*.md;*.txt;*.toml;*.yaml;*.yml;*.html;*.css;*.sql;*.csv;*.xlsx"),
    ("All files", "*.*"),
)
CLSID_FILE_OPEN_DIALOG = "dc1c5a9c-e88a-4dde-a5a1-60f82a20aef7"
IID_FILE_OPEN_DIALOG = "d57c7288-d4ad-4768-be02-9d969532d960"
CANCELLED = 0x800704C7
FOS_PICKFOLDERS = 0x20
FOS_FORCEFILESYSTEM = 0x40
FOS_ALLOWMULTISELECT = 0x200
FOS_PATHMUSTEXIST = 0x800
FOS_FILEMUSTEXIST = 0x1000
FOS_NOCHANGEDIR = 0x8
SIGDN_FILESYSPATH = 0x80058000


class GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]


class FilterSpec(ctypes.Structure):
    _fields_ = [("name", wintypes.LPCWSTR), ("pattern", wintypes.LPCWSTR)]


def _guid(value):
    return GUID.from_buffer_copy(UUID(value).bytes_le)


def _check(result):
    if result < 0:
        raise OSError(f"Windows file dialog failed (HRESULT 0x{result & 0xffffffff:08x})")


def _method(pointer, index, *argument_types):
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argument_types)(table[index])


def _release(pointer):
    if pointer:
        _method(pointer, 2)(pointer)


@contextmanager
def _per_monitor_dpi(user32):
    """Set awareness on this dialog thread without changing the server process."""
    setter = getattr(user32, "SetThreadDpiAwarenessContext", None)
    previous = None
    if setter is not None:
        setter.argtypes = [ctypes.c_void_p]
        setter.restype = ctypes.c_void_p
        previous = setter(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
    try:
        yield
    finally:
        if previous:
            setter(previous)


def _file_path(item, ole32):
    value = ctypes.c_void_p()
    _check(_method(item, 5, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p))(
        item, SIGDN_FILESYSPATH, ctypes.byref(value)))
    try:
        return ctypes.wstring_at(value)
    finally:
        ole32.CoTaskMemFree(value)


def _shell_dialog(title, folders, owner, ole32):
    dialog = ctypes.c_void_p()
    clsid, iid = _guid(CLSID_FILE_OPEN_DIALOG), _guid(IID_FILE_OPEN_DIALOG)
    _check(ole32.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(dialog)))
    try:
        options = wintypes.DWORD()
        _check(_method(dialog, 10, ctypes.POINTER(wintypes.DWORD))(dialog, ctypes.byref(options)))
        flags = options.value | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST | FOS_NOCHANGEDIR
        flags |= FOS_PICKFOLDERS if folders else FOS_ALLOWMULTISELECT | FOS_FILEMUSTEXIST
        _check(_method(dialog, 9, wintypes.DWORD)(dialog, flags))
        _check(_method(dialog, 17, wintypes.LPCWSTR)(dialog, title))
        if not folders:
            filters = (FilterSpec * len(SUPPORTED_FILE_TYPES))(
                *(FilterSpec(name, pattern) for name, pattern in SUPPORTED_FILE_TYPES))
            _check(_method(dialog, 4, wintypes.UINT, ctypes.POINTER(FilterSpec))(
                dialog, len(filters), filters))
        result = _method(dialog, 3, wintypes.HWND)(dialog, owner)
        if result & 0xffffffff == CANCELLED:
            return ()
        _check(result)
        if folders:
            item = ctypes.c_void_p()
            _check(_method(dialog, 20, ctypes.POINTER(ctypes.c_void_p))(dialog, ctypes.byref(item)))
            try:
                return (_file_path(item, ole32),)
            finally:
                _release(item)
        items = ctypes.c_void_p()
        _check(_method(dialog, 27, ctypes.POINTER(ctypes.c_void_p))(dialog, ctypes.byref(items)))
        try:
            count = wintypes.DWORD()
            _check(_method(items, 7, ctypes.POINTER(wintypes.DWORD))(items, ctypes.byref(count)))
            paths = []
            for index in range(count.value):
                item = ctypes.c_void_p()
                _check(_method(items, 8, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p))(
                    items, index, ctypes.byref(item)))
                try:
                    paths.append(_file_path(item, ole32))
                finally:
                    _release(item)
            return tuple(paths)
        finally:
            _release(items)
    finally:
        _release(dialog)


def _dialog(title, *, folders):
    if os.name != "nt":
        raise OSError("Native file selection requires Windows")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    ole32 = ctypes.WinDLL("ole32")
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetForegroundWindow.argtypes = []
    owner = user32.GetForegroundWindow()
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoCreateInstance.argtypes = [ctypes.POINTER(GUID), ctypes.c_void_p, wintypes.DWORD,
                                     ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    ole32.CoCreateInstance.restype = ctypes.c_long
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.restype = None
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None
    _check(ole32.CoInitializeEx(None, 2))  # Apartment-threaded COM, on the request thread.
    try:
        with _per_monitor_dpi(user32):
            return _shell_dialog(title, folders, owner, ole32)
    finally:
        ole32.CoUninitialize()


def choose_directory(title):
    selected = _dialog(title, folders=True)
    return selected[0] if selected else None


def choose_files(title):
    return _dialog(title, folders=False)
