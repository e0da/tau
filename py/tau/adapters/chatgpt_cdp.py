"""Authenticated ChatGPT browser-session adapter over PageEvaluator."""

from __future__ import annotations

import base64
import json
import mimetypes
import re
import sys
import time
from pathlib import Path
from typing import cast

from tau.adapters.cdp import BrowserSession, CdpClient, resolve_page_ws_url
from tau.contracts.chatgpt import (
    AuthRequiredError,
    BundleStore,
    ConversationSummary,
    ExportResult,
    PageEvaluator,
    ResourceRecord,
    ResourceRef,
    SessionConfig,
)
from tau.domain.chatgpt import conversation_url, sha256_bytes

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_HTTP_OK = 200


def _fetch_session_token(cdp: PageEvaluator, *, allow_navigate: bool = False) -> str | None:
    js = """
    (async () => {
      if (!['chatgpt.com', 'chat.openai.com'].includes(location.hostname)) {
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
            "ChatGPT session is not signed in. Run `chatgpt-export login` interactively first."
        )
    print(
        "Not signed in to ChatGPT yet. Complete sign-in in the Chrome window; waiting...",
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
      return {{ status: res.status, text: await res.text() }};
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


def fetch_conversation_raw(
    cdp: PageEvaluator,
    token: str,
    conversation_id: str,
) -> dict[str, object]:
    return _backend_get_json(cdp, token, f"/backend-api/conversation/{conversation_id}")


def list_conversations(
    cdp: PageEvaluator,
    token: str,
    *,
    archived: bool = False,
    limit: int = 50,
    max_pages: int = 20,
) -> list[ConversationSummary]:
    results: list[ConversationSummary] = []
    offset = 0
    flag = "true" if archived else "false"
    for _ in range(max_pages):
        path = (
            f"/backend-api/conversations?offset={offset}&limit={limit}"
            f"&order=updated&is_archived={flag}"
        )
        page = _backend_get_json(cdp, token, path)
        raw_items = page.get("items")
        if not isinstance(raw_items, list) or not raw_items:
            break
        typed = cast(list[object], raw_items)
        for raw_item in typed:
            if not isinstance(raw_item, dict):
                continue
            item = cast(dict[str, object], raw_item)
            cid = item.get("id")
            if not isinstance(cid, str) or not cid:
                continue
            raw_title = item.get("title")
            raw_c, raw_u = item.get("create_time"), item.get("update_time")
            results.append(
                ConversationSummary(
                    id=cid,
                    title=raw_title if isinstance(raw_title, str) else "Untitled",
                    create_time=float(raw_c) if isinstance(raw_c, (int, float)) else None,
                    update_time=float(raw_u) if isinstance(raw_u, (int, float)) else None,
                    is_archived=bool(item.get("is_archived", archived)),
                    url=conversation_url(cid),
                )
            )
        offset += len(typed)
        total = page.get("total")
        if isinstance(total, int) and offset >= total:
            break
    return results


def _safe_resource_filename(index: int, ref: ResourceRef, content_type: str | None) -> str:
    raw = ref.filename or ref.file_id or "resource"
    cleaned = _SAFE_FILENAME_RE.sub("_", raw).strip("._") or "resource"
    if "." not in cleaned and content_type:
        ext = mimetypes.guess_extension(content_type.split(";")[0].strip())
        if ext:
            cleaned = f"{cleaned}{ext}"
    return f"{index:02d}-{cleaned}"


def _download_bytes(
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
      if (!meta.download_url) return {{ error: 'missing download_url' }};
      const fileRes = await fetch(meta.download_url);
      if (!fileRes.ok) return {{ error: 'download HTTP ' + fileRes.status }};
      const buf = new Uint8Array(await fileRes.arrayBuffer());
      let bin = '';
      for (let i = 0; i < buf.length; i += 8192) {{
        bin += String.fromCharCode(...buf.subarray(i, i + 8192));
      }}
      return {{ b64: btoa(bin), content_type: fileRes.headers.get('content-type') || null }};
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
    records: list[ResourceRecord] = []
    for idx, ref in enumerate(refs, start=1):
        if ref.file_id is None:
            records.append(
                ResourceRecord(
                    ref.reference,
                    ref.kind,
                    "unavailable",
                    reason="no downloadable file_id exposed in conversation payload",
                )
            )
            continue
        blob, ctype, err = _download_bytes(cdp, token, ref.file_id, conversation_id)
        if blob is None:
            records.append(
                ResourceRecord(
                    ref.reference, ref.kind, "unavailable", reason=err or "download failed"
                )
            )
            continue
        resources_dir.mkdir(parents=True, exist_ok=True)
        fname = _safe_resource_filename(idx, ref, ctype or ref.mime_type)
        (resources_dir / fname).write_bytes(blob)
        records.append(
            ResourceRecord(
                reference=ref.reference,
                kind=ref.kind,
                status="retrieved",
                local_path=f"resources/{fname}",
                sha256=sha256_bytes(blob),
                bytes=len(blob),
                content_type=ctype or ref.mime_type,
            )
        )
    return tuple(records)


class CdpChatGptClient:
    """Default `ChatGptClient` backed by Chrome DevTools Protocol."""

    def login(self, session: SessionConfig) -> bool:
        with (
            BrowserSession(
                cdp_url=session.cdp_url,
                chrome_path=session.chrome_path,
                profile_dir=session.profile_dir,
            ) as browser,
            CdpClient(resolve_page_ws_url(browser.cdp_url)) as cdp,
        ):
            ensure_authenticated(cdp, interactive=session.interactive)
        return True

    def list_conversations(
        self, session: SessionConfig, *, archived: bool = False, limit: int = 50
    ) -> list[ConversationSummary]:
        with (
            BrowserSession(
                cdp_url=session.cdp_url,
                chrome_path=session.chrome_path,
                profile_dir=session.profile_dir,
            ) as browser,
            CdpClient(resolve_page_ws_url(browser.cdp_url)) as cdp,
        ):
            token = ensure_authenticated(cdp, interactive=session.interactive)
            items = list_conversations(cdp, token, archived=False, limit=limit)
            if archived:
                items.extend(list_conversations(cdp, token, archived=True, limit=limit))
            return items

    def export_conversations(
        self,
        session: SessionConfig,
        conversation_ids: tuple[str, ...],
        out_dir: Path,
        store: BundleStore,
        *,
        force: bool = False,
    ) -> tuple[ExportResult, ...]:
        results: list[ExportResult] = []
        with (
            BrowserSession(
                cdp_url=session.cdp_url,
                chrome_path=session.chrome_path,
                profile_dir=session.profile_dir,
            ) as browser,
            CdpClient(resolve_page_ws_url(browser.cdp_url)) as cdp,
        ):
            token = ensure_authenticated(cdp, interactive=session.interactive)
            for cid in conversation_ids:
                payload = fetch_conversation_raw(cdp, token, cid)

                def _fetch_res(
                    refs: tuple[ResourceRef, ...],
                    res_dir: Path,
                    _cid: str = cid,
                ) -> tuple[ResourceRecord, ...]:
                    return download_resources(cdp, token, _cid, refs, res_dir)

                results.append(
                    store.write_bundle(payload, out_dir, force=force, resource_fetcher=_fetch_res)
                )
        return tuple(results)
