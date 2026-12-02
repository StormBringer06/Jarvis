import unittest
from unittest.mock import Mock, patch

from windows_dialogs import choose_directory, choose_files


class WindowsDialogTests(unittest.TestCase):
    def test_native_dialogs_receive_parent_as_a_keyword(self):
        root = Mock()
        with patch("windows_dialogs.tk.Tk", return_value=root), \
                patch("windows_dialogs.filedialog.askdirectory", return_value="C:\\Projects") as directory, \
                patch("windows_dialogs.filedialog.askopenfilenames",
                      return_value=("C:\\Projects\\main.py",)) as files:
            self.assertEqual(choose_directory("Choose folder"), "C:\\Projects")
            self.assertEqual(choose_files("Choose files"), ("C:\\Projects\\main.py",))

        self.assertIs(directory.call_args.kwargs["parent"], root)
        self.assertIs(files.call_args.kwargs["parent"], root)
        self.assertEqual(directory.call_args.kwargs["title"], "Choose folder")
        self.assertEqual(files.call_args.kwargs["title"], "Choose files")
        self.assertEqual(root.destroy.call_count, 2)


if __name__ == "__main__":
    unittest.main()
