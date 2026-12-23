"""HTTP adapter for fetching served modules from a local dev server (#728)."""

from __future__ import annotations

import math
from http import client as http_client
from urllib import error as urllib_error
from urllib import request as urllib_request

from tau.contracts.devserver import DevServerFetchError
from tau.domain.prepush_gate import validate_devserver_url

MAX_SERVED_MODULE_BYTES = 16 * 1024 * 1024  # 16 MiB safety cap
_HTTP_OK = 200


class _NoRedirectHandler(urllib_request.HTTPRedirectHandler):
    """Fail closed on HTTP redirects so localhost checks cannot redirect off-host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise DevServerFetchError(f"HTTP {code} redirect refused for dev-server freshness check")


class HttpDevServerFetcher:
    """Stdlib urllib fetcher with loopback guard, no proxies/redirects, and explicit timeout."""

    def __init__(self, *, max_bytes: int = MAX_SERVED_MODULE_BYTES) -> None:
        self._max_bytes = max_bytes
        self._opener = urllib_request.build_opener(
            urllib_request.ProxyHandler({}),
            _NoRedirectHandler(),
        )

    def fetch_bytes(self, url: str, *, timeout_s: float = 5.0) -> bytes:
        validated = validate_devserver_url(url)
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise DevServerFetchError(f"timeout must be finite and positive, got {timeout_s}")
        req = urllib_request.Request(  # noqa: S310 - scheme/host validated above
            validated,
            headers={"Cache-Control": "no-cache", "Pragma": "no-cache"},
            method="GET",
        )
        try:
            with self._opener.open(req, timeout=timeout_s) as resp:
                status = getattr(resp, "status", _HTTP_OK)
                if status != _HTTP_OK:
                    raise DevServerFetchError(f"unexpected HTTP status {status}")
                data = resp.read(self._max_bytes + 1)
        except DevServerFetchError:
            raise
        except urllib_error.HTTPError as exc:
            raise DevServerFetchError(f"HTTP {exc.code} {exc.reason}") from exc
        except (urllib_error.URLError, http_client.HTTPException, TimeoutError, OSError) as exc:
            raise DevServerFetchError(f"network error: {exc}") from exc

        if len(data) > self._max_bytes:
            raise DevServerFetchError(f"served module exceeded {self._max_bytes} byte limit")
        return bytes(data)
