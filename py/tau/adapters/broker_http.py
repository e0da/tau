"""HTTP adapter for the control-plane GitHub App credential broker (#665)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import IO, Any, cast

from tau.contracts.broker import MintedGitCredential

_MAX_RESPONSE_BYTES = 65_536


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

    def mint_git_credential(self, *, principal: str, repo: str) -> MintedGitCredential:
        if not self._base_url or not self._base_url.startswith(("http://", "https://")):
            raise BrokerHttpError("control-plane broker URL is not configured")
        if not self._bearer_token:
            raise BrokerHttpError("control-plane broker bearer token is not configured")

        url = f"{self._base_url}/v1/broker/git-credential"
        payload = json.dumps({"principal": principal, "repo": repo}).encode("utf-8")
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
                raw_bytes = resp.read(_MAX_RESPONSE_BYTES + 1)
                if len(raw_bytes) > _MAX_RESPONSE_BYTES:
                    raise BrokerHttpError("broker response exceeded size limit")
                decoded: object = json.loads(raw_bytes.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise BrokerHttpError(f"broker returned HTTP {exc.code}") from exc
        except (
            urllib.error.URLError,
            TimeoutError,
            UnicodeDecodeError,
            json.JSONDecodeError,
        ) as exc:
            raise BrokerHttpError(f"broker request failed: {exc}") from exc

        if not isinstance(decoded, dict):
            raise BrokerHttpError("broker returned non-object JSON response")
        raw = cast(dict[str, Any], decoded)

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
