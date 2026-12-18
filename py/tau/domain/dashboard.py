"""Pure parsing and key-validation helpers for Live Dashboard state records."""

from __future__ import annotations

import json
import re
from typing import cast

from tau.contracts.dashboard import DashboardPublishError

_KEY_RE = re.compile(r"^(decision|pr|bug)/([A-Za-z0-9._-]+)$")
_VALID_KINDS = frozenset({"decision", "pr", "bug"})


def parse_snapshot(spec: str) -> tuple[str, str]:
    """Parse `<source>/<kind>` for `--snapshot`."""
    source, sep, kind = spec.rpartition("/")
    if not sep or not source or kind not in _VALID_KINDS:
        raise DashboardPublishError(
            f"invalid --snapshot {spec!r}: expected '<source>/<decision|pr|bug>'"
        )
    return source, kind


def parse_key(key: object) -> tuple[str, str]:
    """Validate `<kind>/<id>` and return `(kind, record_id)`."""
    if not isinstance(key, str):
        raise DashboardPublishError("record 'key' must be a string")
    match = _KEY_RE.match(key)
    if match is None:
        raise DashboardPublishError(
            f"invalid dashboard record key {key!r}: expected '<decision|pr|bug>/<id>'"
        )
    return match.group(1), match.group(2)


def apply_merge_patch(
    existing: dict[str, object] | None, patch: dict[str, object]
) -> dict[str, object]:
    """Apply RFC 7396 JSON Merge Patch over `existing` (if present)."""
    if existing is None:
        return dict(patch)
    result = dict(existing)
    for key, value in patch.items():
        if value is None:
            result.pop(key, None)
        elif isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = apply_merge_patch(
                cast(dict[str, object], result[key]),
                cast(dict[str, object], value),
            )
        else:
            result[key] = value
    return result


def parse_record_stream(raw: str) -> list[dict[str, object]]:
    """Parse stdin as either a single JSON object or newline-delimited JSON objects (JSONL)."""
    stripped = raw.strip()
    if not stripped:
        return []

    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        return _parse_jsonl(stripped)

    if isinstance(parsed, dict):
        return [cast(dict[str, object], parsed)]
    if isinstance(parsed, list):
        records: list[dict[str, object]] = []
        for idx, item in enumerate(cast(list[object], parsed)):
            if not isinstance(item, dict):
                raise DashboardPublishError(f"record at index {idx} must be a JSON object")
            records.append(cast(dict[str, object], item))
        return records
    raise DashboardPublishError("input must be a JSON object, JSON array of objects, or JSONL")


def _parse_jsonl(text: str) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as err:
            raise DashboardPublishError(f"invalid JSON on line {lineno}: {err.msg}") from err
        if not isinstance(item, dict):
            raise DashboardPublishError(f"line {lineno} must be a JSON object")
        records.append(cast(dict[str, object], item))
    return records
