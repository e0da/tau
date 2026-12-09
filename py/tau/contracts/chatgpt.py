"""Typed contracts, ports, and errors for ChatGPT export."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

ResourceKind = Literal["upload", "generated_image", "sandbox_file", "attachment", "other"]
ResourceStatus = Literal["retrieved", "unavailable", "unsupported", "failed"]
CompletenessStatus = Literal["complete", "partial"]
ResourceCoverage = Literal["all_retrieved", "partial", "none_referenced", "not_verified"]


class AuthRequiredError(RuntimeError):
    """Raised when the browser session is not authenticated to ChatGPT."""


class CdpError(RuntimeError):
    """Raised when a Chrome DevTools Protocol command or JS evaluation fails."""


class AmbiguousMatchError(LookupError):
    """Raised when a search query matches multiple conversations without a selector."""

    def __init__(self, matches: tuple[ConversationSummary, ...]) -> None:
        self.matches = matches
        super().__init__("Multiple conversations matched; pass an explicit ID or run on a TTY.")


@dataclass(frozen=True, slots=True)
class SessionConfig:
    """Connection and interaction settings for a ChatGPT browser session."""

    cdp_url: str | None = None
    chrome_path: str | None = None
    profile_dir: Path | None = None
    interactive: bool = False


@dataclass(frozen=True, slots=True)
class ExportRequest:
    """Typed parameters for exporting one or more ChatGPT conversations."""

    targets: tuple[str, ...] = ()
    out_dir: Path | None = None
    force: bool = False
    query: str | None = None
    archived: bool = False


@dataclass(frozen=True, slots=True)
class ExportResult:
    """Result of exporting or bundling a single ChatGPT conversation."""

    bundle_path: Path
    manifest: Manifest

    def to_dict(self) -> dict[str, object]:
        return {"bundle_path": str(self.bundle_path), "manifest": self.manifest.to_dict()}


class PageEvaluator(Protocol):
    """Port for executing authenticated page-context operations in a browser tab."""

    def navigate(self, url: str, wait_s: float = 1.5) -> None: ...
    def evaluate_json(self, expression: str) -> object: ...


@dataclass(frozen=True, slots=True)
class Citation:
    title: str
    url: str
    marker: str | None = None


@dataclass(frozen=True, slots=True)
class ResourceRef:
    reference: str
    kind: ResourceKind
    file_id: str | None = None
    filename: str | None = None
    mime_type: str | None = None


@dataclass(frozen=True, slots=True)
class ResourceRecord:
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
    path: str
    sha256: str
    bytes: int

    def to_dict(self) -> dict[str, object]:
        return {"path": self.path, "sha256": self.sha256, "bytes": self.bytes}


@dataclass(frozen=True, slots=True)
class ConversationSummary:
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
class MessageNode:
    """Typed node parsed once at the trust boundary from ChatGPT's mapping DAG."""

    node_id: str
    parent_id: str | None
    children_ids: tuple[str, ...]
    role: str | None = None
    author_name: str | None = None
    content_type: str = "text"
    text: str = ""
    thinking: str | None = None
    tool_outputs: tuple[str, ...] = ()
    citations: tuple[Citation, ...] = ()
    resources: tuple[ResourceRef, ...] = ()
    create_time: float | None = None
    model_slug: str | None = None
    hidden: bool = False


@dataclass(frozen=True, slots=True)
class Conversation:
    """Typed conversation DAG parsed once at the adapter trust boundary."""

    summary: ConversationSummary
    current_node: str | None
    nodes: tuple[MessageNode, ...]
    parse_warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class LinearizedConversation:
    """Active-branch view of a Conversation ready for rendering and bundling."""

    summary: ConversationSummary
    active_messages: tuple[MessageNode, ...]
    total_mapping_nodes: int
    alternate_branches: int
    resources: tuple[ResourceRef, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Manifest:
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
            "resources": [rec.to_dict() for rec in self.resources],
        }


class BundleStore(Protocol):
    """Outbound port for writing and re-bundling ChatGPT conversation bundles."""

    def default_output_dir(self) -> Path: ...

    def write_bundle(
        self,
        payload: dict[str, Any],
        out_dir: Path,
        *,
        force: bool = False,
        resource_fetcher: Callable[[tuple[ResourceRef, ...], Path], tuple[ResourceRecord, ...]]
        | None = None,
    ) -> ExportResult: ...

    def bundle_from_capture(
        self, capture_json: Path, out_dir: Path, *, force: bool = False
    ) -> ExportResult: ...


class ChatGptClient(Protocol):
    """Outbound port for authenticating with and reading conversations from ChatGPT."""

    def login(self, session: SessionConfig) -> bool: ...

    def list_conversations(
        self, session: SessionConfig, *, archived: bool = False, limit: int = 50
    ) -> list[ConversationSummary]: ...

    def export_conversations(
        self,
        session: SessionConfig,
        conversation_ids: tuple[str, ...],
        out_dir: Path,
        store: BundleStore,
        *,
        force: bool = False,
    ) -> tuple[ExportResult, ...]: ...
