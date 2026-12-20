"""Conformance, concurrency, pagination, and HTTP round-trip tests for all journal stores (#649)."""

from __future__ import annotations

import json
import subprocess
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, urlsplit

import pytest

from tau.adapters.classification_telemetry.journal import JournalClassificationTelemetry
from tau.adapters.deck_journal import JournalDeckStore
from tau.adapters.journal_http import HttpJournalClient
from tau.adapters.journal_outbox import OutboxJournalClient
from tau.adapters.mail_journal import JournalMailbox
from tau.adapters.usage_store.journal import JournalUsageStore
from tau.app.ci import telemetry as ci_telemetry
from tau.app.gate import ladder as ladder_app
from tau.app.pr import provenance as pr_provenance_app
from tau.contracts.classification import CacheScope
from tau.contracts.classification_telemetry import ClassificationRecord, OutcomeRecord
from tau.contracts.journal import JournalError
from tau.contracts.usage import Harness, Reading
from tau.domain.journal import build_journal_record, query_all, record_dedupe_key
from tau.domain.pr_provenance import PRProvenanceRecord

REPO_ROOT = Path(__file__).resolve().parents[2]
JOURNAL_SCHEMA = REPO_ROOT / "schemas" / "journal.cue"


class _FilteredJournalHTTPServer:
    """In-process HTTP server mirroring Tau.Entrypoints.Journal.Router filtering & idempotency."""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []
        self._seen_keys: set[tuple[str, str, str, str, str] | str] = set()
        self._seen_record_ids: set[tuple[str, str]] = set()
        self._lock = threading.Lock()
        server_ref = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                del format, args

            def _send_json(self, status: int, body: dict[str, Any]) -> None:
                raw = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                status, body = server_ref.handle_get(self.path)
                self._send_json(status, body)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                status, body = server_ref.handle_post(self.path, payload)
                self._send_json(status, body)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def handle_get(self, path: str) -> tuple[int, dict[str, Any]]:
        parsed = urlsplit(path)
        if parsed.path == "/healthz":
            return 200, {"status": "ok"}
        if parsed.path != "/v1/journal/records":
            return 404, {"error": "not_found"}
        qs = parse_qs(parsed.query)
        kind = qs.get("kind", [None])[0]
        subject_id = qs.get("subject_id", [None])[0]
        since_seq = int(qs["since_seq"][0]) if "since_seq" in qs else None
        limit = int(qs["limit"][0]) if "limit" in qs else 1000
        with self._lock:
            matched = [
                rec
                for rec in self.records
                if _matches_query(rec, kind=kind, subject_id=subject_id, since_seq=since_seq)
            ]
        return 200, {"records": matched[:limit]}

    def handle_post(self, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if path != "/v1/journal/records":
            return 404, {"error": "not_found"}
        key = record_dedupe_key(body)
        subj_raw: object = body.get("subject")
        vis = (
            str(cast(dict[str, Any], subj_raw).get("visibility", ""))
            if isinstance(subj_raw, dict)
            else ""
        )
        rec_id = str(body.get("record_id", ""))
        with self._lock:
            if key is not None and key in self._seen_keys:
                return 200, {"status": "duplicate"}
            if vis and rec_id and (vis, rec_id) in self._seen_record_ids:
                return 409, {"error": "duplicate_record_id"}
            seq = len(self.records) + 1
            stored = dict(body)
            stored["journal_seq"] = seq
            self.records.append(stored)
            if key is not None:
                self._seen_keys.add(key)
            if vis and rec_id:
                self._seen_record_ids.add((vis, rec_id))
        return 201, {"status": "captured", "journal_seq": seq}

    @property
    def base_url(self) -> str:
        host, port = self._httpd.server_address[:2]
        return f"http://{host!s}:{port}"

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


def _matches_query(
    rec: dict[str, Any],
    *,
    kind: str | None,
    subject_id: str | None,
    since_seq: int | None,
) -> bool:
    subj = cast(dict[str, Any], rec["subject"])
    if kind and subj.get("kind") != kind:
        return False
    if subject_id and subj.get("external_id") != subject_id:
        return False
    return not (since_seq is not None and int(rec["journal_seq"]) <= since_seq)


def _cue_vet_journal_record(record: dict[str, Any]) -> None:
    proc = subprocess.run(
        ["cue", "vet", "-c", "-d", "#JournalRecord", str(JOURNAL_SCHEMA), "json:", "-"],
        input=json.dumps(record).encode("utf-8"),
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, f"CUE validation failed: {proc.stderr.decode()}\nRecord: {record}"


def test_all_six_stores_and_pr_provenance_conform_to_cue_and_http_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = _FilteredJournalHTTPServer()
    try:
        http_client = HttpJournalClient(server.base_url)

        # 1. JournalMailbox
        mailbox = JournalMailbox(journal_client=http_client)
        mailbox.deliver("claude", "msg-1", "hello")
        assert mailbox.unread("claude") == ("msg-1",)
        assert mailbox.take("claude", "msg-1") == "hello"
        assert mailbox.take("claude", "msg-1") is None
        mailbox.beat("claude", datetime(2026, 12, 20, 12, 0, tzinfo=UTC))
        assert "claude" in mailbox.heartbeats()

        # 2. JournalDeckStore
        deck = JournalDeckStore(journal_client=http_client)
        deck_path = tmp_path / "deck.jsonl"
        ledger_path = tmp_path / "ledger.jsonl"
        deck.write_lines_atomic(deck_path, ('{"id":"c1"}',))
        assert deck.read_raw_lines(deck_path) == ('{"id":"c1"}',)
        deck.append_ledger(ledger_path, {"event": "CardSent", "id": "c1"})
        assert deck.read_ledger(ledger_path) == ({"event": "CardSent", "id": "c1"},)

        # 3. JournalUsageStore
        usage = JournalUsageStore(journal_client=http_client)
        now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
        reading = Reading(Harness.CLAUDE, "five_hour", now, now + timedelta(hours=5), 42.5)
        usage.append((reading,))
        assert usage.read() == (reading,)

        # 4. JournalClassificationTelemetry
        cls_store = JournalClassificationTelemetry(journal_client=http_client)
        cls_rec = ClassificationRecord(
            record_id="cls_001",
            recorded_at="2026-12-20T12:00:00Z",
            content_hash="a" * 64,
            artifact_ref="pr:1",
            task_name="safety",
            question_kind="choice",
            model="test-model",
            model_version="1",
            server_build="dev",
            debias=1,
            probabilities={"yes": 0.9, "no": 0.1},
            predicted_label="yes",
            raw_label="yes",
            confidence=0.9,
            abstained=False,
            route="passed",
            route_reasons=(),
            latency_ms=12.0,
            cache_scope=CacheScope(value="public"),
        )
        out_rec = OutcomeRecord(
            outcome_id="out_001",
            recorded_at="2026-12-20T12:05:00Z",
            content_hash="a" * 64,
            artifact_ref="pr:1",
            task_name="safety",
            observed_label="yes",
            source="github_review",
            provenance="review",
            cache_scope=CacheScope(value="public"),
        )
        cls_store.append_classification(cls_rec)
        cls_store.append_outcome(out_rec)
        assert cls_store.read_classifications(CacheScope(value="public")) == (cls_rec,)
        assert cls_store.read_outcomes(CacheScope(value="public")) == (out_rec,)
        assert cls_store.read_classifications(CacheScope(value="principal")) == ()

        # 5. ci.telemetry
        def _fake_emit(_root: Path, _start: int) -> dict[str, Any]:
            return {
                "schema_version": "1.0.0",
                "run_id": "101",
                "repo": "e0da/tau",
                "workflow": "ci",
                "job": "py-tests",
                "tier": "pr",
                "commit_sha": "a" * 40,
                "outcome": "success",
                "duration_ms": 500,
                "timestamp": "2026-12-20T12:00:00Z",
            }

        monkeypatch.setattr(ci_telemetry, "emit_telemetry_event", _fake_emit)
        ci_telemetry.create(tmp_path, start_ms=0, journal_client=http_client, visibility="public")
        summaries = ci_telemetry.list(repo="e0da/tau", journal_client=http_client)
        assert len(summaries) == 1

        # 6. gate.ladder (two runs on same head_sha in same second must not collide)
        r1 = ladder_app.run("abc123", "diff", journal_client=http_client)
        r2 = ladder_app.run("abc123", "diff", journal_client=http_client)
        assert r1.head_sha == "abc123" and r2.head_sha == "abc123"
        loaded = ladder_app.status(head_sha="abc123", journal_client=http_client)
        assert loaded is not None and loaded.head_sha == "abc123"

        # 7. pr.provenance
        prov = PRProvenanceRecord(
            repo="e0da/tau",
            pr_number=669,
            author="dev",
            agent="builder",
            model="gemini",
            head_sha="b" * 40,
            base_branch="main",
            merged=True,
            cycle_time_seconds=120.0,
            rework_count=1,
            recorded_at="2026-12-20T12:00:00Z",
        )
        pr_provenance_app.create(prov, journal_client=http_client)
        assert pr_provenance_app.list(repo="e0da/tau", journal_client=http_client) == (prov,)

        # Every single captured record must strictly pass CUE `#JournalRecord` validation
        assert len(server.records) >= 10
        for rec in server.records:
            _cue_vet_journal_record(rec)
    finally:
        server.close()


def test_concurrent_mail_take_is_at_most_once(tmp_path: Path) -> None:
    outbox = OutboxJournalClient(None, outbox_path=tmp_path / "outbox.jsonl")
    mailbox = JournalMailbox(journal_client=outbox)
    mailbox.deliver("claude", "race-msg", "secret-payload")

    results: list[str | None] = []
    lock = threading.Lock()
    barrier = threading.Barrier(8)

    def _worker() -> None:
        barrier.wait()
        body = mailbox.take("claude", "race-msg")
        with lock:
            results.append(body)

    threads = [threading.Thread(target=_worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results.count("secret-payload") == 1
    assert results.count(None) == 7


def test_query_all_pages_past_page_size_and_heartbeats_take_max(tmp_path: Path) -> None:
    outbox = OutboxJournalClient(None, outbox_path=tmp_path / "outbox.jsonl")
    for idx in range(25):
        outbox.capture(
            build_journal_record(
                kind="usage_metric",
                external_id="claude:five_hour",
                payload={"idx": idx},
            )
        )
    all_recs = query_all(outbox, kind="usage_metric", page_size=7)
    assert len(all_recs) == 25

    # Heartbeats aggregate by max timestamp regardless of arrival order
    mailbox = JournalMailbox(journal_client=outbox)
    t_new = datetime(2026, 12, 20, 15, 0, tzinfo=UTC)
    t_old = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
    mailbox.beat("claude", t_new)
    mailbox.beat("claude", t_old)
    assert mailbox.heartbeats()["claude"] == t_new


def test_outbox_query_merges_local_and_propagates_remote_connection_error(tmp_path: Path) -> None:
    server = _FilteredJournalHTTPServer()
    try:
        http_client = HttpJournalClient(server.base_url)
        outbox_path = tmp_path / "outbox.jsonl"

        # Queue one record while offline
        offline = OutboxJournalClient(None, outbox_path=outbox_path)
        rec_local = build_journal_record(kind="usage_metric", external_id="local", payload={"v": 1})
        offline.capture(rec_local)

        # Capture one record remotely
        rec_remote = build_journal_record(
            kind="usage_metric", external_id="remote", payload={"v": 2}
        )
        http_client.capture(rec_remote)

        # Online client merges remote + still-queued local records
        online = OutboxJournalClient(http_client, outbox_path=outbox_path)
        merged = online.query(kind="usage_metric")
        assert len(merged) == 2

        # When remote is unreachable, query() MUST propagate JournalError (no split-brain)
        dead_http = HttpJournalClient("http://127.0.0.1:1", timeout=0.2)
        broken = OutboxJournalClient(dead_http, outbox_path=outbox_path)
        with pytest.raises(JournalError):
            broken.query(kind="usage_metric")
    finally:
        server.close()


def test_deck_multi_empty_and_revert_over_strict_http_journal(tmp_path: Path) -> None:
    """Distinct empty decks do not 409 collide, and [A]->[A,B]->[A] revert persists."""
    server = _FilteredJournalHTTPServer()
    try:
        http = HttpJournalClient(base_url=server.base_url, token=None)
        outbox = OutboxJournalClient(http, outbox_path=tmp_path / "outbox.jsonl")
        store = JournalDeckStore(journal_client=outbox)

        deck_a = tmp_path / "deck_a.jsonl"
        deck_b = tmp_path / "deck_b.jsonl"
        store.write_lines_atomic(deck_a, ())
        store.write_lines_atomic(deck_b, ())
        assert store.read_raw_lines(deck_a) == ()
        assert store.read_raw_lines(deck_b) == ()

        store.write_lines_atomic(deck_a, ("A",))
        store.write_lines_atomic(deck_a, ("A", "B"))
        store.write_lines_atomic(deck_a, ("A",))
        assert store.read_raw_lines(deck_a) == ("A",)
    finally:
        server.close()


def test_query_all_mixed_remote_and_local_pagination_has_no_drops_or_dupes(
    tmp_path: Path,
) -> None:
    """query_all(page_size=5) across 9 remote + 4 local records yields exact 13 unique rows."""
    from tau.domain.journal import build_journal_record, query_all

    server = _FilteredJournalHTTPServer()
    try:
        http = HttpJournalClient(base_url=server.base_url, token=None)
        outbox_path = tmp_path / "outbox.jsonl"
        for i in range(9):
            http.capture(
                build_journal_record(
                    kind="ci_telemetry",
                    external_id=f"remote-{i}",
                    payload={"idx": i, "origin": "remote"},
                )
            )
        offline_only = OutboxJournalClient(None, outbox_path=outbox_path)
        for j in range(4):
            offline_only.capture(
                build_journal_record(
                    kind="ci_telemetry",
                    external_id=f"local-{j}",
                    payload={"idx": j, "origin": "local"},
                )
            )

        mixed = OutboxJournalClient(http, outbox_path=outbox_path)
        rows = query_all(mixed, kind="ci_telemetry", page_size=5)
        ext_ids = [str(r["subject"]["external_id"]) for r in rows]
        assert len(rows) == 13
        assert len(set(ext_ids)) == 13
        assert ext_ids[:9] == [f"remote-{i}" for i in range(9)]
        assert ext_ids[9:] == [f"local-{j}" for j in range(4)]
    finally:
        server.close()
