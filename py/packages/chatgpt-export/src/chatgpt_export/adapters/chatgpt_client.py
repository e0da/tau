"""Authenticated ChatGPT browser-session adapter over CDP."""

from __future__ import annotations

import base64
import json
import mimetypes
import re
import sys
import time
from pathlib import Path
from typing import Protocol, cast

from chatgpt_export.contracts.models import ConversationSummary, ResourceRecord, ResourceRef
from chatgpt_export.domain.identifiers import conversation_url
from chatgpt_export.domain.manifest import sha256_bytes

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_HTTP_OK = 200


class AuthRequiredError(RuntimeError):
    """Raised when the browser session is not authenticated to ChatGPT."""


class PageEvaluator(Protocol):
    """Minimal page evaluation seam for ChatGPT browser-context requests."""

    def navigate(self, url: str, wait_s: float = 1.5) -> None: ...
    def evaluate_json(self, expression: str) -> object: ...


def _fetch_session_token(cdp: PageEvaluator, *, allow_navigate: bool = False) -> str | None:
    js = """
    (async () => {
      if (!location.origin.includes('chatgpt.com')) {
        return { wrong_origin: true };
      }
      const res = await fetch('/api/auth/session', { credentials: 'include' });
      if (!res.ok) return { status: res.status };
      const data = await res.json();
      return { accessToken: data.accessToken || null };
    })()
    """
    result = cdp.evaluate_json(js)
    if not isinstance(result, dict):
        return None
    data = cast(dict[str, object], result)
    if data.get("wrong_origin"):
        if not allow_navigate:
            return None
        cdp.navigate("https://chatgpt.com")
        return _fetch_session_token(cdp, allow_navigate=False)
    token = data.get("accessToken")
    return token if isinstance(token, str) and token else None


def ensure_authenticated(
    cdp: PageEvaluator,
    *,
    interactive: bool,
    timeout_s: float = 300.0,
) -> str:
    """Return an active ChatGPT access token, pausing for human sign-in if interactive."""
    token = _fetch_session_token(cdp, allow_navigate=True)
    if token:
        return token
    if not interactive:
        raise AuthRequiredError(
            "ChatGPT session is not signed in (or requires human verification). "
            "Run `chatgpt-export login` in an interactive terminal first."
        )
    print(
        "Not signed in to ChatGPT yet. Please complete sign-in (or any verification) "
        "in the Chrome window; waiting automatically...",
        file=sys.stderr,
    )
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        time.sleep(2.0)
        token = _fetch_session_token(cdp, allow_navigate=False)
        if token:
            return token
    raise AuthRequiredError("Timed out waiting for ChatGPT sign-in in browser.")


def _backend_get_json(cdp: PageEvaluator, token: str, path: str) -> dict[str, object]:
    js = f"""
    (async () => {{
      const res = await fetch({json.dumps(path)}, {{
        credentials: 'include',
        headers: {{ 'Authorization': 'Bearer ' + {json.dumps(token)} }}
      }});
      const text = await res.text();
      return {{ status: res.status, text }};
    }})()
    """
    raw = cdp.evaluate_json(js)
    if not isinstance(raw, dict):
        raise RuntimeError(f"Unexpected browser response for {path}")
    resp = cast(dict[str, object], raw)
    status = resp.get("status")
    text = resp.get("text")
    if status in (401, 403):
        raise AuthRequiredError(f"ChatGPT returned HTTP {status} for {path}")
    if status != _HTTP_OK or not isinstance(text, str):
        raise RuntimeError(f"ChatGPT API {path} failed with HTTP {status}")
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise RuntimeError(f"Expected JSON object from {path}")
    return cast(dict[str, object], parsed)


def fetch_conversation(
    cdp: PageEvaluator,
    token: str,
    conversation_id: str,
) -> dict[str, object]:
    """Fetch the full raw ChatGPT conversation mapping JSON."""
    return _backend_get_json(cdp, token, f"/backend-api/conversation/{conversation_id}")


def _to_summary(item: dict[str, object], *, archived: bool) -> ConversationSummary | None:
    cid = item.get("id")
    if not isinstance(cid, str) or not cid:
        return None
    raw_title = item.get("title")
    title = raw_title if isinstance(raw_title, str) else "Untitled"
    raw_create = item.get("create_time")
    raw_update = item.get("update_time")
    return ConversationSummary(
        id=cid,
        title=title,
        create_time=float(raw_create) if isinstance(raw_create, (int, float)) else None,
        update_time=float(raw_update) if isinstance(raw_update, (int, float)) else None,
        is_archived=bool(item.get("is_archived", archived)),
        url=conversation_url(cid),
    )


