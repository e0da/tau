"""Cross-runtime conformance tests for schemas/conformance/journal.json."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, cast

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_FIXTURE_PATH = _REPO_ROOT / "schemas" / "conformance" / "journal.json"

_VISIBILITY_RE = re.compile(r"^(public|private:[a-z0-9][a-z0-9_-]*)$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SUBJECT_KINDS = frozenset(
    {
        "issue",
        "pr",
        "comment",
        "ci_run",
        "ci_job",
        "ci_step",
        "verdict",
        "pr_record",
        "deck_state",
        "ci_telemetry",
        "classification_telemetry",
        "gate_ladder",
        "usage_metric",
        "agent_mail",
        "github_event",
        "rollout_state",
    }
)
_SUBJECT_KEYS = frozenset({"visibility", "repo", "kind", "external_id"})
_RECORD_KEYS = frozenset(
    {
        "schema_version",
        "journal_seq",
        "record_id",
        "subject",
        "content_hash",
        "source_updated_at",
        "observed_at",
        "delivery_id",
        "payload",
    }
)


def _non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and value != ""


def _valid_subject(subject: dict[str, Any]) -> bool:
    if frozenset(subject.keys()) != _SUBJECT_KEYS:
        return False
    visibility = subject["visibility"]
    return (
        isinstance(visibility, str)
        and bool(_VISIBILITY_RE.match(visibility))
        and _non_empty_str(subject["repo"])
        and isinstance(subject["kind"], str)
        and subject["kind"] in _SUBJECT_KINDS
        and _non_empty_str(subject["external_id"])
    )


def _valid_record(record: dict[str, Any]) -> bool:
    required = _RECORD_KEYS - {"delivery_id"}
    if not set(record.keys()).issubset(_RECORD_KEYS) or not required.issubset(record.keys()):
        return False
    seq = record["journal_seq"]
    content_hash = record["content_hash"]
    subject = record["subject"]
    delivery_ok = "delivery_id" not in record or _non_empty_str(record["delivery_id"])
    return bool(
        record["schema_version"] == "1.0.0"
        and not isinstance(seq, bool)
        and isinstance(seq, int)
        and seq >= 1
        and _non_empty_str(record["record_id"])
        and isinstance(subject, dict)
        and _valid_subject(cast(dict[str, Any], subject))
        and isinstance(content_hash, str)
        and _SHA256_RE.match(content_hash)
        and _non_empty_str(record["source_updated_at"])
        and _non_empty_str(record["observed_at"])
        and isinstance(record["payload"], dict)
        and delivery_ok
    )


def _load_fixture() -> dict[str, Any]:
    return json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))


def test_loads_canonical_journal_conformance_fixture() -> None:
    fixture = _load_fixture()
    assert fixture["schema_version"] == "1.0.0"
    assert fixture["derived_from"] == "models/journal/journal.qnt"
    assert len(fixture["cases"]) >= 5


@pytest.mark.parametrize(
    "case_data",
    _load_fixture()["cases"],
    ids=lambda c: c["id"],
)
def test_journal_conformance_record_validity(case_data: dict[str, Any]) -> None:
    record = case_data.get("record") or case_data["private_record"]
    assert _valid_record(record) is case_data["expect_valid"]


def test_journal_conformance_idempotent_capture() -> None:
    fixture = _load_fixture()
    case_data = next(c for c in fixture["cases"] if c["id"] == "idempotent_capture")
    record = case_data["record"]
    deduped = {
        (json.dumps(r["subject"], sort_keys=True), r["content_hash"]): r for r in [record, record]
    }
    assert len(deduped) == case_data["expect_count_after_duplicate"]


def test_journal_conformance_visibility_isolation() -> None:
    fixture = _load_fixture()
    case_data = next(c for c in fixture["cases"] if c["id"] == "visibility_isolation")
    private_record = case_data["private_record"]
    allowed = set(case_data["reader_visibilities"])
    visible = [r for r in [private_record] if r["subject"]["visibility"] in allowed]
    assert len(visible) == case_data["expect_visible_count"]
