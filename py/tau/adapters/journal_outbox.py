"""Sanctioned machine-local outbox adapter for the tau durable journal (#649)."""

from __future__ import annotations

import fcntl
import json
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

from tau.adapters.journal_http import HttpJournalClient
from tau.contracts.journal import CaptureResult, JournalClient, JournalError, OutboxFlushResult
from tau.domain.journal import record_dedupe_key, record_subject

_HTTP_CLIENT_ERROR_MIN = 400
_HTTP_SERVER_ERROR_MIN = 500
_TRANSIENT_HTTP_STATUSES = frozenset({401, 408, 429})
_LOCAL_SEQ_BASE = 1 << 60


def default_outbox_path() -> Path:
    return Path.home() / ".cache" / "tau" / "outbox.jsonl"


def _is_permanent_rejection(err: JournalError) -> bool:
    """Return True only for permanent client record-rejection 4xx responses.

    Network/connection failures, 5xx server outages, auth expiry (401), timeouts (408),
    and rate limits (429) are transient and MUST remain queued for retry.
    """
    if err.code == "connection_error":
        return False
    return (
        _HTTP_CLIENT_ERROR_MIN <= err.status < _HTTP_SERVER_ERROR_MIN
        and err.status not in _TRANSIENT_HTTP_STATUSES
    )


def default_journal_client(*, outbox_path: Path | None = None) -> OutboxJournalClient:
    """Build the default journal client: HTTP when TAU_JOURNAL_URL is set, else local outbox."""
    return OutboxJournalClient(HttpJournalClient.from_env(), outbox_path=outbox_path)


