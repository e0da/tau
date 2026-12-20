"""Sanctioned machine-local outbox adapter for the tau durable journal (#649)."""

from __future__ import annotations

import fcntl
import json
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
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

    @property
    def deadletter_path(self) -> Path:
        return self._outbox_path.with_name(f"{self._outbox_path.stem}.deadletter.jsonl")

    @property
    def _lock_path(self) -> Path:
        return self._outbox_path.with_suffix(self._outbox_path.suffix + ".lock")

    def health(self) -> bool:
        return self._client.health()

    def capture(self, record: dict[str, Any]) -> CaptureResult:
        try:
            return self._client.capture(record)
        except JournalError as err:
            if err.code != "connection_error":
                raise
            with self._locked():
                self._append_outbox_locked(record)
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
        with self._locked():
            records, _, had_corrupt = self._read_snapshot_locked()
            if had_corrupt:
                self._write_outbox_locked(records)
            return len(records)

    def flush(self) -> OutboxFlushResult:
        with self._locked():
            queued, snapshot_lines, had_corrupt = self._read_snapshot_locked()
            if not queued:
                if had_corrupt:
                    self._write_outbox_locked([])
                return OutboxFlushResult(flushed=0, duplicate=0, remaining=0)

        flushed, duplicate, remaining_snapshot, poison_pills = self._send_batch(queued)

        with self._locked():
            self._quarantine_poison_pills_locked(poison_pills)
            concurrent_records = self._read_tail_locked(snapshot_lines)
            final_remaining = remaining_snapshot + concurrent_records
            self._write_outbox_locked(final_remaining)

        return OutboxFlushResult(
            flushed=flushed,
            duplicate=duplicate,
            remaining=len(final_remaining),
        )

    def _send_batch(
        self, queued: list[dict[str, Any]]
    ) -> tuple[int, int, list[dict[str, Any]], list[tuple[dict[str, Any], JournalError]]]:
        flushed = 0
        duplicate = 0
        remaining_snapshot: list[dict[str, Any]] = []
        poison_pills: list[tuple[dict[str, Any], JournalError]] = []

        for idx, record in enumerate(queued):
            try:
                res = self._client.capture(record)
            except JournalError as err:
                if err.code == "connection_error":
                    remaining_snapshot.extend(queued[idx:])
                    break
                poison_pills.append((record, err))
                continue
            if res.status == "captured":
                flushed += 1
            elif res.status == "duplicate":
                duplicate += 1

        return flushed, duplicate, remaining_snapshot, poison_pills

    def _quarantine_poison_pills_locked(
        self, poison_pills: list[tuple[dict[str, Any], JournalError]]
    ) -> None:
        for record, err in poison_pills:
            self._append_deadletter_locked(
                {
                    "reason": "permanent_error",
                    "status": err.status,
                    "code": err.code,
                    "message": str(err),
                    "record": record,
                }
            )

    @contextmanager
    def _locked(self) -> Generator[None]:
        self._outbox_path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock_path.open("a+", encoding="utf-8") as lock_fh:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)

    def _append_outbox_locked(self, record: dict[str, Any]) -> None:
        self._outbox_path.parent.mkdir(parents=True, exist_ok=True)
        with self._outbox_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
            fh.flush()

    def _append_deadletter_locked(self, entry: dict[str, Any]) -> None:
        self.deadletter_path.parent.mkdir(parents=True, exist_ok=True)
        with self.deadletter_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
            fh.flush()

    def _read_snapshot_locked(self) -> tuple[list[dict[str, Any]], int, bool]:
        if not self._outbox_path.is_file():
            return [], 0, False
        raw_lines = self._outbox_path.read_text(encoding="utf-8").splitlines()
        records, had_corrupt = self._parse_lines_locked(raw_lines)
        return records, len(raw_lines), had_corrupt

    def _read_tail_locked(self, offset: int) -> list[dict[str, Any]]:
        if not self._outbox_path.is_file():
            return []
        raw_lines = self._outbox_path.read_text(encoding="utf-8").splitlines()
        if len(raw_lines) <= offset:
            return []
        records, _ = self._parse_lines_locked(raw_lines[offset:])
        return records

    def _parse_lines_locked(self, raw_lines: list[str]) -> tuple[list[dict[str, Any]], bool]:
        records: list[dict[str, Any]] = []
        had_corrupt = False
        for raw in raw_lines:
            line = raw.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                had_corrupt = True
                self._append_deadletter_locked({"reason": "corrupt_json", "raw": line})
                continue
            if isinstance(parsed, dict):
                records.append(cast(dict[str, Any], parsed))
            else:
                had_corrupt = True
                self._append_deadletter_locked({"reason": "non_object_json", "raw": line})
        return records, had_corrupt

    def _write_outbox_locked(self, records: list[dict[str, Any]]) -> None:
        if not records:
            if self._outbox_path.exists():
                self._outbox_path.unlink()
            return
        self._outbox_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self._outbox_path.parent,
                prefix=f".{self._outbox_path.name}.",
                suffix=".tmp",
                delete=False,
            ) as fh:
                tmp_path = Path(fh.name)
                fh.write("".join(json.dumps(r, sort_keys=True) + "\n" for r in records))
                fh.flush()
            tmp_path.replace(self._outbox_path)
        except BaseException:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
            raise
