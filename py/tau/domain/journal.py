"""Pure canonical `#JournalRecord` builder, validators, and pagination helpers (#649)."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, cast

from tau.contracts.journal import JournalClient

SCHEMA_VERSION = "1.0.0"
DEFAULT_REPO = "e0da/tau"
DEFAULT_PAGE_SIZE = 1000

_PRIVATE_VISIBILITY_RE = re.compile(r"^private:[a-z0-9][a-z0-9_-]*$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

VALID_SUBJECT_KINDS = frozenset(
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


def is_valid_visibility(value: str | None) -> bool:
    """Return True if `value` matches `#Visibility` (`public` or `private:<scope>`)."""
    if value == "public":
        return True
    return isinstance(value, str) and bool(_PRIVATE_VISIBILITY_RE.match(value))


def utc_now_iso() -> str:
    """Return current UTC timestamp in canonical ISO-8601 Z format."""
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def canonical_content_hash(payload: Mapping[str, Any]) -> str:
    """Compute canonical 64-hex SHA-256 digest of a JSON-serializable payload."""
    encoded = json.dumps(dict(payload), sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_journal_record(  # noqa: PLR0913
    *,
    kind: str,
    external_id: str,
    payload: Mapping[str, Any],
    repo: str = DEFAULT_REPO,
    visibility: str = "public",
    observed_at: str | None = None,
    source_updated_at: str | None = None,
    record_id: str | None = None,
    content_hash: str | None = None,
    delivery_id: str | None = None,
) -> dict[str, Any]:
    """Build a canonical `#JournalRecord` conforming strictly to `schemas/journal.cue`."""
    if kind not in VALID_SUBJECT_KINDS:
        raise ValueError(f"Invalid journal subject kind: {kind!r}")
    if not is_valid_visibility(visibility):
        raise ValueError(f"Invalid journal visibility: {visibility!r}")
    if not repo:
        raise ValueError("Journal subject repo must be non-empty")
    if not external_id:
        raise ValueError("Journal subject external_id must be non-empty")

    resolved_hash = content_hash if content_hash is not None else canonical_content_hash(payload)
    if not _SHA256_RE.match(resolved_hash):
        raise ValueError(f"Invalid SHA-256 content_hash: {resolved_hash!r}")

    resolved_observed = observed_at or utc_now_iso()
    resolved_source_updated = source_updated_at or resolved_observed
    subject_digest = hashlib.sha256(
        f"{repo}\0{kind}\0{external_id}\0{resolved_hash}".encode()
    ).hexdigest()[:24]
    resolved_record_id = record_id or f"jrec_{kind}_{subject_digest}"

    record: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "journal_seq": 1,
        "record_id": resolved_record_id,
        "subject": {
            "visibility": visibility,
            "repo": repo,
            "kind": kind,
            "external_id": external_id,
        },
        "content_hash": resolved_hash,
        "source_updated_at": resolved_source_updated,
        "observed_at": resolved_observed,
        "payload": dict(payload),
    }
    if delivery_id:
        record["delivery_id"] = delivery_id
    return record


def record_subject(record: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Return the canonical `subject` mapping if present."""
    raw = record.get("subject")
    if isinstance(raw, Mapping):
        return cast(Mapping[str, Any], raw)
    return None


def record_dedupe_key(
    record: Mapping[str, Any],
) -> tuple[str, str, str, str, str] | str | None:
    """Return the canonical idempotency key for a `#JournalRecord`.

    Matches `Tau.Contracts.Journal.idempotency_key/1`:
    `(visibility, repo, kind, external_id, content_hash)`.
    Falls back to `record_id` for non-canonical test fixtures.
    """
    subject = record_subject(record)
    content_hash = record.get("content_hash")
    if subject is not None and isinstance(content_hash, str) and content_hash:
        visibility = subject.get("visibility")
        repo = subject.get("repo")
        kind = subject.get("kind")
        external_id = subject.get("external_id")
        if (
            isinstance(visibility, str)
            and isinstance(repo, str)
            and isinstance(kind, str)
            and isinstance(external_id, str)
        ):
            return (visibility, repo, kind, external_id, content_hash)
    record_id = record.get("record_id")
    if isinstance(record_id, str) and record_id:
        return record_id
    idem = record.get("idempotency_key")
    if isinstance(idem, str) and idem:
        return idem
    return None


def query_all(
    client: JournalClient,
    *,
    kind: str | None = None,
    subject_id: str | None = None,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> tuple[dict[str, Any], ...]:
    """Page through `client.query()` via `since_seq` so no store freezes at 1,000 records."""
    if page_size < 1:
        raise ValueError(f"page_size must be >= 1, got {page_size}")
    results: list[dict[str, Any]] = []
    since_seq: int | None = None
    while True:
        page = client.query(
            kind=kind,
            subject_id=subject_id,
            since_seq=since_seq,
            limit=page_size,
        )
        if not page:
            break
        results.extend(page)
        if len(page) < page_size:
            break
        last_seq = page[-1].get("journal_seq")
        if not isinstance(last_seq, int) or isinstance(last_seq, bool):
            break
        if since_seq is not None and last_seq <= since_seq:
            break
        since_seq = last_seq
    return tuple(results)
