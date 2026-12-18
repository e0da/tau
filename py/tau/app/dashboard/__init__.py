"""Dashboard actions (`dashboard.publish`): validate and atomically write tracked-state records."""

from __future__ import annotations

from pathlib import Path

from tau.adapters.dashboard_fs import CueDashboardValidator, FsDashboardStateWriter
from tau.contracts.dashboard import (
    DashboardRecordValidator,
    DashboardStateWriter,
    PublishResult,
)
from tau.domain.dashboard import apply_merge_patch, parse_key, parse_record_stream


def publish(
    raw: str,
    *,
    state_dir: Path | None = None,
    validator: DashboardRecordValidator | None = None,
    writer: DashboardStateWriter | None = None,
) -> PublishResult:
    """Validate JSON/JSONL records and atomically write (or delete) them in dashboard state."""
    records = parse_record_stream(raw)
    resolved_writer = writer or FsDashboardStateWriter.from_env(state_dir)
    resolved_validator = validator or CueDashboardValidator()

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
