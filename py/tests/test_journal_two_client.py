"""Two-client cross-machine integration proof for Journal HTTP + sanctioned local outbox (#649)."""

from __future__ import annotations

import json
import threading
import urllib.parse
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

import pytest

from tau.adapters import env as env_adapter
from tau.adapters.journal_http import HttpJournalClient
from tau.adapters.journal_outbox import OutboxJournalClient
from tau.app import journal as journal_app
from tau.contracts.journal import CaptureResult, JournalError, OutboxFlushResult


class _FilteredJournalState:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []
        self.seen_keys: set[tuple[str, str]] = set()
        self.seen_ids: set[tuple[str, str]] = set()

    def capture(self, record: dict[str, Any], allowed: list[str]) -> tuple[int, dict[str, Any]]:
        vis = record.get("subject", {}).get("visibility")
        if vis not in allowed:
            return 403, {"error": "forbidden_visibility"}
        key = (json.dumps(record["subject"], sort_keys=True), record["content_hash"])
        if key in self.seen_keys:
            return 200, {"status": "duplicate"}
        scoped_id = (vis, record["record_id"])
        if scoped_id in self.seen_ids:
            return 409, {"error": "duplicate_record_id"}
        seq = len(self.records) + 1
        self.seen_keys.add(key)
        self.seen_ids.add(scoped_id)
        self.records.append({**record, "journal_seq": seq})
        return 201, {"status": "captured", "journal_seq": seq}

    def query(
        self,
        allowed: list[str],
        *,
        kind: str | None = None,
        subject_id: str | None = None,
        since_seq: int | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        results = [r for r in self.records if r["subject"]["visibility"] in allowed]
        if kind:
            results = [r for r in results if r["subject"]["kind"] == kind]
        if subject_id:
            results = [r for r in results if r["subject"]["external_id"] == subject_id]
        if since_seq is not None:
            results = [r for r in results if r["journal_seq"] > since_seq]
        if limit is not None:
            results = results[:limit]
        return results


class _FilteredJournalHTTPServer(ThreadingHTTPServer):
    state: _FilteredJournalState


class _FilteredHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _auth(self) -> list[str] | None:
        if self.headers.get("Authorization") == "Bearer fleet-token":
            return ["public"]
        return None

    def do_GET(self) -> None:
        state = cast(_FilteredJournalHTTPServer, self.server).state
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/healthz":
            self._send(200, {"status": "ok"})
            return
        allowed = self._auth()
        if allowed is None:
            self._send(401, {"error": "unauthorized"})
            return
        if parsed.path == "/v1/journal/records":
            qs = urllib.parse.parse_qs(parsed.query)
            kind = qs.get("kind", [None])[0]
            subject_id = qs.get("subject_id", [None])[0]
            since_raw = qs.get("since_seq", [None])[0]
            limit_raw = qs.get("limit", [None])[0]
            since_seq = int(since_raw) if since_raw is not None else None
            limit = int(limit_raw) if limit_raw is not None else None
            records = state.query(
                allowed,
                kind=kind,
                subject_id=subject_id,
                since_seq=since_seq,
                limit=limit,
            )
            self._send(200, {"records": records})
        else:
            self._send(404, {"error": "not_found"})

    def do_POST(self) -> None:
        state = cast(_FilteredJournalHTTPServer, self.server).state
        allowed = self._auth()
        if self.path != "/v1/journal/records":
            self._send(404, {"error": "not_found"})
        elif allowed is None:
            self._send(401, {"error": "unauthorized"})
        else:
            length = int(self.headers.get("Content-Length", "0"))
            record = json.loads(self.rfile.read(length).decode("utf-8"))
            status, payload = state.capture(record, allowed)
            self._send(status, payload)


def _sample_record(record_id: str, kind: str, external_id: str, hash_char: str) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "journal_seq": 1,
        "record_id": record_id,
        "subject": {
            "visibility": "public",
            "repo": "e0da/tau",
            "kind": kind,
            "external_id": external_id,
        },
        "content_hash": hash_char * 64,
        "source_updated_at": "2026-12-20T12:00:00Z",
        "observed_at": "2026-12-20T12:00:01Z",
        "payload": {"external_id": external_id, "kind": kind},
    }


