"""Crash-safe append-only JSONL adapter for the durable resolver journal (#675)."""

from __future__ import annotations

import fcntl
import json
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from pathlib import Path
from typing import cast

from tau.adapters.fsync import fsync as default_fsync
from tau.contracts.durable_resolver import JournalIntegrityReport, ResolverJournalError
from tau.domain.durable_resolver import (
    DurableSignal,
    NodeSpec,
    ResolverState,
    SchedulingMode,
    SignalKind,
    replay_from_journal,
)

_VALID_SIGNAL_KINDS: frozenset[str] = frozenset(kind.value for kind in SignalKind)


def _validate_epoch(
    epoch: object, *, field_prefix: str = "", line_number: int | None = None
) -> int:
    if isinstance(epoch, bool) or not isinstance(epoch, int) or epoch < 0:
        raise ResolverJournalError(
            f"{field_prefix}epoch must be a non-negative integer, got {epoch!r}",
            line_number=line_number,
        )
    return epoch


def _serialize_signal(signal: DurableSignal) -> bytes:
    if not signal.signal_id.strip():
        raise ResolverJournalError(f"invalid signal_id: {signal.signal_id!r}")
    if not signal.node_id.strip():
        raise ResolverJournalError(f"invalid node_id: {signal.node_id!r}")
    validated_epoch = _validate_epoch(signal.epoch)
    record = {
        "epoch": validated_epoch,
        "kind": signal.kind.value,
        "node_id": signal.node_id,
        "payload": signal.payload,
        "signal_id": signal.signal_id,
    }
    return (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def _require_non_empty_str(
    mapping: dict[str, object],
    field: str,
    line_number: int,
) -> str:
    value = mapping.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ResolverJournalError(
            f"field {field!r} must be a non-empty string",
            line_number=line_number,
        )
    return value


def _parse_signal_mapping(mapping: dict[str, object], line_number: int) -> DurableSignal:
    signal_id = _require_non_empty_str(mapping, "signal_id", line_number)
    node_id = _require_non_empty_str(mapping, "node_id", line_number)
    kind_raw = _require_non_empty_str(mapping, "kind", line_number)
    if kind_raw not in _VALID_SIGNAL_KINDS:
        raise ResolverJournalError(
            f"unknown signal kind {kind_raw!r}",
            line_number=line_number,
        )
    epoch = mapping.get("epoch")
    if isinstance(epoch, bool) or not isinstance(epoch, int) or epoch < 0:
        raise ResolverJournalError(
            f"field 'epoch' must be a non-negative integer, got {epoch!r}",
            line_number=line_number,
        )
    payload = mapping.get("payload")
    if not isinstance(payload, str):
        raise ResolverJournalError(
            f"field 'payload' must be a string, got {type(payload).__name__}",
            line_number=line_number,
        )
    return DurableSignal(
        signal_id=signal_id,
        node_id=node_id,
        kind=SignalKind(kind_raw),
        epoch=epoch,
        payload=payload,
    )


def _parse_line(raw_line: bytes, line_number: int) -> DurableSignal:
    if not raw_line.endswith(b"\n"):
        raise ResolverJournalError(
            "truncated line missing trailing newline",
            line_number=line_number,
        )
    try:
        decoded = raw_line.decode("utf-8").rstrip("\r\n")
    except UnicodeDecodeError as exc:
        raise ResolverJournalError(
            f"invalid UTF-8: {exc.reason}",
            line_number=line_number,
        ) from exc
    if not decoded:
        raise ResolverJournalError("empty journal line", line_number=line_number)
    try:
        parsed: object = json.loads(decoded)
    except json.JSONDecodeError as exc:
        raise ResolverJournalError(
            f"malformed JSON: {exc.msg}",
            line_number=line_number,
        ) from exc
    if not isinstance(parsed, dict):
        raise ResolverJournalError("journal line must be a JSON object", line_number=line_number)
    return _parse_signal_mapping(cast(dict[str, object], parsed), line_number)


class JsonlResolverJournal:
    """Crash-safe append-only JSONL adapter implementing ``ResolverJournal[DurableSignal]``."""

    def __init__(self, path: Path, *, fsync: Callable[[int], None] = default_fsync) -> None:
        self._path = path
        self._fsync = fsync

    @property
    def path(self) -> Path:
        return self._path

    @property
    def _lock_path(self) -> Path:
        return self._path.with_suffix(self._path.suffix + ".lock")

    @contextmanager
    def _locked(self, *, exclusive: bool) -> Generator[None]:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        with self._lock_path.open("a+", encoding="utf-8") as lock_fh:
            fcntl.flock(lock_fh.fileno(), mode)
            try:
                yield
            finally:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)

    def _read_raw_lines_locked(self) -> list[bytes]:
        if not self._path.exists():
            return []
        if self._path.is_dir() or not self._path.is_file():
            raise ResolverJournalError(f"journal path is not a file: {self._path}")
        try:
            with self._locked(exclusive=False):
                raw = self._path.read_bytes()
        except OSError as exc:
            raise ResolverJournalError(f"failed to read journal {self._path}: {exc}") from exc
        return raw.splitlines(keepends=True)

    def append(self, signal: DurableSignal) -> None:
        """Atomically append one newline-terminated JSONL signal and fsync it to disk."""
        encoded = _serialize_signal(signal)
        if self._path.exists() and (self._path.is_dir() or not self._path.is_file()):
            raise ResolverJournalError(f"journal path is not a file: {self._path}")
        try:
            with self._locked(exclusive=True), self._path.open("ab") as fh:
                fh.write(encoded)
                fh.flush()
                self._fsync(fh.fileno())
        except OSError as exc:
            raise ResolverJournalError(f"failed to append journal {self._path}: {exc}") from exc

    def load(self) -> tuple[DurableSignal, ...]:
        """Load all durable signals in order, failing closed on any truncated or corrupt line."""
        raw_lines = self._read_raw_lines_locked()
        return tuple(
            _parse_line(raw_line, line_number)
            for line_number, raw_line in enumerate(raw_lines, start=1)
        )

    def truncate_check(self) -> JournalIntegrityReport:
        """Verify every line in the journal and report the first truncated or corrupt line."""
        raw_lines = self._read_raw_lines_locked()
        valid_records = 0
        for line_number, raw_line in enumerate(raw_lines, start=1):
            try:
                _parse_line(raw_line, line_number)
            except ResolverJournalError as exc:
                return JournalIntegrityReport(
                    healthy=False,
                    total_lines=len(raw_lines),
                    valid_records=valid_records,
                    first_corrupt_line=exc.line_number or line_number,
                    reason=exc.reason,
                )
            valid_records += 1
        return JournalIntegrityReport(
            healthy=True,
            total_lines=len(raw_lines),
            valid_records=valid_records,
        )

    def replay(
        self,
        specs: Iterable[NodeSpec],
        *,
        mode: SchedulingMode = SchedulingMode.LAZY,
    ) -> ResolverState:
        """Load the durable journal and reconstruct the exact resolver state from scratch."""
        return replay_from_journal(specs, self.load(), mode=mode)
