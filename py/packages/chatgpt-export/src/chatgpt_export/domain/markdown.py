"""Pure chronological Markdown renderer for ChatGPT conversations."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from chatgpt_export.contracts.models import (
    Citation,
    ParsedConversation,
    RenderedMessage,
    ResourceRecord,
    ResourceRef,
)

_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif")


def _format_timestamp(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def _role_heading(msg: RenderedMessage) -> str:
    label = msg.role.capitalize()
    if msg.role == "tool" and msg.author_name:
        label = f"Tool ({msg.author_name})"
    meta: list[str] = []
    if msg.model_slug:
        meta.append(msg.model_slug)
    ts = _format_timestamp(msg.create_time)
    if ts:
        meta.append(ts)
    if meta:
        return f"## {label} ({' · '.join(meta)})"
    return f"## {label}"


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


def _render_message_blocks(
    msg: RenderedMessage,
    resource_index: dict[str, ResourceRecord],
    all_citations: list[Citation],
    citation_numbers: dict[str, int],
) -> list[str]:
    blocks: list[str] = [_role_heading(msg)]
    if msg.thinking:
        blocks.append(f"<details>\n<summary>Reasoning</summary>\n\n{msg.thinking}\n\n</details>")
    for output in msg.tool_outputs:
        blocks.append(
            f"<details>\n<summary>Tool output</summary>\n\n```\n{output}\n```\n\n</details>"
        )
    if msg.text:
        blocks.append(msg.text)
    for ref in msg.resources:
        blocks.append(_render_resource_line(ref, resource_index.get(ref.reference)))
    if msg.citations:
        refs_line: list[str] = []
        for cit in msg.citations:
            if cit.url not in citation_numbers:
                all_citations.append(cit)
                citation_numbers[cit.url] = len(all_citations)
            refs_line.append(f"[^{citation_numbers[cit.url]}]")
        blocks.append("Sources: " + " ".join(refs_line))
    return blocks


def render_transcript_markdown(
    conversation: ParsedConversation,
    resource_records: tuple[ResourceRecord, ...],
    exported_at: str,
) -> str:
    """Render a ParsedConversation into deterministic chronological Markdown."""
    resource_index = {rec.reference: rec for rec in resource_records}
    safe_title = json.dumps(conversation.summary.title, ensure_ascii=False)
    lines: list[str] = [
        "---",
        f'conversation_id: "{conversation.summary.id}"',
        f"title: {safe_title}",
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
    citation_numbers: dict[str, int] = {}
    for msg in conversation.active_messages:
        lines.extend(_render_message_blocks(msg, resource_index, all_citations, citation_numbers))
        lines.append("")

    if all_citations:
        lines.append("---")
        lines.append("")
        for idx, cit in enumerate(all_citations, start=1):
            lines.append(f"[^{idx}]: [{cit.title}]({cit.url})")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"