class OutboxJournalClient:
    """Wraps a `JournalClient` with a durable machine-local JSONL outbox (`store.local_outbox`).

    When the remote journal server is unreachable (`JournalError` with
    `code == "connection_error"`) or unconfigured (`client=None`), `capture()` durably appends
    the record to the local outbox file and returns `CaptureResult(status="queued")`. Calling
    `flush()` drains queued records idempotently once the server is reachable again, serializing
    concurrent flushers via an independent flush lock and atomic inflight rotation so concurrent
    `capture()` appends are never blocked or lost.
    """

    def __init__(
        self, client: JournalClient | None = None, *, outbox_path: Path | None = None
    ) -> None:
        self._client = client
        self._outbox_path = outbox_path or default_outbox_path()
        self._seen_keys_cache: set[tuple[str, str, str, str, str] | str] | None = None
        self._seen_stat_sig: (
            tuple[tuple[int, int, int] | None, tuple[int, int, int] | None] | None
        ) = None

    @property
    def outbox_path(self) -> Path:
        return self._outbox_path

    @property
    def deadletter_path(self) -> Path:
        return self._outbox_path.with_name(f"{self._outbox_path.stem}.deadletter.jsonl")

    @property
    def _inflight_path(self) -> Path:
        return self._outbox_path.with_name(f"{self._outbox_path.name}.inflight")

    @property
    def _lock_path(self) -> Path:
        return self._outbox_path.with_suffix(self._outbox_path.suffix + ".lock")

    @property
    def _flush_lock_path(self) -> Path:
        return self._outbox_path.with_suffix(self._outbox_path.suffix + ".flush.lock")

    def health(self) -> bool:
        if self._client is None:
            return False
        return self._client.health()

    def capture(self, record: dict[str, Any]) -> CaptureResult:
        if self._client is None:
            return self._queue_local(record)
        try:
            return self._client.capture(record)
        except JournalError as err:
            if err.code != "connection_error":
                raise
            return self._queue_local(record)

    def _queue_local(self, record: dict[str, Any]) -> CaptureResult:
        dedupe_key = record_dedupe_key(record)
        with self._locked():
            if dedupe_key is not None:
                seen = self._get_seen_keys_locked()
                if dedupe_key in seen:
                    return CaptureResult(status="duplicate", journal_seq=None)
            self._append_outbox_locked(record)
            if dedupe_key is not None and self._seen_keys_cache is not None:
                self._seen_keys_cache.add(dedupe_key)
                self._seen_stat_sig = self._current_stat_sig()
        return CaptureResult(status="queued", journal_seq=None)

    def _current_stat_sig(
        self,
    ) -> tuple[tuple[int, int, int] | None, tuple[int, int, int] | None]:
        def _stat(path: Path) -> tuple[int, int, int] | None:
            if not path.is_file():
                return None
            st = path.stat()
            return (st.st_ino, st.st_mtime_ns, st.st_size)

        return (_stat(self._inflight_path), _stat(self._outbox_path))

    def _get_seen_keys_locked(self) -> set[tuple[str, str, str, str, str] | str]:
        sig = self._current_stat_sig()
        if self._seen_keys_cache is not None and self._seen_stat_sig == sig:
            return self._seen_keys_cache
        keys: set[tuple[str, str, str, str, str] | str] = set()
        for item in self._read_all_valid_locked():
            key = record_dedupe_key(item)
            if key is not None:
                keys.add(key)
        self._seen_keys_cache = keys
        self._seen_stat_sig = sig
        return keys

    def query(
        self,
        *,
        kind: str | None = None,
        subject_id: str | None = None,
        since_seq: int | None = None,
        limit: int | None = None,
        visibility: str | None = None,
    ) -> tuple[dict[str, Any], ...]:
        if self._client is None:
            return self._query_outbox(
                kind=kind,
                subject_id=subject_id,
                since_seq=since_seq,
                limit=limit,
                visibility=visibility,
            )
        if since_seq is not None and since_seq >= _LOCAL_SEQ_BASE:
            return self._query_outbox(
                kind=kind,
                subject_id=subject_id,
                since_seq=since_seq - _LOCAL_SEQ_BASE,
                limit=limit,
                visibility=visibility,
                seq_base=_LOCAL_SEQ_BASE,
            )
        return self._query_remote_then_local(
            kind=kind,
            subject_id=subject_id,
            since_seq=since_seq,
            limit=limit,
            visibility=visibility,
        )

    def _query_remote_then_local(
        self,
        *,
        kind: str | None,
        subject_id: str | None,
        since_seq: int | None,
        limit: int | None,
        visibility: str | None,
    ) -> tuple[dict[str, Any], ...]:
        if self._client is None:
            return ()
        remote = self._client.query(
            kind=kind,
            subject_id=subject_id,
            since_seq=since_seq,
            limit=limit,
        )
        if visibility is not None:
            remote = tuple(r for r in remote if _record_matches_visibility(r, visibility))
        if limit is not None and len(remote) >= limit:
            return remote[:limit]
        local = self._query_outbox(
            kind=kind,
            subject_id=subject_id,
            since_seq=None,
            limit=None,
            visibility=visibility,
            seq_base=_LOCAL_SEQ_BASE,
        )
        return _merge_remote_and_local(remote, local, limit=limit) if local else remote

    def checkpoint(self, visibility: str) -> int:
        if self._client is None:
            return 0
        return self._client.checkpoint(visibility)

    def pending_count(self) -> int:
        """Read-only count of valid queued records across inflight and outbox files."""
        with self._locked():
            return len(self._read_all_valid_locked())

    def flush(self) -> OutboxFlushResult:
        if self._client is None:
            return OutboxFlushResult(flushed=0, duplicate=0, remaining=self.pending_count())
        with self._flush_locked():
            with self._locked():
                queued = self._claim_batch_locked()
                if not queued:
                    self._inflight_path.unlink(missing_ok=True)
                    return OutboxFlushResult(flushed=0, duplicate=0, remaining=0)

            flushed, duplicate, remaining_snapshot, poison_pills = self._send_batch(queued)

            with self._locked():
                self._quarantine_poison_pills_locked(poison_pills)
                concurrent_records = self._drain_file_locked(self._outbox_path)
                final_remaining = remaining_snapshot + concurrent_records
                self._write_file_locked(self._outbox_path, final_remaining)
                self._inflight_path.unlink(missing_ok=True)

            return OutboxFlushResult(
                flushed=flushed,
                duplicate=duplicate,
                remaining=len(final_remaining),
            )

    def _claim_batch_locked(self) -> list[dict[str, Any]]:
        """Atomically rotate outbox into inflight (merging any prior crashed inflight batch)."""
        prior_inflight = self._drain_file_locked(self._inflight_path)
        fresh = self._drain_file_locked(self._outbox_path)
        combined = prior_inflight + fresh
        if combined:
            self._write_file_locked(self._inflight_path, combined)
        self._outbox_path.unlink(missing_ok=True)
        return combined

    def _read_all_valid_locked(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for path in (self._inflight_path, self._outbox_path):
            if path.is_file():
                parsed, _ = self._parse_lines(path.read_text(encoding="utf-8").splitlines())
                records.extend(parsed)
        return records

    def _drain_file_locked(self, path: Path) -> list[dict[str, Any]]:
        if not path.is_file():
            return []
        raw_lines = path.read_text(encoding="utf-8").splitlines()
        records, corrupt = self._parse_lines(raw_lines)
        for entry in corrupt:
            self._append_deadletter_locked(entry)
        return records

    def _send_batch(
        self, queued: list[dict[str, Any]]
    ) -> tuple[int, int, list[dict[str, Any]], list[tuple[dict[str, Any], JournalError]]]:
        if self._client is None:
            return 0, 0, list(queued), []
        flushed = 0
        duplicate = 0
        remaining_snapshot: list[dict[str, Any]] = []
        poison_pills: list[tuple[dict[str, Any], JournalError]] = []

        for idx, record in enumerate(queued):
            try:
                res = self._client.capture(record)
            except JournalError as err:
                if _is_permanent_rejection(err):
                    poison_pills.append((record, err))
                    continue
                remaining_snapshot.extend(queued[idx:])
                break
            if res.status == "captured":
                flushed += 1
            elif res.status == "duplicate":
                duplicate += 1
            elif res.status == "queued":
                remaining_snapshot.append(record)

        return flushed, duplicate, remaining_snapshot, poison_pills

    def _query_outbox(
        self,
        *,
        kind: str | None = None,
        subject_id: str | None = None,
        since_seq: int | None = None,
        limit: int | None = None,
        visibility: str | None = None,
        seq_base: int = 0,
    ) -> tuple[dict[str, Any], ...]:
        with self._locked():
            queued = self._read_all_valid_locked()
        results: list[dict[str, Any]] = []
        for idx, record in enumerate(queued, start=1):
            subject = record_subject(record)
            rec_kind = subject.get("kind") if subject is not None else record.get("kind")
            rec_ext_id = (
                subject.get("external_id") if subject is not None else record.get("subject_id")
            )
            if kind and rec_kind != kind:
                continue
            if subject_id and rec_ext_id != subject_id:
                continue
            if visibility is not None and not _record_matches_visibility(record, visibility):
                continue
            if since_seq is not None and idx <= since_seq:
                continue
            item = dict(record)
            item["journal_seq"] = seq_base + idx
            results.append(item)
        if limit is not None and limit >= 0:
            results = results[:limit]
        return tuple(results)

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

    @contextmanager
    def _flush_locked(self) -> Generator[None]:
        self._outbox_path.parent.mkdir(parents=True, exist_ok=True)
        with self._flush_lock_path.open("a+", encoding="utf-8") as lock_fh:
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

    @staticmethod
    def _parse_lines(raw_lines: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        records: list[dict[str, Any]] = []
        corrupt: list[dict[str, Any]] = []
        for raw in raw_lines:
            line = raw.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                corrupt.append({"reason": "corrupt_json", "raw": line})
                continue
            if isinstance(parsed, dict):
                records.append(cast(dict[str, Any], parsed))
            else:
                corrupt.append({"reason": "non_object_json", "raw": line})
        return records, corrupt

    @staticmethod
    def _write_file_locked(target: Path, records: list[dict[str, Any]]) -> None:
        if not records:
            target.unlink(missing_ok=True)
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=target.parent,
                prefix=f".{target.name}.",
                suffix=".tmp",
                delete=False,
            ) as fh:
                tmp_path = Path(fh.name)
                fh.write("".join(json.dumps(r, sort_keys=True) + "\n" for r in records))
                fh.flush()
            tmp_path.replace(target)
        except BaseException:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
            raise


def _record_matches_visibility(record: dict[str, Any], visibility: str) -> bool:
    subject = record_subject(record)
    if subject is not None:
        return subject.get("visibility") == visibility
    return record.get("visibility") == visibility


def _merge_remote_and_local(
    remote: tuple[dict[str, Any], ...],
    local: tuple[dict[str, Any], ...],
    *,
    limit: int | None,
) -> tuple[dict[str, Any], ...]:
    seen: set[tuple[str, str, str, str, str] | str] = set()
    merged: list[dict[str, Any]] = []
    for rec in (*remote, *local):
        key = record_dedupe_key(rec)
        if key is not None and key in seen:
            continue
        if key is not None:
            seen.add(key)
        merged.append(rec)
    if limit is not None and limit >= 0:
        merged = merged[:limit]
    return tuple(merged)
