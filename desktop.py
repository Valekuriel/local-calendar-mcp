"""Desktop launcher: start the local server if needed and open the UI in its own window.

Uses the Chromium/Edge app window mode when Microsoft Edge is installed, so the page
gets a clean frameless window without Electron or extra dependencies. Falls back to
the default browser. The server always listens on 127.0.0.1 only.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.request import urlopen

BASE_DIR = Path(__file__).resolve().parent
HOST = "127.0.0.1"
PORT = int(os.environ.get("CALENDAR_PORT", "8765"))
URL = f"http://{HOST}:{PORT}/"
HEALTH_URL = f"http://{HOST}:{PORT}/health"


def server_is_up(timeout: float = 0.7) -> bool:
    try:
        with urlopen(HEALTH_URL, timeout=timeout) as response:
            return response.status == 200
    except OSError:
        return False


def find_edge() -> str | None:
    candidates = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    ]
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def ensure_server() -> bool:
    """Start the HTTP server in the background when it is not running yet."""
    if server_is_up():
        return True
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(
        [sys.executable, str(BASE_DIR / "server.py"), "--http"],
        cwd=str(BASE_DIR),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
    )
    deadline = time.time() + 8
    while time.time() < deadline:
        if server_is_up():
            return True
        time.sleep(0.2)
    return False


def open_window() -> None:
    edge = find_edge()
    if edge:
        try:
            subprocess.Popen(
                [edge, f"--app={URL}", "--window-size=1180,820"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except OSError:
            pass
    webbrowser.open(URL)


def main() -> int:
    if not ensure_server():
        print("Cannot reach the local calendar server on", URL, file=sys.stderr)
        return 1
    open_window()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
