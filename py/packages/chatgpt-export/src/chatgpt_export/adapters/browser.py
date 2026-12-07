"""System Chrome/Chromium discovery, profile management, and process lifecycle."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import time
from pathlib import Path
from types import TracebackType

import httpx

_MACOS_CHROME_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
)
_PATH_CHROME_CANDIDATES = ("google-chrome", "chromium", "chromium-browser", "chrome")


def default_output_dir() -> Path:
    """Resolve default bundle output directory from CHATGPT_EXPORT_OUT or ~/Documents."""
    env_out = os.environ.get("CHATGPT_EXPORT_OUT")
    if env_out:
        return Path(env_out).expanduser()
    return Path.home() / "Documents" / "ChatGPT Exports"


def default_profile_dir() -> Path:
    """Resolve persistent Chrome profile directory for chatgpt-export."""
    xdg_data = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg_data).expanduser() if xdg_data else Path.home() / ".local" / "share"
    return base / "chatgpt-export" / "chrome-profile"


def find_chrome_executable(override: str | None = None) -> Path:
    """Locate a system Chrome/Chromium binary without downloading one."""
    if override:
        path = Path(override).expanduser()
        if path.is_file():
            return path
        raise FileNotFoundError(f"Configured Chrome executable not found: {override}")
    for candidate in _MACOS_CHROME_CANDIDATES:
        path = Path(candidate)
        if path.is_file():
            return path
    for name in _PATH_CHROME_CANDIDATES:
        found = shutil.which(name)
        if found:
            return Path(found)
    raise FileNotFoundError(
        "Could not find Chrome/Chromium on this system. "
        "Pass --chrome-path or connect to a running browser with --cdp-url."
    )


def pick_free_port() -> int:
    """Reserve and return an available localhost TCP port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


_HTTP_OK = 200


def wait_for_cdp_ready(cdp_url: str, timeout_s: float = 15.0) -> None:
    """Poll CDP /json/version until the browser debugging port responds."""
    deadline = time.monotonic() + timeout_s
    version_url = f"{cdp_url.rstrip('/')}/json/version"
    while time.monotonic() < deadline:
        try:
            response = httpx.get(version_url, timeout=1.0)
            if response.status_code == _HTTP_OK:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise TimeoutError(f"Timed out waiting for Chrome DevTools Protocol at {cdp_url}")


class BrowserSession:
    """Context manager that attaches to an existing CDP browser or launches system Chrome."""

    def __init__(
        self,
        *,
        cdp_url: str | None = None,
        chrome_path: str | None = None,
        profile_dir: Path | None = None,
        start_url: str = "https://chatgpt.com",
    ) -> None:
        self._explicit_cdp_url = cdp_url
        self._chrome_path = chrome_path
        self._profile_dir = profile_dir or default_profile_dir()
        self._start_url = start_url
        self._proc: subprocess.Popen[bytes] | None = None
        self.cdp_url: str = cdp_url or ""

    def __enter__(self) -> BrowserSession:
        if self._explicit_cdp_url:
            self.cdp_url = self._explicit_cdp_url.rstrip("/")
            wait_for_cdp_ready(self.cdp_url)
            return self

        chrome = find_chrome_executable(self._chrome_path)
        self._profile_dir.mkdir(parents=True, exist_ok=True)
        port = pick_free_port()
        self.cdp_url = f"http://127.0.0.1:{port}"
        cmd = [
            str(chrome),
            f"--remote-debugging-port={port}",
            f"--user-data-dir={self._profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            self._start_url,
        ]
        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            wait_for_cdp_ready(self.cdp_url)
        except BaseException:
            self._terminate_proc()
            raise
        return self

    def _terminate_proc(self) -> None:
        if self._proc is None:
            return
        self._proc.terminate()
        try:
            self._proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait(timeout=5.0)
        self._proc = None

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._terminate_proc()
