"""Sanctioned machine-local outbox adapter for the tau durable journal (#649)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from tau.contracts.journal import CaptureResult, JournalClient, JournalError, OutboxFlushResult


def default_outbox_path() -> Path:
    return Path.home() / ".cache" / "tau" / "outbox.jsonl"


class OutboxJournalClient:
    """Wraps a `JournalClient` with a durable machine-local JSONL outbox (`store.local_outbox`).

    When the remote journal server is unreachable (`JournalError` with
    `code == "connection_error"`), `capture()` durably appends the record to the local outbox
    file and returns `CaptureResult(status="queued")`. Calling `flush()` drains queued records
    idempotently once the server is reachable again.
    """

    def __init__(self, client: JournalClient, *, outbox_path: Path | None = None) -> None:
        self._client = client
        self._outbox_path = outbox_path or default_outbox_path()

    @property
    def outbox_path(self) -> Path:
        return self._outbox_path

    def health(self) -> bool:
        return self._client.health()

    def capture(self, record: dict[str, Any]) -> CaptureResult:
        try:
            return self._client.capture(record)
        except JournalError as err:
            if err.code != "connection_error":
                raise
            self._append_outbox(record)
            return CaptureResult(status="queued", journal_seq=None)

    def query(
        self,
        *,
        kind: str | None = None,
        subject_id: str | None = None,
        since_seq: int | None = None,
        limit: int | None = None,
    ) -> tuple[dict[str, Any], ...]:
        return self._client.query(
            kind=kind,
            subject_id=subject_id,
            since_seq=since_seq,
            limit=limit,
        )

    def checkpoint(self, visibility: str) -> int:
        return self._client.checkpoint(visibility)

    def pending_count(self) -> int:
        return len(self._read_outbox())

    def flush(self) -> OutboxFlushResult:
        queued = self._read_outbox()
        if not queued:
            return OutboxFlushResult(flushed=0, duplicate=0, remaining=0)

        flushed = 0
        duplicate = 0
        remaining: list[dict[str, Any]] = []

        for idx, record in enumerate(queued):
            try:
                res = self._client.capture(record)
            except JournalError as err:
                if err.code == "connection_error":
                    remaining.extend(queued[idx:])
                    break
                raise
            if res.status == "captured":
                flushed += 1
            elif res.status == "duplicate":
                duplicate += 1

        self._write_outbox(remaining)
        return OutboxFlushResult(flushed=flushed, duplicate=duplicate, remaining=len(remaining))

    def _append_outbox(self, record: dict[str, Any]) -> None:
        self._outbox_path.parent.mkdir(parents=True, exist_ok=True)
        with self._outbox_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")

    def _read_outbox(self) -> list[dict[str, Any]]:
        if not self._outbox_path.is_file():
            return []
        records: list[dict[str, Any]] = []
        for raw in self._outbox_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line:
                continue
            parsed = json.loads(line)
            if isinstance(parsed, dict):
                records.append(cast(dict[str, Any], parsed))
        return records

    def _write_outbox(self, records: list[dict[str, Any]]) -> None:
        if not records:
            if self._outbox_path.exists():
                self._outbox_path.unlink()
            return
        self._outbox_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._outbox_path.with_suffix(self._outbox_path.suffix + ".tmp")
        tmp.write_text(
            "".join(json.dumps(r, sort_keys=True) + "\n" for r in records),
            encoding="utf-8",
        )
        tmp.replace(self._outbox_path)