def test_two_client_cross_machine_capture_offline_outbox_and_filtered_query(
    tmp_path: Path,
) -> None:
    machine_a_dir = tmp_path / "machine_a"
    machine_b_dir = tmp_path / "machine_b"
    machine_a_dir.mkdir()
    machine_b_dir.mkdir()

    httpd = _FilteredJournalHTTPServer(("127.0.0.1", 0), _FilteredHandler)
    httpd.state = _FilteredJournalState()
    base_url = f"http://127.0.0.1:{httpd.server_port}"
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    try:
        # Machine A captures online record 1
        with env_adapter.scope({"TAU_JOURNAL_URL": base_url, "TAU_JOURNAL_TOKEN": "fleet-token"}):
            http_a = HttpJournalClient.from_env()
        assert http_a is not None
        client_a = OutboxJournalClient(http_a, outbox_path=machine_a_dir / "outbox.jsonl")

        rec1 = _sample_record("jrec_01", "ci_telemetry", "run-1", "a")
        rec2 = _sample_record("jrec_02", "deck_state", "card-1", "b")
        rec3 = _sample_record("jrec_03", "ci_telemetry", "run-2", "c")

        assert client_a.capture(rec1) == CaptureResult(status="captured", journal_seq=1)
        assert client_a.pending_count() == 0

        # Simulate Machine A going offline (pointing at an unreachable local port)
        offline_http = HttpJournalClient("http://127.0.0.1:1", "fleet-token", timeout=0.1)
        offline_a = OutboxJournalClient(offline_http, outbox_path=machine_a_dir / "outbox.jsonl")
        assert offline_a.capture(rec2) == CaptureResult(status="queued", journal_seq=None)
        assert offline_a.capture(rec3) == CaptureResult(status="queued", journal_seq=None)
        assert offline_a.pending_count() == 2

        # Machine A reconnects and flushes its local outbox idempotently
        flush_res = client_a.flush()
        assert flush_res == OutboxFlushResult(flushed=2, duplicate=0, remaining=0)
        assert client_a.pending_count() == 0

        # Machine B has a completely separate empty local directory (zero shared filesystem)
        assert list(machine_b_dir.iterdir()) == []
        client_b = OutboxJournalClient(
            HttpJournalClient(base_url, "fleet-token"),
            outbox_path=machine_b_dir / "outbox.jsonl",
        )

        # Machine B queries by kind and since_seq across the network
        ci_records = client_b.query(kind="ci_telemetry")
        assert [r["record_id"] for r in ci_records] == ["jrec_01", "jrec_03"]

        after_seq_1 = client_b.query(kind="ci_telemetry", since_seq=1)
        assert [r["record_id"] for r in after_seq_1] == ["jrec_03"]

        by_subject = client_b.query(subject_id="card-1")
        assert [r["record_id"] for r in by_subject] == ["jrec_02"]

        limited = client_b.query(limit=2)
        assert [r["record_id"] for r in limited] == ["jrec_01", "jrec_02"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_http_journal_client_from_env_returns_none_when_unset() -> None:
    with env_adapter.scope({"TAU_JOURNAL_URL": None, "TAU_JOURNAL_TOKEN": None}):
        assert HttpJournalClient.from_env() is None


class _StubClient:
    def __init__(self, handler: Callable[[dict[str, Any]], CaptureResult]) -> None:
        self._handler = handler
        self.captured: list[str] = []

    def health(self) -> bool:
        return True

    def capture(self, record: dict[str, Any]) -> CaptureResult:
        self.captured.append(record["record_id"])
        return self._handler(record)

    def query(
        self,
        *,
        kind: str | None = None,
        subject_id: str | None = None,
        since_seq: int | None = None,
        limit: int | None = None,
    ) -> tuple[dict[str, Any], ...]:
        return (
            {
                "kind": kind,
                "subject_id": subject_id,
                "since_seq": since_seq,
                "limit": limit,
            },
        )

    def checkpoint(self, visibility: str) -> int:
        return 0


def test_outbox_mid_flush_disconnect_duplicate_and_empty_flush(tmp_path: Path) -> None:
    outbox_path = tmp_path / "outbox.jsonl"
    offline = OutboxJournalClient(
        _StubClient(lambda _r: (_ for _ in ()).throw(JournalError(0, "connection_error", "down"))),
        outbox_path=outbox_path,
    )
    assert offline.flush() == OutboxFlushResult(flushed=0, duplicate=0, remaining=0)

    r1 = _sample_record("jrec_m1", "ci_telemetry", "run-1", "1")
    r2 = _sample_record("jrec_m2", "ci_telemetry", "run-2", "2")
    r3 = _sample_record("jrec_m3", "ci_telemetry", "run-3", "3")
    for rec in (r1, r2, r3):
        assert offline.capture(rec) == CaptureResult(status="queued", journal_seq=None)
    assert offline.pending_count() == 3

    calls = 0

    def flaky(rec: dict[str, Any]) -> CaptureResult:
        nonlocal calls
        calls += 1
        if rec["record_id"] == "jrec_m1":
            return CaptureResult(status="captured", journal_seq=1)
        if rec["record_id"] == "jrec_m2":
            return CaptureResult(status="duplicate", journal_seq=None)
        raise JournalError(0, "connection_error", "dropped mid-flush")

    flaky_client = _StubClient(flaky)
    res = OutboxJournalClient(flaky_client, outbox_path=outbox_path).flush()
    assert res == OutboxFlushResult(flushed=1, duplicate=1, remaining=1)

    # Next flush only sends jrec_m3 (jrec_m1 and jrec_m2 were already persisted as drained)
    online_client = _StubClient(lambda _r: CaptureResult(status="captured", journal_seq=3))
    res2 = OutboxJournalClient(online_client, outbox_path=outbox_path).flush()
    assert res2 == OutboxFlushResult(flushed=1, duplicate=0, remaining=0)
    assert online_client.captured == ["jrec_m3"]


def test_outbox_quarantines_poison_pill_and_corrupt_jsonl(tmp_path: Path) -> None:
    outbox_path = tmp_path / "outbox.jsonl"
    r_bad = _sample_record("jrec_bad", "ci_telemetry", "run-bad", "4")
    r_ok = _sample_record("jrec_ok", "ci_telemetry", "run-ok", "5")

    outbox_path.write_text(
        "{truncated-json\n"
        + json.dumps(r_bad, sort_keys=True)
        + "\n"
        + json.dumps(r_ok, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )

    def handle(rec: dict[str, Any]) -> CaptureResult:
        if rec["record_id"] == "jrec_bad":
            raise JournalError(422, "invalid_record", "bad schema")
        return CaptureResult(status="captured", journal_seq=10)

    client = OutboxJournalClient(_StubClient(handle), outbox_path=outbox_path)
    # pending_count quarantines corrupt line without crashing
    assert client.pending_count() == 2

    res = client.flush()
    assert res == OutboxFlushResult(flushed=1, duplicate=0, remaining=0)
    assert client.pending_count() == 0

    dl_lines = [
        json.loads(line)
        for line in client.deadletter_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [e["reason"] for e in dl_lines] == ["corrupt_json", "permanent_error"]
    assert dl_lines[1]["code"] == "invalid_record"
    assert dl_lines[1]["record"]["record_id"] == "jrec_bad"


def test_outbox_preserves_concurrent_append_during_flush(tmp_path: Path) -> None:
    outbox_path = tmp_path / "outbox.jsonl"
    r1 = _sample_record("jrec_c1", "ci_telemetry", "run-c1", "6")
    r_concurrent = _sample_record("jrec_c2", "ci_telemetry", "run-c2", "7")

    offline = OutboxJournalClient(
        _StubClient(lambda _r: (_ for _ in ()).throw(JournalError(0, "connection_error", "down"))),
        outbox_path=outbox_path,
    )
    offline.capture(r1)

    def slow_capture(_rec: dict[str, Any]) -> CaptureResult:
        # Simulate another process appending while flush is in flight
        offline.capture(r_concurrent)
        return CaptureResult(status="captured", journal_seq=1)

    flusher = OutboxJournalClient(_StubClient(slow_capture), outbox_path=outbox_path)
    res = flusher.flush()
    assert res == OutboxFlushResult(flushed=1, duplicate=0, remaining=1)
    assert flusher.pending_count() == 1


def test_outbox_non_connection_error_passthrough_and_app_list(tmp_path: Path) -> None:
    outbox_path = tmp_path / "outbox.jsonl"
    stub = _StubClient(
        lambda _r: (_ for _ in ()).throw(JournalError(403, "forbidden_visibility", "denied"))
    )
    client = OutboxJournalClient(stub, outbox_path=outbox_path)

    with pytest.raises(JournalError) as exc_info:
        client.capture(_sample_record("jrec_f1", "ci_telemetry", "run-f1", "8"))
    assert exc_info.value.code == "forbidden_visibility"
    assert client.pending_count() == 0

    listed = journal_app.list(
        journal_client=client,
        kind="ci_telemetry",
        subject_id="run-f1",
        since_seq=5,
        limit=10,
    )
    assert listed == (
        {"kind": "ci_telemetry", "subject_id": "run-f1", "since_seq": 5, "limit": 10},
    )


class _TransientErrorClient:
    def __init__(self) -> None:
        self.fail_status: int | None = 503
        self.captured: list[dict[str, Any]] = []

    def health(self) -> bool:
        return self.fail_status is None

    def capture(self, record: dict[str, Any]) -> CaptureResult:
        if self.fail_status == 0:
            raise JournalError(status=0, code="connection_error", message="offline")
        if self.fail_status is not None:
            code = "unauthorized" if self.fail_status == 401 else "http_error"
            raise JournalError(
                status=self.fail_status, code=code, message=f"http {self.fail_status}"
            )
        self.captured.append(record)
        return CaptureResult(status="captured", journal_seq=len(self.captured))

    def query(
        self,
        *,
        kind: str | None = None,
        subject_id: str | None = None,
        since_seq: int | None = None,
        limit: int | None = None,
    ) -> tuple[dict[str, Any], ...]:
        return tuple(self.captured)

    def checkpoint(self, visibility: str) -> int:
        return len(self.captured)


class _CoordinatedFlushClient:
    def __init__(
        self,
        captured_ids: list[str],
        lock: Any,
        *,
        offline: bool = False,
        started: Any = None,
        release: Any = None,
    ) -> None:
        self._captured_ids = captured_ids
        self._lock = lock
        self._offline = offline
        self._started = started
        self._release = release

    def health(self) -> bool:
        return not self._offline

    def capture(self, record: dict[str, Any]) -> CaptureResult:
        if self._offline:
            raise JournalError(status=0, code="connection_error", message="offline")
        if self._started is not None and self._release is not None:
            started, release = self._started, self._release
            self._started = None
            started.set()
            release.wait(timeout=5.0)
        with self._lock:
            self._captured_ids.append(str(record["record_id"]))
            seq = len(self._captured_ids)
        return CaptureResult(status="captured", journal_seq=seq)

    def query(
        self,
        *,
        kind: str | None = None,
        subject_id: str | None = None,
        since_seq: int | None = None,
        limit: int | None = None,
    ) -> tuple[dict[str, Any], ...]:
        return ()

    def checkpoint(self, visibility: str) -> int:
        return len(self._captured_ids)


def test_outbox_retains_transient_503_and_401_for_retry_without_deadletter(
    tmp_path: Path,
) -> None:
    """5xx server outages and 401/408/429 transient errors stay queued for retry."""
    backend = _TransientErrorClient()
    outbox = OutboxJournalClient(backend, outbox_path=tmp_path / "outbox.jsonl")

    backend.fail_status = 0
    assert (
        outbox.capture(_sample_record("r-503", "ci_telemetry", "ext-503", "1")).status == "queued"
    )
    assert (
        outbox.capture(_sample_record("r-401", "ci_telemetry", "ext-401", "2")).status == "queued"
    )

    backend.fail_status = 503
    assert outbox.flush() == OutboxFlushResult(flushed=0, duplicate=0, remaining=2)
    assert not outbox.deadletter_path.exists()

    backend.fail_status = 401
    assert outbox.flush() == OutboxFlushResult(flushed=0, duplicate=0, remaining=2)
    assert not outbox.deadletter_path.exists()

    backend.fail_status = None
    assert outbox.flush() == OutboxFlushResult(flushed=2, duplicate=0, remaining=0)
    assert [r["record_id"] for r in backend.captured] == ["r-503", "r-401"]


def test_outbox_overlapping_flush_and_concurrent_capture_never_loses_records(
    tmp_path: Path,
) -> None:
    """Two overlapping flush() calls plus concurrent capture() preserve every record."""
    import threading

    outbox_path = tmp_path / "outbox.jsonl"
    flushing_started = threading.Event()
    release_flush = threading.Event()
    captured_ids: list[str] = []
    lock = threading.Lock()

    offline_writer = OutboxJournalClient(
        _CoordinatedFlushClient(captured_ids, lock, offline=True), outbox_path=outbox_path
    )
    assert (
        offline_writer.capture(_sample_record("r-1", "ci_telemetry", "e-1", "a")).status == "queued"
    )
    assert (
        offline_writer.capture(_sample_record("r-2", "ci_telemetry", "e-2", "b")).status == "queued"
    )

    flusher_a = OutboxJournalClient(
        _CoordinatedFlushClient(
            captured_ids, lock, started=flushing_started, release=release_flush
        ),
        outbox_path=outbox_path,
    )
    flusher_b = OutboxJournalClient(
        _CoordinatedFlushClient(captured_ids, lock), outbox_path=outbox_path
    )

    t_a = threading.Thread(target=flusher_a.flush)
    t_a.start()
    assert flushing_started.wait(timeout=5.0)

    t_b = threading.Thread(target=flusher_b.flush)
    t_b.start()
    assert (
        offline_writer.capture(_sample_record("r-3-concurrent", "ci_telemetry", "e-3", "c")).status
        == "queued"
    )
    assert offline_writer.pending_count() >= 1

    release_flush.set()
    t_a.join(timeout=5.0)
    t_b.join(timeout=5.0)

    flusher_b.flush()
    assert not outbox_path.exists()
    assert set(captured_ids) == {"r-1", "r-2", "r-3-concurrent"}
