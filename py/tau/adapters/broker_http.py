"""HTTP adapter for the control-plane GitHub App credential broker (#665)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from tau.contracts.broker import MintedGitCredential


class BrokerHttpError(RuntimeError):
    """Raised when the control-plane broker HTTP endpoint rejects or fails a request."""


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
            with urllib.request.urlopen(req, timeout=self._timeout_seconds) as resp:  # noqa: S310
                raw: dict[str, Any] = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise BrokerHttpError(f"broker returned HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise BrokerHttpError(f"broker request failed: {exc}") from exc

        username = raw.get("username")
        password = raw.get("password")
        expires_at = raw.get("expires_at")
        if (
            not isinstance(username, str)
            or not isinstance(password, str)
            or not isinstance(expires_at, str)
        ):
            raise BrokerHttpError("broker returned malformed credential response")
        return MintedGitCredential(username=username, password=password, expires_at=expires_at)
