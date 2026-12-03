import os
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from services import file_open_service


class FileOpenServiceTests(unittest.TestCase):
    @patch.object(file_open_service.subprocess, "Popen")
    @patch.object(file_open_service.subprocess, "run")
    @patch.object(file_open_service.shutil, "which")
    @patch.object(file_open_service, "is_wsl", return_value=True)
    def test_wsl_path_is_converted_and_opened_with_windows_explorer(
        self, _is_wsl, which, run, popen
    ):
        which.side_effect = lambda executable: {
            "wslpath": "/usr/bin/wslpath",
            "explorer.exe": "/mnt/c/WINDOWS/explorer.exe",
        }[executable]
        run.return_value = Mock(stdout="C:\\Exports\\report.xlsx\n")

        with patch.object(os, "name", "posix"):
            file_open_service.open_file_with_system_application(Path("/mnt/c/Exports/report.xlsx"))

        run.assert_called_once_with(
            ["/usr/bin/wslpath", "-w", "/mnt/c/Exports/report.xlsx"],
            check=True,
            capture_output=True,
            text=True,
        )
        popen.assert_called_once_with(
            ["/mnt/c/WINDOWS/explorer.exe", "C:\\Exports\\report.xlsx"],
            stdout=file_open_service.subprocess.DEVNULL,
            stderr=file_open_service.subprocess.DEVNULL,
            start_new_session=True,
        )

    @patch.object(file_open_service, "is_wsl", return_value=False)
    def test_non_windows_non_wsl_environment_is_rejected(self, _is_wsl):
        with patch.object(os, "name", "posix"):
            with self.assertRaisesRegex(RuntimeError, "Windows or WSL"):
                file_open_service.open_file_with_system_application(Path("/tmp/report.xlsx"))


if __name__ == "__main__":
    unittest.main()
