"""Atomic filesystem bundler for ChatGPT exports."""

from __future__ import annotations

import json
import shutil
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from tau import __version__
from tau.adapters.cdp import default_output_dir
from tau.adapters.chatgpt_parse import parse_conversation_json
from tau.contracts.chatgpt import ExportResult, Manifest, ResourceRecord, ResourceRef
from tau.domain.chatgpt import (
    build_manifest,
    bundle_dir_name,
    linearize_conversation,
    render_transcript_markdown,
)

ResourceFetcher = Callable[[tuple[ResourceRef, ...], Path], tuple[ResourceRecord, ...]]


def _offline_records(refs: tuple[ResourceRef, ...], _dir: Path) -> tuple[ResourceRecord, ...]:
    return tuple(
        ResourceRecord(
            reference=ref.reference,
            kind=ref.kind,
            status="unavailable",
            reason="offline re-bundle; binary resources not fetched",
        )
        for ref in refs
    )


def write_bundle_atomic(
    *,
    payload: dict[str, object],
    out_dir: Path,
    force: bool = False,
    resource_fetcher: ResourceFetcher | None = None,
    exported_at: str | None = None,
) -> tuple[Path, Manifest]:
    """Stage a complete immutable bundle in a temp dir and swap atomically on success."""
    timestamp_iso = exported_at or datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    linearized = linearize_conversation(parse_conversation_json(payload))
    target_name = bundle_dir_name(
        linearized.summary.id,
        linearized.summary.title,
        linearized.summary.create_time,
        timestamp_iso[:10],
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    target_dir = out_dir / target_name
    if target_dir.exists() and not force:
        raise FileExistsError(f"Bundle directory already exists: {target_dir}. Pass --force.")

    staging = Path(tempfile.mkdtemp(prefix=f".staging-{linearized.summary.id[:8]}-", dir=out_dir))
    try:
        capture_bytes = (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        (staging / "capture.json").write_bytes(capture_bytes)

        records = (resource_fetcher or _offline_records)(
            linearized.resources, staging / "resources"
        )
        transcript_bytes = render_transcript_markdown(
            linearized, records, exported_at=timestamp_iso
        ).encode("utf-8")
        (staging / "transcript.md").write_bytes(transcript_bytes)

        manifest = build_manifest(
            tool_version=__version__,
            exported_at=timestamp_iso,
            conversation=linearized,
            capture_bytes=capture_bytes,
            transcript_bytes=transcript_bytes,
            resources=records,
        )
        (staging / "manifest.json").write_bytes(
            (json.dumps(manifest.to_dict(), indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        )

        backup_dir: Path | None = None
        if target_dir.exists() and force:
            backup_dir = out_dir / f".backup-{linearized.summary.id[:8]}-{staging.name}"
            target_dir.rename(backup_dir)
        try:
            staging.rename(target_dir)
        except BaseException:
            if backup_dir is not None and backup_dir.exists() and not target_dir.exists():
                backup_dir.rename(target_dir)
            raise
        if backup_dir is not None:
            shutil.rmtree(backup_dir, ignore_errors=True)
        return target_dir, manifest
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def bundle_from_capture_file(
    capture_path: Path,
    out_dir: Path,
    *,
    force: bool = False,
) -> tuple[Path, Manifest]:
    raw = json.loads(capture_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Expected JSON object in {capture_path}")
    return write_bundle_atomic(payload=cast(dict[str, object], raw), out_dir=out_dir, force=force)


class FsBundleStore:
    """Default `BundleStore` backed by the local filesystem."""

    def default_output_dir(self) -> Path:
        return default_output_dir()

    def write_bundle(
        self,
        payload: dict[str, Any],
        out_dir: Path,
        *,
        force: bool = False,
        resource_fetcher: Callable[[tuple[ResourceRef, ...], Path], tuple[ResourceRecord, ...]]
        | None = None,
    ) -> ExportResult:
        bundle_path, manifest = write_bundle_atomic(
            payload=payload, out_dir=out_dir, force=force, resource_fetcher=resource_fetcher
        )
        return ExportResult(bundle_path=bundle_path, manifest=manifest)

    def bundle_from_capture(
        self, capture_json: Path, out_dir: Path, *, force: bool = False
    ) -> ExportResult:
        bundle_path, manifest = bundle_from_capture_file(capture_json, out_dir, force=force)
        return ExportResult(bundle_path=bundle_path, manifest=manifest)
