"""Pure parser for ChatGPT /backend-api/conversation/<id> payloads."""

from __future__ import annotations

import re
from typing import cast

from chatgpt_export.contracts.models import (
    Citation,
    ConversationSummary,
    ParsedConversation,
    RenderedMessage,
    ResourceRef,
)
from chatgpt_export.domain.identifiers import conversation_url

_SANDBOX_LINK_RE = re.compile(r"sandbox:(/[^\s)\"'>]+)")
_ASSET_POINTER_RE = re.compile(r"^(?:file-service|sediment)://(.+)$")


def _as_dict(value: object) -> dict[str, object]:
    if isinstance(value, dict):
        return cast(dict[str, object], value)
    return {}


def _as_list(value: object) -> list[object]:
    if isinstance(value, list):
        return cast(list[object], value)
    return []


def _as_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _as_float(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _count_alternate_branches(mapping: dict[str, object]) -> int:
    branches = 0
    for raw_node in mapping.values():
        node = _as_dict(raw_node)
        children = _as_list(node.get("children"))
        if len(children) > 1:
            branches += len(children) - 1
    return branches


def _walk_active_branch(
    mapping: dict[str, object],
    current_node: str | None,
) -> tuple[list[str], list[str]]:
    warnings: list[str] = []
    if not current_node or current_node not in mapping:
        warnings.append("Missing or unresolved current_node; active branch could not be traced.")
        return [], warnings

    visited: set[str] = set()
    chain: list[str] = []
    cursor: str | None = current_node
    while cursor is not None:
        if cursor not in mapping:
            warnings.append(f"Dangling parent node referenced in mapping: {cursor}.")
            break
        if cursor in visited:
            warnings.append(f"Cycle detected in conversation mapping at node {cursor}.")
            break
        visited.add(cursor)
        chain.append(cursor)
        parent = _as_dict(mapping[cursor]).get("parent")
        cursor = _as_str(parent)
    chain.reverse()
    return chain, warnings


def _extract_part_text_and_resources(
    part: object,
    resources: list[ResourceRef],
    warnings: list[str],
) -> str:
    if isinstance(part, str):
        return part
    part_dict = _as_dict(part)
    if not part_dict:
        return ""
    content_type = _as_str(part_dict.get("content_type")) or ""
    if content_type == "image_asset_pointer":
        pointer = _as_str(part_dict.get("asset_pointer")) or ""
        match = _ASSET_POINTER_RE.match(pointer)
        file_id = match.group(1) if match else None
        resources.append(
            ResourceRef(
                reference=pointer or "image_asset_pointer",
                kind="generated_image",
                file_id=file_id,
                mime_type="image/png",
            )
        )
        return ""
    text = _as_str(part_dict.get("text"))
    if text is None and content_type:
        warnings.append(f"Non-text multimodal part encountered: {content_type}.")
    return text or ""


def _extract_attachments(metadata: dict[str, object]) -> list[ResourceRef]:
    refs: list[ResourceRef] = []
    for raw_att in _as_list(metadata.get("attachments")):
        att = _as_dict(raw_att)
        file_id = _as_str(att.get("id"))
        name = _as_str(att.get("name"))
        mime_type = _as_str(att.get("mimeType")) or _as_str(att.get("mime_type"))
        ref_key = f"file-service://{file_id}" if file_id else (name or "attachment")
        refs.append(
            ResourceRef(
                reference=ref_key,
                kind="upload",
                file_id=file_id,
                filename=name,
                mime_type=mime_type,
            )
        )
    return refs


def _extract_sandbox_refs(text: str) -> list[ResourceRef]:
    refs: list[ResourceRef] = []
    for match in _SANDBOX_LINK_RE.finditer(text):
        path = match.group(1)
        filename = path.rsplit("/", maxsplit=1)[-1] or None
        refs.append(
            ResourceRef(
                reference=f"sandbox:{path}",
                kind="sandbox_file",
                filename=filename,
            )
        )
    return refs


def _extract_citations(metadata: dict[str, object]) -> tuple[Citation, ...]:
    citations: list[Citation] = []
    seen_urls: set[str] = set()
    for raw_item in _as_list(metadata.get("content_references")):
        item = _as_dict(raw_item)
        for raw_sub in _as_list(item.get("items")) or [item]:
            sub = _as_dict(raw_sub)
            url = _as_str(sub.get("url"))
            if url and url not in seen_urls:
                seen_urls.add(url)
                title = _as_str(sub.get("title")) or url
                marker = _as_str(item.get("matched_text"))
                citations.append(Citation(title=title, url=url, marker=marker))
    for raw_cit in _as_list(metadata.get("citations")):
        cit = _as_dict(raw_cit)
        cit_meta = _as_dict(cit.get("metadata"))
        url = _as_str(cit_meta.get("url")) or _as_str(cit.get("url"))
        if url and url not in seen_urls:
            seen_urls.add(url)
            title = _as_str(cit_meta.get("title")) or _as_str(cit.get("title")) or url
            citations.append(Citation(title=title, url=url))
    return tuple(citations)


def _extract_thoughts(content: dict[str, object]) -> str | None:
    thoughts = _as_list(content.get("thoughts"))
    if thoughts:
        chunks: list[str] = []
        for item in thoughts:
            thought_dict = _as_dict(item)
            summary = _as_str(thought_dict.get("summary"))
            body = _as_str(thought_dict.get("content"))
            if summary and body:
                chunks.append(f"**{summary}**\n{body}")
            elif body or summary:
                chunks.append(body or summary or "")
        return "\n\n".join(chunks) or None
    return _as_str(content.get("content"))


def _parse_message_content(
    content: dict[str, object],
    resources: list[ResourceRef],
    warnings: list[str],
) -> tuple[str, str | None, tuple[str, ...]]:
    content_type = _as_str(content.get("content_type")) or "text"
    if content_type in {"thoughts", "reasoning_recap"}:
        return "", _extract_thoughts(content), ()
    if content_type in {"code", "execution_output", "tether_browsing_display"}:
        body = _as_str(content.get("text")) or _as_str(content.get("result")) or ""
        return "", None, (body,) if body else ()
    parts = _as_list(content.get("parts"))
    rendered_parts = [
        chunk
        for part in parts
        if (chunk := _extract_part_text_and_resources(part, resources, warnings))
    ]
    text = "\n\n".join(rendered_parts)
    if not text and content_type not in {"text", "multimodal_text", "user_editable_context"}:
        warnings.append(f"Unsupported or empty content_type encountered: {content_type}.")
    return text, None, ()


def _parse_node_message(
    node_id: str,
    raw_message: dict[str, object],
    warnings: list[str],
) -> RenderedMessage | None:
    author = _as_dict(raw_message.get("author"))
    role = _as_str(author.get("role")) or "unknown"
    metadata = _as_dict(raw_message.get("metadata"))
    if metadata.get("is_visually_hidden_from_conversation") is True:
        return None

    content = _as_dict(raw_message.get("content"))
    content_type = _as_str(content.get("content_type")) or "text"
    resources = _extract_attachments(metadata)
    text, thinking, tool_outputs = _parse_message_content(content, resources, warnings)
    resources.extend(_extract_sandbox_refs(text))

    if role == "system" and not text and not thinking and not tool_outputs:
        return None
    if not text and not thinking and not tool_outputs and not resources:
        return None

    return RenderedMessage(
        node_id=node_id,
        role=role,
        author_name=_as_str(author.get("name")),
        content_type=content_type,
        text=text,
        thinking=thinking,
        tool_outputs=tool_outputs,
        citations=_extract_citations(metadata),
        resources=tuple(resources),
        create_time=_as_float(raw_message.get("create_time")),
        model_slug=_as_str(metadata.get("model_slug")),
    )


def _dedupe_resources(messages: list[RenderedMessage]) -> tuple[ResourceRef, ...]:
    seen: set[str] = set()
    ordered: list[ResourceRef] = []
    for msg in messages:
        for ref in msg.resources:
            if ref.reference not in seen:
                seen.add(ref.reference)
                ordered.append(ref)
    return tuple(ordered)


def parse_conversation_payload(payload: dict[str, object]) -> ParsedConversation:
    """Parse a raw ChatGPT conversation JSON payload into a normalized domain model."""
    conv_id = _as_str(payload.get("conversation_id")) or _as_str(payload.get("id"))
    if not conv_id:
        raise ValueError("Conversation payload is missing conversation_id/id.")

    title = _as_str(payload.get("title")) or "Untitled"
    mapping = _as_dict(payload.get("mapping"))
    current_node = _as_str(payload.get("current_node"))
    active_ids, warnings = _walk_active_branch(mapping, current_node)

    messages: list[RenderedMessage] = []
    for node_id in active_ids:
        raw_msg = _as_dict(_as_dict(mapping[node_id]).get("message"))
        if not raw_msg:
            continue
        parsed = _parse_node_message(node_id, raw_msg, warnings)
        if parsed is not None:
            messages.append(parsed)

    summary = ConversationSummary(
        id=conv_id,
        title=title,
        create_time=_as_float(payload.get("create_time")),
        update_time=_as_float(payload.get("update_time")),
        is_archived=bool(payload.get("is_archived", False)),
        url=conversation_url(conv_id),
    )
    return ParsedConversation(
        summary=summary,
        active_messages=tuple(messages),
        total_mapping_nodes=len(mapping),
        alternate_branches=_count_alternate_branches(mapping),
        resources=_dedupe_resources(messages),
        warnings=tuple(warnings),
    )
