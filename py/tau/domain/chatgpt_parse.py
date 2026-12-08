"""Trust-boundary parser: raw ChatGPT /backend-api/conversation JSON -> strict Conversation."""

from __future__ import annotations

import re
from typing import cast

from tau.contracts.chatgpt import (
    Citation,
    Conversation,
    ConversationSummary,
    MessageNode,
    ResourceRef,
)
from tau.domain.chatgpt import conversation_url

_SANDBOX_LINK_RE = re.compile(r"sandbox:(/[^\s)\"'>]+)")
_ASSET_POINTER_RE = re.compile(r"^(?:file-service|sediment)://(.+)$")


def _as_dict(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _as_list(value: object) -> list[object]:
    return cast(list[object], value) if isinstance(value, list) else []


def _as_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _as_float(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    return float(value) if isinstance(value, (int, float)) else None


def _extract_part(part: object, resources: list[ResourceRef], warnings: list[str]) -> str:
    if isinstance(part, str):
        return part
    part_dict = _as_dict(part)
    if not part_dict:
        return ""
    ctype = _as_str(part_dict.get("content_type")) or ""
    if ctype == "image_asset_pointer":
        pointer = _as_str(part_dict.get("asset_pointer")) or ""
        match = _ASSET_POINTER_RE.match(pointer)
        resources.append(
            ResourceRef(
                reference=pointer or "image_asset_pointer",
                kind="generated_image",
                file_id=match.group(1) if match else None,
                mime_type="image/png",
            )
        )
        return ""
    text = _as_str(part_dict.get("text"))
    if text is None and ctype:
        warnings.append(f"Non-text multimodal part encountered: {ctype}.")
    return text or ""


def _extract_attachments(metadata: dict[str, object]) -> list[ResourceRef]:
    refs: list[ResourceRef] = []
    for raw in _as_list(metadata.get("attachments")):
        att = _as_dict(raw)
        fid = _as_str(att.get("id"))
        name = _as_str(att.get("name"))
        mime = _as_str(att.get("mimeType")) or _as_str(att.get("mime_type"))
        refs.append(
            ResourceRef(
                reference=f"file-service://{fid}" if fid else (name or "attachment"),
                kind="upload",
                file_id=fid,
                filename=name,
                mime_type=mime,
            )
        )
    return refs


def _extract_citations(metadata: dict[str, object]) -> tuple[Citation, ...]:
    citations: list[Citation] = []
    seen: set[str] = set()
    for raw in _as_list(metadata.get("content_references")):
        item = _as_dict(raw)
        for sub_raw in _as_list(item.get("items")) or [item]:
            sub = _as_dict(sub_raw)
            url = _as_str(sub.get("url"))
            if url and url not in seen:
                seen.add(url)
                citations.append(
                    Citation(
                        title=_as_str(sub.get("title")) or url,
                        url=url,
                        marker=_as_str(item.get("matched_text")),
                    )
                )
    for raw in _as_list(metadata.get("citations")):
        cit = _as_dict(raw)
        meta = _as_dict(cit.get("metadata"))
        url = _as_str(meta.get("url")) or _as_str(cit.get("url"))
        if url and url not in seen:
            seen.add(url)
            citations.append(
                Citation(
                    title=_as_str(meta.get("title")) or _as_str(cit.get("title")) or url, url=url
                )
            )
    return tuple(citations)


def _extract_thoughts(content: dict[str, object]) -> str | None:
    thoughts = _as_list(content.get("thoughts"))
    if not thoughts:
        return _as_str(content.get("content"))
    chunks: list[str] = []
    for raw in thoughts:
        item = _as_dict(raw)
        summary = _as_str(item.get("summary"))
        body = _as_str(item.get("content"))
        if summary and body:
            chunks.append(f"**{summary}**\n{body}")
        elif body or summary:
            chunks.append(body or summary or "")
    return "\n\n".join(chunks) or None


def _parse_content(
    content: dict[str, object],
    resources: list[ResourceRef],
    warnings: list[str],
) -> tuple[str, str | None, tuple[str, ...]]:
    ctype = _as_str(content.get("content_type")) or "text"
    if ctype in {"thoughts", "reasoning_recap"}:
        return "", _extract_thoughts(content), ()
    if ctype in {"code", "execution_output", "tether_browsing_display"}:
        body = _as_str(content.get("text")) or _as_str(content.get("result")) or ""
        return "", None, (body,) if body else ()
    parts = [
        chunk
        for part in _as_list(content.get("parts"))
        if (chunk := _extract_part(part, resources, warnings))
    ]
    text = "\n\n".join(parts)
    if not text and ctype not in {"text", "multimodal_text", "user_editable_context"}:
        warnings.append(f"Unsupported or empty content_type encountered: {ctype}.")
    return text, None, ()


def _parse_node(node_id: str, raw_node: dict[str, object], warnings: list[str]) -> MessageNode:
    parent_id = _as_str(raw_node.get("parent"))
    children_ids = tuple(c for c in _as_list(raw_node.get("children")) if isinstance(c, str))
    raw_msg = _as_dict(raw_node.get("message"))
    if not raw_msg:
        return MessageNode(node_id=node_id, parent_id=parent_id, children_ids=children_ids)

    author = _as_dict(raw_msg.get("author"))
    metadata = _as_dict(raw_msg.get("metadata"))
    content = _as_dict(raw_msg.get("content"))
    resources = _extract_attachments(metadata)
    text, thinking, tool_outputs = _parse_content(content, resources, warnings)
    for match in _SANDBOX_LINK_RE.finditer(text):
        path = match.group(1)
        resources.append(
            ResourceRef(
                reference=f"sandbox:{path}",
                kind="sandbox_file",
                filename=path.rsplit("/", maxsplit=1)[-1] or None,
            )
        )
    return MessageNode(
        node_id=node_id,
        parent_id=parent_id,
        children_ids=children_ids,
        role=_as_str(author.get("role")) or "unknown",
        author_name=_as_str(author.get("name")),
        content_type=_as_str(content.get("content_type")) or "text",
        text=text,
        thinking=thinking,
        tool_outputs=tool_outputs,
        citations=_extract_citations(metadata),
        resources=tuple(resources),
        create_time=_as_float(raw_msg.get("create_time")),
        model_slug=_as_str(metadata.get("model_slug")),
        hidden=metadata.get("is_visually_hidden_from_conversation") is True,
    )


def parse_conversation_json(payload: dict[str, object]) -> Conversation:
    """Parse untrusted raw ChatGPT conversation JSON once at the adapter boundary."""
    conv_id = _as_str(payload.get("conversation_id")) or _as_str(payload.get("id"))
    if not conv_id:
        raise ValueError("Conversation payload is missing conversation_id/id.")
    mapping = _as_dict(payload.get("mapping"))
    warnings: list[str] = []
    nodes = tuple(_parse_node(nid, _as_dict(raw), warnings) for nid, raw in mapping.items())
    summary = ConversationSummary(
        id=conv_id,
        title=_as_str(payload.get("title")) or "Untitled",
        create_time=_as_float(payload.get("create_time")),
        update_time=_as_float(payload.get("update_time")),
        is_archived=bool(payload.get("is_archived", False)),
        url=conversation_url(conv_id),
    )
    return Conversation(
        summary=summary,
        current_node=_as_str(payload.get("current_node")),
        nodes=nodes,
        parse_warnings=tuple(warnings),
    )
