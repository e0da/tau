"""System Chrome/Chromium launcher and synchronous CDP WebSocket client."""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import time
from pathlib import Path
from types import TracebackType
from typing import cast
from urllib.parse import quote, urlparse

import httpx
from websockets.exceptions import WebSocketException
from websockets.sync.client import ClientConnection, connect

from tau.adapters.config import load_config
from tau.contracts.chatgpt import CdpError

_HTTP_OK = 200
_MACOS_CHROME_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
)
_PATH_CHROME_CANDIDATES = ("google-chrome", "chromium", "chromium-browser", "chrome")
_CHATGPT_HOSTS = frozenset({"chatgpt.com", "chat.openai.com"})


def default_output_dir() -> Path:
    return Path(str(load_config().get("chatgpt.out_dir"))).expanduser()


def default_profile_dir() -> Path:
    base = Path(str(load_config().get("xdg.data_home"))).expanduser()
    return base / "chatgpt-export" / "chrome-profile"


def find_chrome_executable(override: str | None = None) -> Path:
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
        "Could not find Chrome/Chromium. Pass --chrome-path or connect via --cdp-url."
    )


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_cdp_ready(cdp_url: str, timeout_s: float = 15.0) -> None:
    deadline = time.monotonic() + timeout_s
    version_url = f"{cdp_url.rstrip('/')}/json/version"
    while time.monotonic() < deadline:
        try:
            if httpx.get(version_url, timeout=1.0).status_code == _HTTP_OK:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise TimeoutError(f"Timed out waiting for Chrome DevTools Protocol at {cdp_url}")


class BrowserSession:
    """Attach to an existing CDP browser or launch system Chrome with a dedicated profile."""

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
            _wait_for_cdp_ready(self.cdp_url)
            return self
        chrome = find_chrome_executable(self._chrome_path)
        self._profile_dir.mkdir(parents=True, exist_ok=True)
        port = _pick_free_port()
        self.cdp_url = f"http://127.0.0.1:{port}"
        self._proc = subprocess.Popen(
            [
                str(chrome),
                f"--remote-debugging-port={port}",
                f"--user-data-dir={self._profile_dir}",
                "--no-first-run",
                "--no-default-browser-check",
                self._start_url,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_for_cdp_ready(self.cdp_url)
        except BaseException:
            self._terminate()
            raise
        return self

    def _terminate(self) -> None:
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
        self._terminate()


def resolve_page_ws_url(cdp_url: str, start_url: str = "https://chatgpt.com") -> str:
    """Find an existing ChatGPT page target or open a new tab via CDP HTTP API."""
    base = cdp_url.rstrip("/")
    try:
        resp = httpx.get(f"{base}/json/list", timeout=5.0)
        resp.raise_for_status()
        targets = cast(list[dict[str, object]], resp.json())
    except httpx.HTTPError as err:
        raise CdpError(f"CDP HTTP target lookup failed: {err}") from err
    target = next(
        (
            t
            for t in targets
            if t.get("type") == "page"
            and t.get("webSocketDebuggerUrl")
            and urlparse(str(t.get("url", ""))).hostname in _CHATGPT_HOSTS
        ),
        None,
    ) or next(
        (t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")), None
    )
    if target is None:
        try:
            created = httpx.put(f"{base}/json/new?{quote(start_url, safe=':/?&=')}", timeout=5.0)
            created.raise_for_status()
            target = cast(dict[str, object], created.json())
        except httpx.HTTPError as err:
            raise CdpError(f"CDP HTTP tab creation failed: {err}") from err
    ws_url = target.get("webSocketDebuggerUrl")
    if not isinstance(ws_url, str) or not ws_url:
        raise CdpError(f"Browser target did not expose webSocketDebuggerUrl: {target}")
    return ws_url


class CdpClient:
    """Synchronous JSON-RPC client for a single Chrome page target."""

    def __init__(self, ws_url: str) -> None:
        self._ws_url = ws_url
        self._conn: ClientConnection | None = None
        self._next_id = 1

    def __enter__(self) -> CdpClient:
        try:
            self._conn = connect(self._ws_url, max_size=None)
        except WebSocketException as err:
            raise CdpError(f"CDP WebSocket connect failed: {err}") from err
        try:
            self.call("Runtime.enable")
            self.call("Page.enable")
        except BaseException:
            self._conn.close()
            self._conn = None
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def call(
        self,
        method: str,
        params: dict[str, object] | None = None,
        timeout_s: float = 30.0,
    ) -> dict[str, object]:
        if self._conn is None:
            raise CdpError("CdpClient is not connected.")
        msg_id = self._next_id
        self._next_id += 1
        payload: dict[str, object] = {"id": msg_id, "method": method}
        if params is not None:
            payload["params"] = params
        try:
            self._conn.send(json.dumps(payload))
            deadline = time.monotonic() + timeout_s
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"CDP {method} timed out after {timeout_s}s")
                data = cast(dict[str, object], json.loads(self._conn.recv(timeout=remaining)))
                if data.get("id") != msg_id:
                    continue
                if "error" in data:
                    raise CdpError(f"CDP {method} failed: {data['error']}")
                result = data.get("result")
                return cast(dict[str, object], result) if isinstance(result, dict) else {}
        except WebSocketException as err:
            raise CdpError(f"CDP {method} transport error: {err}") from err

    def navigate(self, url: str, wait_s: float = 1.5) -> None:
        self.call("Page.navigate", {"url": url})
        time.sleep(wait_s)

    def evaluate_json(self, expression: str) -> object:
        result = self.call(
            "Runtime.evaluate",
            {"expression": expression, "awaitPromise": True, "returnByValue": True},
        )
        if "exceptionDetails" in result:
            raise CdpError(f"JS evaluation error: {result['exceptionDetails']}")
        remote = result.get("result")
        return cast(dict[str, object], remote).get("value") if isinstance(remote, dict) else None
