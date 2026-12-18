"""Dashboard actions (`dashboard.publish`): validate and atomically write tracked-state records."""

from __future__ import annotations

from pathlib import Path

from tau.adapters.dashboard_fs import CueDashboardValidator, FsDashboardStateWriter
from tau.contracts.dashboard import (
    DashboardPublishError,
    DashboardRecordValidator,
    DashboardStateWriter,
    PublishResult,
)
from tau.domain.dashboard import (
    apply_merge_patch,
    parse_key,
    parse_record_stream,
    parse_snapshot,
)


def publish(
    raw: str,
    *,
    state_dir: Path | None = None,
    snapshot: str | None = None,
    validator: DashboardRecordValidator | None = None,
    writer: DashboardStateWriter | None = None,
) -> PublishResult:
    """Validate JSON/JSONL records and atomically write (or delete) them in dashboard state.

    When `snapshot` (`<source>/<kind>`) is set, validates the entire batch first, writes every
    record for that `(source, kind)`, and removes any previously stored records for that exact
    `(source, kind)` absent from stdin without touching other sources or kinds.
    """
    records = parse_record_stream(raw)
    resolved_writer = writer or FsDashboardStateWriter.from_env(state_dir)
    resolved_validator = validator or CueDashboardValidator()

    if snapshot is not None:
        return _publish_snapshot(records, snapshot, resolved_validator, resolved_writer)

    written = 0
    deleted = 0
    for record in records:
        kind, record_id = parse_key(record.get("key"))
        key = f"{kind}/{record_id}"
        if record.get("deleted") is True:
            resolved_writer.delete(key)
            deleted += 1
        else:
            merged = apply_merge_patch(resolved_writer.read(key), record)
            resolved_validator.validate(merged)
            resolved_writer.write(key, merged)
            written += 1

    return PublishResult(written=written, deleted=deleted)


def _publish_snapshot(
    records: list[dict[str, object]],
    snapshot: str,
    validator: DashboardRecordValidator,
    writer: DashboardStateWriter,
) -> PublishResult:
    snap_source, snap_kind = parse_snapshot(snapshot)

    validated: list[tuple[str, dict[str, object]]] = []
    seen_keys: set[str] = set()
    for record in records:
        kind, record_id = parse_key(record.get("key"))
        if kind != snap_kind:
            raise DashboardPublishError(
                f"record {kind}/{record_id} does not match --snapshot kind {snap_kind!r}"
            )
        if record.get("source") != snap_source:
            raise DashboardPublishError(
                f"record {kind}/{record_id} source {record.get('source')!r} "
                f"does not match --snapshot source {snap_source!r}"
            )
        key = f"{kind}/{record_id}"
        validator.validate(record)
        validated.append((key, record))
        seen_keys.add(key)

    for key, record in validated:
        writer.write(key, record)

    deleted = 0
    for existing_key in writer.list_keys(snap_kind):
        if existing_key in seen_keys:
            continue
        existing = writer.read(existing_key)
        if existing is not None and existing.get("source") == snap_source:
            writer.delete(existing_key)
            deleted += 1

    return PublishResult(written=len(validated), deleted=deleted)
