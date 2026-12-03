import os
import shutil
import subprocess
from pathlib import Path


def is_wsl() -> bool:
    """Return whether the application is running inside WSL."""
    if os.getenv("WSL_DISTRO_NAME") or os.getenv("WSL_INTEROP"):
        return True

    try:
        return "microsoft" in Path("/proc/sys/kernel/osrelease").read_text(encoding="utf-8").lower()
    except OSError:
        return False


def open_file_with_system_application(file_path: Path) -> None:
    """Open a file with its registered desktop application on Windows or WSL."""
    if os.name == "nt":
        os.startfile(str(file_path))
        return

    if not is_wsl():
        raise RuntimeError("Opening files is supported only on Windows or WSL.")

    wslpath = shutil.which("wslpath")
    explorer = shutil.which("explorer.exe")
    if not wslpath or not explorer:
        raise RuntimeError("WSL file opening requires wslpath and explorer.exe.")

    converted = subprocess.run(
        [wslpath, "-w", str(file_path)],
        check=True,
        capture_output=True,
        text=True,
    )
    windows_path = converted.stdout.strip()
    if not windows_path:
        raise RuntimeError("Could not convert the WSL file path to a Windows path.")

    subprocess.Popen(
        [explorer, windows_path],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
