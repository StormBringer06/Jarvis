import ctypes
import unittest
from unittest.mock import Mock, patch

from windows_dialogs import choose_directory, choose_files, _per_monitor_dpi, _dialog


class WindowsDialogTests(unittest.TestCase):
    def test_modern_folder_and_multi_file_selection_and_cancellation(self):
        with patch("windows_dialogs._dialog", side_effect=[("C:\\Projects",), (),
                ("C:\\Projects\\one.txt", "C:\\Projects\\two.xlsx"), ()]) as dialog:
            self.assertEqual(choose_directory("Choose folder"), "C:\\Projects")
            self.assertIsNone(choose_directory("Choose folder"))
            self.assertEqual(choose_files("Choose files"), ("C:\\Projects\\one.txt", "C:\\Projects\\two.xlsx"))
            self.assertEqual(choose_files("Choose files"), ())
        self.assertEqual(dialog.call_args_list[0].kwargs, {"folders": True})
        self.assertEqual(dialog.call_args_list[2].kwargs, {"folders": False})

    def test_dpi_context_is_restored_even_if_selection_fails(self):
        user32 = Mock()
        user32.SetThreadDpiAwarenessContext.return_value = 123
        with self.assertRaises(ValueError), _per_monitor_dpi(user32):
            raise ValueError("Selection failed")
        self.assertEqual(user32.SetThreadDpiAwarenessContext.call_args_list[0].args[0].value,
                         ctypes.c_void_p(-4).value)
        user32.SetThreadDpiAwarenessContext.assert_called_with(123)

    def test_dialog_uses_foreground_owner_and_cleans_up_com_after_failure(self):
        user32, ole32 = Mock(), Mock()
        user32.GetForegroundWindow.return_value = 456
        user32.SetThreadDpiAwarenessContext.return_value = 123
        ole32.CoInitializeEx.return_value = 0
        with patch("windows_dialogs.ctypes.WinDLL", side_effect=[user32, ole32]), \
                patch("windows_dialogs._shell_dialog", side_effect=OSError("Cancelled")) as shell:
            with self.assertRaises(OSError):
                _dialog("Choose folder", folders=True)
        shell.assert_called_once_with("Choose folder", True, 456, ole32)
        ole32.CoUninitialize.assert_called_once()
        user32.SetThreadDpiAwarenessContext.assert_called_with(123)


if __name__ == "__main__":
    unittest.main()
