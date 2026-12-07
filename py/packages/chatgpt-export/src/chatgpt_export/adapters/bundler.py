"""Atomic filesystem bundler for chatgpt-export."""

from __future__ import annotations

import json
import shutil
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from chatgpt_export import __version__
from chatgpt_export.contracts.models import Manifest, ResourceRecord, ResourceRef
from chatgpt_export.domain.conversation import parse_conversation_payload
from chatgpt_export.domain.identifiers import bundle_dir_name
from chatgpt_export.domain.manifest import build_manifest
from chatgpt_export.domain.markdown import render_transcript_markdown

ResourceFetcher = Callable[[tuple[ResourceRef, ...], Path], tuple[ResourceRecord, ...]]


def _utc_now_iso() -> str:
    return datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _offline_resource_records(
    refs: tuple[ResourceRef, ...],
    _dir: Path,
) -> tuple[ResourceRecord, ...]:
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
    """Stage a complete immutable bundle in a temp dir and move atomically on success."""
    timestamp_iso = exported_at or _utc_now_iso()
    fallback_date = timestamp_iso[:10]
    parsed = parse_conversation_payload(payload)
    target_name = bundle_dir_name(
        parsed.summary.id,
        parsed.summary.title,
        parsed.summary.create_time,
        fallback_date,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    target_dir = out_dir / target_name
    if target_dir.exists() and not force:
        raise FileExistsError(
            f"Bundle directory already exists: {target_dir}. Pass --force to overwrite."
        )

    staging_dir = Path(tempfile.mkdtemp(prefix=f".staging-{parsed.summary.id[:8]}-", dir=out_dir))
    try:
        capture_bytes = (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        (staging_dir / "capture.json").write_bytes(capture_bytes)

        fetcher = resource_fetcher or _offline_resource_records
        records = fetcher(parsed.resources, staging_dir / "resources")

        transcript_text = render_transcript_markdown(parsed, records, exported_at=timestamp_iso)
        transcript_bytes = transcript_text.encode("utf-8")
        (staging_dir / "transcript.md").write_bytes(transcript_bytes)

        manifest = build_manifest(
            tool_version=__version__,
            exported_at=timestamp_iso,
            conversation=parsed,
            capture_bytes=capture_bytes,
            transcript_bytes=transcript_bytes,
            resources=records,
        )
        manifest_bytes = (
            json.dumps(manifest.to_dict(), indent=2, ensure_ascii=False) + "\n"
        ).encode("utf-8")
        (staging_dir / "manifest.json").write_bytes(manifest_bytes)

        backup_dir: Path | None = None
        if target_dir.exists() and force:
            backup_dir = out_dir / f".backup-{parsed.summary.id[:8]}-{staging_dir.name}"
            target_dir.rename(backup_dir)
        try:
            staging_dir.rename(target_dir)
        except BaseException:
            if backup_dir is not None and backup_dir.exists() and not target_dir.exists():
                backup_dir.rename(target_dir)
            raise
        if backup_dir is not None:
            shutil.rmtree(backup_dir, ignore_errors=True)
        return target_dir, manifest
    except BaseException:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise


def bundle_from_capture_file(
    capture_path: Path,
    out_dir: Path,
    *,
    force: bool = False,
) -> tuple[Path, Manifest]:
    """Offline re-bundle a previously saved capture.json into an immutable bundle."""
    raw = json.loads(capture_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Expected JSON object in {capture_path}")
    return write_bundle_atomic(
        payload=cast(dict[str, object], raw),
        out_dir=out_dir,
        force=force,
    )
