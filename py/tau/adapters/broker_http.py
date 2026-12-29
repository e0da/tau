"""HTTP adapter for the control-plane GitHub App credential broker (#665)."""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from typing import IO, Any, cast

from tau.contracts.broker import AutoMergeCheckResult, MintedGitCredential

_MAX_RESPONSE_BYTES = 65_536
_HTTP_FORBIDDEN = 403


def _read_forbidden_json(exc: urllib.error.HTTPError) -> dict[str, Any] | None:
    fp: IO[bytes] | None = getattr(exc, "fp", None)
    if exc.code != _HTTP_FORBIDDEN or fp is None:
        return None
    try:
        raw_err = fp.read(_MAX_RESPONSE_BYTES + 1)
        if len(raw_err) > _MAX_RESPONSE_BYTES:
            return None
        decoded: object = json.loads(raw_err.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, OSError):
        return None
    return cast(dict[str, Any], decoded) if isinstance(decoded, dict) else None


class BrokerHttpError(RuntimeError):
    """Raised when the control-plane broker HTTP endpoint rejects or fails a request."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            f"redirect blocked ({msg})",
            headers,
            fp,
        )


class HttpCredentialBroker:
    """Calls `POST /v1/broker/git-credential` on the control-plane journal server."""

    def __init__(
        self,
        *,
        base_url: str | None,
        bearer_token: str | None,
        timeout_seconds: float = 10.0,
    ) -> None:
        self._base_url = (base_url or "").rstrip("/")
        self._bearer_token = bearer_token or ""
        self._timeout_seconds = timeout_seconds
        self._opener = urllib.request.build_opener(_NoRedirectHandler())

    def _post_json(
        self,
        path: str,
        payload_obj: dict[str, Any],
        *,
        allow_403_json: bool = False,
    ) -> tuple[int, dict[str, Any]]:
        if not self._base_url or not self._base_url.startswith(("http://", "https://")):
            raise BrokerHttpError("control-plane broker URL is not configured")
        if not self._bearer_token:
            raise BrokerHttpError("control-plane broker bearer token is not configured")

        url = f"{self._base_url}{path}"
        payload = json.dumps(payload_obj).encode("utf-8")
        req = urllib.request.Request(  # noqa: S310
            url,
            data=payload,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._bearer_token}",
            },
        )
        try:
            with self._opener.open(req, timeout=self._timeout_seconds) as resp:
                status = int(getattr(resp, "status", 200))
                raw_bytes = resp.read(_MAX_RESPONSE_BYTES + 1)
                if len(raw_bytes) > _MAX_RESPONSE_BYTES:
                    raise BrokerHttpError("broker response exceeded size limit")
                decoded: object = json.loads(raw_bytes.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                if allow_403_json and (err_body := _read_forbidden_json(exc)) is not None:
                    return _HTTP_FORBIDDEN, err_body
                raise BrokerHttpError(f"broker returned HTTP {exc.code}") from exc
            finally:
                exc.close()
        except (
            urllib.error.URLError,
            http.client.HTTPException,
            OSError,
            TimeoutError,
            UnicodeDecodeError,
            json.JSONDecodeError,
        ) as exc:
            raise BrokerHttpError(f"broker request failed: {exc}") from exc

        if not isinstance(decoded, dict):
            raise BrokerHttpError("broker returned non-object JSON response")
        return status, cast(dict[str, Any], decoded)

    def mint_git_credential(
        self, *, principal: str, repo: str, capability: str
    ) -> MintedGitCredential:
        _, raw = self._post_json(
            "/v1/broker/git-credential",
            {"principal": principal, "repo": repo, "capability": capability},
        )
        username = raw.get("username")
        token = raw.get("password")
        expires_at = raw.get("expires_at")
        if (
            not isinstance(username, str)
            or not isinstance(token, str)
            or not isinstance(expires_at, str)
        ):
            raise BrokerHttpError("broker returned malformed credential response")
        return MintedGitCredential(username=username, token=token, expires_at=expires_at)

    def check_auto_merge(
        self,
        *,
        principal: str,
        repo: str,
        pr_number: int,
        base_branch: str,
        armed_prs: tuple[int, ...] = (),
    ) -> AutoMergeCheckResult:
        status, raw = self._post_json(
            "/v1/broker/auto-merge/check",
            {
                "principal": principal,
                "repo": repo,
                "pr_number": pr_number,
                "base_ref": base_branch,
                "armed_prs": list(armed_prs),
            },
            allow_403_json=True,
        )
        allowed = raw.get("allowed")
        if not isinstance(allowed, bool):
            raise BrokerHttpError("broker returned malformed auto-merge check response")
        if status == _HTTP_FORBIDDEN and allowed is not False:
            raise BrokerHttpError("broker returned contradictory 403 response")
        raw_reason = raw.get("error")
        reason = (
            str(raw_reason)
            if isinstance(raw_reason, str) and raw_reason
            else ("allowed" if allowed else "denied")
        )
        audit_raw = raw.get("audit_id")
        audit_id = audit_raw if isinstance(audit_raw, str) and audit_raw else None
        return AutoMergeCheckResult(allowed=allowed, reason=reason, audit_id=audit_id)
