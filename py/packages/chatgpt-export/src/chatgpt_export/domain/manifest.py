"""Pure manifest assembly and integrity digest helpers."""

from __future__ import annotations

import hashlib

from chatgpt_export.contracts.models import (
    CompletenessStatus,
    FileDigest,
    Manifest,
    ParsedConversation,
    ResourceCoverage,
    ResourceRecord,
)


def sha256_bytes(data: bytes) -> str:
    """Compute lowercase hexadecimal SHA-256 digest of bytes."""
    return hashlib.sha256(data).hexdigest()


def file_digest(path: str, data: bytes) -> FileDigest:
    """Build a FileDigest for a bundle-relative file path and its bytes."""
    return FileDigest(path=path, sha256=sha256_bytes(data), bytes=len(data))


def _compute_resource_coverage(resources: tuple[ResourceRecord, ...]) -> ResourceCoverage:
    if not resources:
        return "none_referenced"
    if all(rec.status == "retrieved" for rec in resources):
        return "all_retrieved"
    return "partial"


def _compute_completeness(
    warnings: tuple[str, ...],
    resources: tuple[ResourceRecord, ...],
) -> CompletenessStatus:
    if warnings:
        return "partial"
    if any(rec.status != "retrieved" for rec in resources):
        return "partial"
    return "complete"


def build_manifest(
    *,
    tool_version: str,
    exported_at: str,
    conversation: ParsedConversation,
    capture_bytes: bytes,
    transcript_bytes: bytes,
    resources: tuple[ResourceRecord, ...],
) -> Manifest:
    """Assemble the canonical manifest.json domain object."""
    return Manifest(
        schema_version="1.0.0",
        tool_version=tool_version,
        exported_at=exported_at,
        conversation=conversation.summary,
        completeness_status=_compute_completeness(conversation.warnings, resources),
        active_branch_messages=len(conversation.active_messages),
        total_mapping_nodes=conversation.total_mapping_nodes,
        alternate_branches=conversation.alternate_branches,
        resource_coverage=_compute_resource_coverage(resources),
        warnings=conversation.warnings,
        capture_json=file_digest("capture.json", capture_bytes),
        transcript_md=file_digest("transcript.md", transcript_bytes),
        resources=resources,
    )
