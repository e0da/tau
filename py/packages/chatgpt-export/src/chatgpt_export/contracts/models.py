"""Typed data contracts for chatgpt-export."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ResourceKind = Literal["upload", "generated_image", "sandbox_file", "attachment", "other"]
ResourceStatus = Literal["retrieved", "unavailable", "unsupported", "failed"]
CompletenessStatus = Literal["complete", "partial"]
ResourceCoverage = Literal["all_retrieved", "partial", "none_referenced", "not_verified"]


@dataclass(frozen=True, slots=True)
class Citation:
    """A web or document citation attached to a message."""

    title: str
    url: str
    marker: str | None = None


@dataclass(frozen=True, slots=True)
class ResourceRef:
    """Reference to a binary or external resource discovered in a conversation."""

    reference: str
    kind: ResourceKind
    file_id: str | None = None
    filename: str | None = None
    mime_type: str | None = None
    source_url: str | None = None


@dataclass(frozen=True, slots=True)
class ResourceRecord:
    """Disposition of a resource in the exported bundle manifest."""

    reference: str
    kind: ResourceKind
    status: ResourceStatus
    local_path: str | None = None
    sha256: str | None = None
    bytes: int | None = None
    content_type: str | None = None
    reason: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "reference": self.reference,
            "kind": self.kind,
            "status": self.status,
            "local_path": self.local_path,
            "sha256": self.sha256,
            "bytes": self.bytes,
            "content_type": self.content_type,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class FileDigest:
    """Integrity digest for a bundle file."""

    path: str
    sha256: str
    bytes: int

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "sha256": self.sha256,
            "bytes": self.bytes,
        }


@dataclass(frozen=True, slots=True)
class ConversationSummary:
    """Metadata summary for a ChatGPT conversation."""

    id: str
    title: str
    create_time: float | None
    update_time: float | None
    is_archived: bool
    url: str

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "title": self.title,
            "create_time": self.create_time,
            "update_time": self.update_time,
            "is_archived": self.is_archived,
            "url": self.url,
        }


@dataclass(frozen=True, slots=True)
class RenderedMessage:
    """Normalized message along the active branch of a conversation."""

    node_id: str
    role: str
    author_name: str | None
    content_type: str
    text: str
    thinking: str | None = None
    tool_outputs: tuple[str, ...] = ()
    citations: tuple[Citation, ...] = ()
    resources: tuple[ResourceRef, ...] = ()
    create_time: float | None = None
    model_slug: str | None = None


@dataclass(frozen=True, slots=True)
class ParsedConversation:
    """Result of parsing a raw ChatGPT conversation mapping payload."""

    summary: ConversationSummary
    active_messages: tuple[RenderedMessage, ...]
    total_mapping_nodes: int
    alternate_branches: int
    resources: tuple[ResourceRef, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Manifest:
    """Canonical manifest.json payload conforming to schemas/chatgpt-export-manifest.cue."""

    schema_version: Literal["1.0.0"]
    tool_version: str
    exported_at: str
    conversation: ConversationSummary
    completeness_status: CompletenessStatus
    active_branch_messages: int
    total_mapping_nodes: int
    alternate_branches: int
    resource_coverage: ResourceCoverage
    warnings: tuple[str, ...]
    capture_json: FileDigest
    transcript_md: FileDigest
    resources: tuple[ResourceRecord, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "tool_version": self.tool_version,
            "exported_at": self.exported_at,
            "conversation": self.conversation.to_dict(),
            "completeness": {
                "status": self.completeness_status,
                "active_branch_messages": self.active_branch_messages,
                "total_mapping_nodes": self.total_mapping_nodes,
                "alternate_branches": self.alternate_branches,
                "resource_coverage": self.resource_coverage,
                "warnings": list(self.warnings),
            },
            "files": {
                "capture_json": self.capture_json.to_dict(),
                "transcript_md": self.transcript_md.to_dict(),
            },
            "resources": [record.to_dict() for record in self.resources],
        }
