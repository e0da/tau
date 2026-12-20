"""Stdlib HTTP client adapter for the tau durable journal service (#403)."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, cast

from tau.adapters import env as env_adapter
from tau.contracts.journal import CaptureResult, JournalError


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(  # type: ignore[override]
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        raise urllib.error.HTTPError(
            req.full_url, code, f"Redirect not allowed: {msg}", headers, fp
        )


_OPENER = urllib.request.build_opener(_NoRedirectHandler())


class HttpJournalClient:
    """Talks to `Tau.Entrypoints.Journal.Router` over HTTP/HTTPS using stdlib `urllib`."""

    def __init__(self, base_url: str, token: str | None = None, *, timeout: float = 10.0) -> None:
        parsed = urllib.parse.urlsplit(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise JournalError(0, "invalid_base_url", f"Expected http(s) URL, got {base_url!r}")
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._timeout = timeout

    @classmethod
    def from_env(cls, *, timeout: float = 10.0) -> HttpJournalClient | None:
        url = (env_adapter.get_env("TAU_JOURNAL_URL") or "").strip()
        if not url:
            return None
        token = (env_adapter.get_env("TAU_JOURNAL_TOKEN") or "").strip() or None
        return cls(url, token, timeout=timeout)

    def health(self) -> bool:
        payload = self._request("GET", "/healthz")
        return payload.get("status") == "ok"

    def capture(self, record: dict[str, Any]) -> CaptureResult:
        payload = self._request("POST", "/v1/journal/records", body=record)
        status = payload.get("status")
        if status == "captured":
            seq = payload.get("journal_seq")
            if isinstance(seq, int) and not isinstance(seq, bool):
                return CaptureResult(status="captured", journal_seq=seq)
            raise JournalError(500, "invalid_response", "Missing integer journal_seq")
        if status == "duplicate":
            return CaptureResult(status="duplicate", journal_seq=None)
        raise JournalError(500, "invalid_response", f"Unexpected status: {status!r}")

    def query(
        self,
        *,
        kind: str | None = None,
        subject_id: str | None = None,
        since_seq: int | None = None,
        limit: int | None = None,
    ) -> tuple[dict[str, Any], ...]:
        params: dict[str, str] = {}
        if kind is not None and kind != "":
            params["kind"] = kind
        if subject_id is not None and subject_id != "":
            params["subject_id"] = subject_id
        if since_seq is not None:
            params["since_seq"] = str(since_seq)
        if limit is not None:
            params["limit"] = str(limit)
        path = "/v1/journal/records"
        if params:
            path = f"{path}?{urllib.parse.urlencode(params)}"
        payload = self._request("GET", path)
        records = payload.get("records")
        if not isinstance(records, list):
            raise JournalError(500, "invalid_response", "Missing records list")
        return tuple(cast(list[dict[str, Any]], records))

    def checkpoint(self, visibility: str) -> int:
        encoded = urllib.parse.quote(visibility, safe="")
        payload = self._request("GET", f"/v1/journal/checkpoint/{encoded}")
        seq = payload.get("journal_seq")
        if isinstance(seq, int) and not isinstance(seq, bool):
            return seq
        raise JournalError(500, "invalid_response", "Missing integer journal_seq")

    def _request(
        self, method: str, path: str, *, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        headers: dict[str, str] = {"Accept": "application/json"}
        data: bytes | None = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data, headers=headers, method=method)  # noqa: S310
        if self._token:
            req.add_unredirected_header("Authorization", f"Bearer {self._token}")
        try:
            with _OPENER.open(req, timeout=self._timeout) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as err:
            raw_err = _read_error_body(err)
            code = _extract_error_code(raw_err)
            raise JournalError(err.code, code, raw_err) from err
        except (urllib.error.URLError, TimeoutError, OSError) as err:
            raise JournalError(0, "connection_error", str(err)) from err

        try:
            decoded = json.loads(raw)
        except json.JSONDecodeError as err:
            raise JournalError(500, "invalid_response", str(err)) from err
        if not isinstance(decoded, dict):
            raise JournalError(500, "invalid_response", "Expected JSON object")
        return cast(dict[str, Any], decoded)


def _read_error_body(err: urllib.error.HTTPError) -> str:
    try:
        return err.read().decode("utf-8", errors="replace")
    except (TimeoutError, OSError):
        return ""


def _extract_error_code(raw: str) -> str:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return "http_error"
    if isinstance(parsed, dict):
        err = cast(dict[str, Any], parsed).get("error")
        if isinstance(err, str) and err:
            return err
    return "http_error"
