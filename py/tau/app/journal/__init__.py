"""Transport-agnostic application actions for the tau durable journal (#403)."""

from __future__ import annotations

from typing import Any

from tau.contracts.journal import CaptureResult, JournalClient


def check(*, journal_client: JournalClient) -> bool:
    return journal_client.health()


def create(record: dict[str, Any], *, journal_client: JournalClient) -> CaptureResult:
    return journal_client.capture(record)


def list(
    *,
    journal_client: JournalClient,
    kind: str | None = None,
    subject_id: str | None = None,
    since_seq: int | None = None,
    limit: int | None = None,
) -> tuple[dict[str, Any], ...]:
    return journal_client.query(
        kind=kind,
        subject_id=subject_id,
        since_seq=since_seq,
        limit=limit,
    )


def get(visibility: str, *, journal_client: JournalClient) -> int:
    return journal_client.checkpoint(visibility)
