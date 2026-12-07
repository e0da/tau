"""Pure deep domain module for ChatGPT conversation linearization, rendering, and manifests."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime

from tau.contracts.chatgpt import (
    Citation,
    CompletenessStatus,
    Conversation,
    FileDigest,
    LinearizedConversation,
    Manifest,
    MessageNode,
    ResourceCoverage,
    ResourceRecord,
    ResourceRef,
)

_CONVERSATION_URL_RE = re.compile(
    r"^https?://(?:chatgpt\.com|chat\.openai\.com)/(?:g/[^/]+/)?c/([A-Za-z0-9_-]{8,})(?:[/?#].*)?$"
)
_SHARE_URL_RE = re.compile(r"^https?://(?:chatgpt\.com|chat\.openai\.com)/share/")
_BARE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,}$")
_NON_SLUG_RE = re.compile(r"[^a-z0-9]+")
_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif")


def parse_conversation_id(target: str) -> str:
    """Extract a private ChatGPT conversation ID from a URL or bare ID."""
    cleaned = target.strip()
    if not cleaned:
        raise ValueError("Conversation target must not be empty.")
    if _SHARE_URL_RE.match(cleaned):
        raise ValueError(
            "Public /share/ URLs are not private conversation IDs; "
            "pass a https://chatgpt.com/c/<id> link or bare conversation ID."
        )
    url_match = _CONVERSATION_URL_RE.match(cleaned)
    if url_match:
        return url_match.group(1)
    if _BARE_ID_RE.match(cleaned):
        return cleaned
    raise ValueError(f"Unrecognized ChatGPT conversation URL or ID: {target!r}")


def conversation_url(conversation_id: str) -> str:
    return f"https://chatgpt.com/c/{conversation_id}"


def slugify_title(title: str, max_len: int = 48) -> str:
    slug = _NON_SLUG_RE.sub("-", title.lower()).strip("-")
    if not slug:
        return "untitled"
    if len(slug) <= max_len:
        return slug
    return slug[:max_len].rstrip("-") or "untitled"


def bundle_dir_name(
    conversation_id: str,
    title: str,
    timestamp: float | None,
    fallback_date: str,
) -> str:
    date_part = (
        datetime.fromtimestamp(timestamp, tz=UTC).strftime("%Y-%m-%d")
        if timestamp is not None
        else fallback_date
    )
    return f"{date_part}-{slugify_title(title)}-{conversation_id[:8].lower()}"


def _is_visible_message(node: MessageNode) -> bool:
    if node.hidden or node.role is None:
        return False
    has_payload = bool(node.text or node.thinking or node.tool_outputs or node.resources)
    if node.role == "system" and not has_payload:
        return False
    return has_payload


def _dedupe_resources(chain: list[MessageNode]) -> tuple[ResourceRef, ...]:
    seen: set[str] = set()
    ordered: list[ResourceRef] = []
    for msg in chain:
        for ref in msg.resources:
            if ref.reference not in seen:
                seen.add(ref.reference)
                ordered.append(ref)
    return tuple(ordered)


def linearize_conversation(conv: Conversation) -> LinearizedConversation:
    """Walk the active branch chronologically, counting branches and deduplicating refs."""
    index = {node.node_id: node for node in conv.nodes}
    warnings = list(conv.parse_warnings)
    chain: list[MessageNode] = []

    if not conv.current_node or conv.current_node not in index:
        warnings.append("Missing or unresolved current_node; active branch could not be traced.")
    else:
        visited: set[str] = set()
        cursor: str | None = conv.current_node
        while cursor is not None:
            if cursor not in index:
                warnings.append(f"Dangling parent node referenced in mapping: {cursor}.")
                break
            if cursor in visited:
                warnings.append(f"Cycle detected in conversation mapping at node {cursor}.")
                break
            visited.add(cursor)
            node = index[cursor]
            if _is_visible_message(node):
                chain.append(node)
            cursor = node.parent_id
        chain.reverse()

    alt_branches = sum(max(0, len(node.children_ids) - 1) for node in conv.nodes)
    return LinearizedConversation(
        summary=conv.summary,
        active_messages=tuple(chain),
        total_mapping_nodes=len(conv.nodes),
        alternate_branches=alt_branches,
        resources=_dedupe_resources(chain),
        warnings=tuple(warnings),
    )


def _role_heading(msg: MessageNode) -> str:
    role = msg.role or "unknown"
    label = f"Tool ({msg.author_name})" if role == "tool" and msg.author_name else role.capitalize()
    meta: list[str] = []
    if msg.model_slug:
        meta.append(msg.model_slug)
    if msg.create_time is not None:
        meta.append(
            datetime.fromtimestamp(msg.create_time, tz=UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
        )
    return f"## {label} ({' · '.join(meta)})" if meta else f"## {label}"


def _render_resource_line(ref: ResourceRef, record: ResourceRecord | None) -> str:
    display = ref.filename or ref.reference
    if record is not None and record.status == "retrieved" and record.local_path:
        is_image = ref.kind == "generated_image" or record.local_path.lower().endswith(
            _IMAGE_EXTENSIONS
        )
        if is_image:
            return f"![{display}]({record.local_path})"
        return f"- Attachment: [{display}]({record.local_path})"
    reason = record.reason if record and record.reason else "not retrieved"
    return f"- Resource unavailable (`{display}`): {reason}"


def _render_message_lines(
    msg: MessageNode,
    res_index: dict[str, ResourceRecord],
    all_citations: list[Citation],
    cit_nums: dict[str, int],
) -> list[str]:
    lines: list[str] = [_role_heading(msg)]
    if msg.thinking:
        lines.append(f"<details>\n<summary>Reasoning</summary>\n\n{msg.thinking}\n\n</details>")
    for out in msg.tool_outputs:
        lines.append(f"<details>\n<summary>Tool output</summary>\n\n```\n{out}\n```\n\n</details>")
    if msg.text:
        lines.append(msg.text)
    lines.extend(_render_resource_line(ref, res_index.get(ref.reference)) for ref in msg.resources)
    if msg.citations:
        markers: list[str] = []
        for cit in msg.citations:
            if cit.url not in cit_nums:
                all_citations.append(cit)
                cit_nums[cit.url] = len(all_citations)
            markers.append(f"[^{cit_nums[cit.url]}]")
        lines.append("Sources: " + " ".join(markers))
    lines.append("")
    return lines


def render_transcript_markdown(
    conversation: LinearizedConversation,
    resource_records: tuple[ResourceRecord, ...],
    exported_at: str,
) -> str:
    """Render a LinearizedConversation into deterministic chronological Markdown."""
    res_index = {rec.reference: rec for rec in resource_records}
    lines: list[str] = [
        "---",
        f'conversation_id: "{conversation.summary.id}"',
        f"title: {json.dumps(conversation.summary.title, ensure_ascii=False)}",
        f'url: "{conversation.summary.url}"',
        f'exported_at: "{exported_at}"',
        f"active_branch_messages: {len(conversation.active_messages)}",
        f"alternate_branches: {conversation.alternate_branches}",
        "---",
        "",
        f"# {conversation.summary.title}",
        "",
    ]
    all_citations: list[Citation] = []
    cit_nums: dict[str, int] = {}
    for msg in conversation.active_messages:
        lines.extend(_render_message_lines(msg, res_index, all_citations, cit_nums))

    if all_citations:
        lines.extend(["---", ""])
        lines.extend(f"[^{i}]: [{c.title}]({c.url})" for i, c in enumerate(all_citations, start=1))
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_manifest(
    *,
    tool_version: str,
    exported_at: str,
    conversation: LinearizedConversation,
    capture_bytes: bytes,
    transcript_bytes: bytes,
    resources: tuple[ResourceRecord, ...],
) -> Manifest:
    coverage: ResourceCoverage = (
        "none_referenced"
        if not resources
        else ("all_retrieved" if all(r.status == "retrieved" for r in resources) else "partial")
    )
    status: CompletenessStatus = (
        "partial"
        if conversation.warnings or any(r.status != "retrieved" for r in resources)
        else "complete"
    )
    return Manifest(
        schema_version="1.0.0",
        tool_version=tool_version,
        exported_at=exported_at,
        conversation=conversation.summary,
        completeness_status=status,
        active_branch_messages=len(conversation.active_messages),
        total_mapping_nodes=conversation.total_mapping_nodes,
        alternate_branches=conversation.alternate_branches,
        resource_coverage=coverage,
        warnings=conversation.warnings,
        capture_json=FileDigest("capture.json", sha256_bytes(capture_bytes), len(capture_bytes)),
        transcript_md=FileDigest(
            "transcript.md", sha256_bytes(transcript_bytes), len(transcript_bytes)
        ),
        resources=resources,
    )
