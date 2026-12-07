"""Minimal synchronous Chrome DevTools Protocol (CDP) client over WebSockets."""

from __future__ import annotations

import json
import time
from types import TracebackType
from typing import cast
from urllib.parse import quote, urlparse

import httpx
from websockets.sync.client import ClientConnection, connect


class CdpError(RuntimeError):
    """Raised when a CDP command or JS evaluation fails."""


def _find_chatgpt_target(targets: list[dict[str, object]]) -> dict[str, object] | None:
    for target in targets:
        if target.get("type") != "page":
            continue
        url = str(target.get("url", ""))
        if urlparse(url).hostname in {"chatgpt.com", "chat.openai.com"}:
            return target
    for target in targets:
        if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
            return target
    return None


def resolve_page_ws_url(cdp_url: str, start_url: str = "https://chatgpt.com") -> str:
    """Find an existing ChatGPT page target or open a new tab via CDP HTTP API."""
    base = cdp_url.rstrip("/")
    response = httpx.get(f"{base}/json/list", timeout=5.0)
    response.raise_for_status()
    targets = cast(list[dict[str, object]], response.json())
    target = _find_chatgpt_target(targets)
    if target is None:
        encoded = quote(start_url, safe=":/?&=")
        created = httpx.put(f"{base}/json/new?{encoded}", timeout=5.0)
        created.raise_for_status()
        target = cast(dict[str, object], created.json())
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
        self._conn = connect(self._ws_url, max_size=None)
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
        """Send a CDP command and wait for its matching response id."""
        if self._conn is None:
            raise CdpError("CdpClient is not connected.")
        msg_id = self._next_id
        self._next_id += 1
        payload: dict[str, object] = {"id": msg_id, "method": method}
        if params is not None:
            payload["params"] = params
        self._conn.send(json.dumps(payload))

        while True:
            raw = self._conn.recv(timeout=timeout_s)
            data = cast(dict[str, object], json.loads(raw))
            if data.get("id") != msg_id:
                continue
            if "error" in data:
                raise CdpError(f"CDP {method} failed: {data['error']}")
            result = data.get("result")
            return cast(dict[str, object], result) if isinstance(result, dict) else {}

    def navigate(self, url: str, wait_s: float = 1.5) -> None:
        """Navigate the attached tab to url and allow initial page bootstrap."""
        self.call("Page.navigate", {"url": url})
        time.sleep(wait_s)

    def evaluate_json(self, expression: str) -> object:
        """Evaluate an async JS expression in page context and return its JSON value."""
        result = self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "awaitPromise": True,
                "returnByValue": True,
            },
        )
        if "exceptionDetails" in result:
            raise CdpError(f"JS evaluation error: {result['exceptionDetails']}")
        remote = result.get("result")
        if not isinstance(remote, dict):
            return None
        return cast(dict[str, object], remote).get("value")