def list_conversations(
    cdp: PageEvaluator,
    token: str,
    *,
    archived: bool = False,
    limit: int = 50,
    max_pages: int = 20,
) -> list[ConversationSummary]:
    """List ChatGPT conversations (active or archived) in reverse chronological order."""
    results: list[ConversationSummary] = []
    offset = 0
    is_archived_param = "true" if archived else "false"
    for _ in range(max_pages):
        path = (
            f"/backend-api/conversations?offset={offset}&limit={limit}"
            f"&order=updated&is_archived={is_archived_param}"
        )
        page = _backend_get_json(cdp, token, path)
        raw_items = page.get("items")
        if not isinstance(raw_items, list) or not raw_items:
            break
        typed_items = cast(list[object], raw_items)
        for raw_item in typed_items:
            if isinstance(raw_item, dict):
                summary = _to_summary(cast(dict[str, object], raw_item), archived=archived)
                if summary is not None:
                    results.append(summary)
        offset += len(typed_items)
        total = page.get("total")
        if isinstance(total, int) and offset >= total:
            break
    return results


def _safe_resource_filename(index: int, ref: ResourceRef, content_type: str | None) -> str:
    raw_name = ref.filename or ref.file_id or "resource"
    cleaned = _SAFE_FILENAME_RE.sub("_", raw_name).strip("._") or "resource"
    if "." not in cleaned and content_type:
        ext = mimetypes.guess_extension(content_type.split(";")[0].strip())
        if ext:
            cleaned = f"{cleaned}{ext}"
    return f"{index:02d}-{cleaned}"


def _download_file_bytes_in_browser(
    cdp: PageEvaluator,
    token: str,
    file_id: str,
    conversation_id: str,
) -> tuple[bytes | None, str | None, str | None]:
    js = f"""
    (async () => {{
      const metaRes = await fetch(
        '/backend-api/files/download/' + encodeURIComponent({json.dumps(file_id)}) +
        '?conversation_id=' + encodeURIComponent({json.dumps(conversation_id)}) + '&inline=false',
        {{
          credentials: 'include',
          headers: {{ 'Authorization': 'Bearer ' + {json.dumps(token)} }}
        }}
      );
      if (!metaRes.ok) return {{ error: 'metadata HTTP ' + metaRes.status }};
      const meta = await metaRes.json();
      const url = meta.download_url;
      if (!url) return {{ error: 'missing download_url' }};
      const fileRes = await fetch(url);
      if (!fileRes.ok) return {{ error: 'download HTTP ' + fileRes.status }};
      const buf = new Uint8Array(await fileRes.arrayBuffer());
      let bin = '';
      for (let i = 0; i < buf.length; i += 8192) {{
        bin += String.fromCharCode(...buf.subarray(i, i + 8192));
      }}
      return {{
        b64: btoa(bin),
        content_type: fileRes.headers.get('content-type') || null
      }};
    }})()
    """
    raw = cdp.evaluate_json(js)
    if not isinstance(raw, dict):
        return None, None, "unexpected download evaluation result"
    data = cast(dict[str, object], raw)
    if isinstance(data.get("error"), str):
        return None, None, cast(str, data["error"])
    b64 = data.get("b64")
    if not isinstance(b64, str):
        return None, None, "missing binary payload"
    ctype = data.get("content_type")
    return base64.b64decode(b64), ctype if isinstance(ctype, str) else None, None


def download_resources(
    cdp: PageEvaluator,
    token: str,
    conversation_id: str,
    refs: tuple[ResourceRef, ...],
    resources_dir: Path,
) -> tuple[ResourceRecord, ...]:
    """Download all accessible binary resources into resources_dir and record dispositions."""
    records: list[ResourceRecord] = []
    for index, ref in enumerate(refs, start=1):
        if ref.file_id is None:
            records.append(
                ResourceRecord(
                    reference=ref.reference,
                    kind=ref.kind,
                    status="unavailable",
                    reason="no downloadable file_id exposed in conversation payload",
                )
            )
            continue
        blob, content_type, err = _download_file_bytes_in_browser(
            cdp, token, ref.file_id, conversation_id
        )
        if blob is None:
            records.append(
                ResourceRecord(
                    reference=ref.reference,
                    kind=ref.kind,
                    status="unavailable",
                    reason=err or "download failed",
                )
            )
            continue
        resources_dir.mkdir(parents=True, exist_ok=True)
        filename = _safe_resource_filename(index, ref, content_type or ref.mime_type)
        dest = resources_dir / filename
        dest.write_bytes(blob)
        records.append(
            ResourceRecord(
                reference=ref.reference,
                kind=ref.kind,
                status="retrieved",
                local_path=f"resources/{filename}",
                sha256=sha256_bytes(blob),
                bytes=len(blob),
                content_type=content_type or ref.mime_type,
            )
        )
    return tuple(records)
