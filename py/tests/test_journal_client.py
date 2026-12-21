"""End-to-end tests for HttpJournalClient and tau.app.journal (#403)."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

import pytest

from tau.adapters.journal_http import HttpJournalClient
from tau.app import journal as journal_app
from tau.contracts.journal import CaptureResult, JournalError

_FIXTURE_PATH = Path(__file__).resolve().parents[2] / "schemas" / "conformance" / "journal.json"


class _JournalState:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []
        self.seen_keys: set[tuple[str, str]] = set()
        self.seen_ids: set[tuple[str, str]] = set()
        self.checkpoints: dict[str, int] = {}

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
        self.checkpoints[vis] = seq
        return 201, {"status": "captured", "journal_seq": seq}


class _JournalHTTPServer(ThreadingHTTPServer):
    state: _JournalState


class _Handler(BaseHTTPRequestHandler):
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
        tokens = {
            "Bearer public-token": ["public"],
            "Bearer private-token": ["public", "private:acme"],
        }
        return tokens.get(self.headers.get("Authorization") or "")

    def do_GET(self) -> None:
        state = cast(_JournalHTTPServer, self.server).state
        if self.path == "/healthz":
            self._send(200, {"status": "ok"})
            return
        allowed = self._auth()
        if allowed is None:
            self._send(401, {"error": "unauthorized"})
            return
        if self.path == "/v1/journal/records":
            visible = [r for r in state.records if r["subject"]["visibility"] in allowed]
            self._send(200, {"records": visible})
        elif self.path.startswith("/v1/journal/checkpoint/"):
            vis = self.path.removeprefix("/v1/journal/checkpoint/").replace("%3A", ":")
            seq = state.checkpoints.get(vis, 0) if vis in allowed else 0
            self._send(200, {"visibility": vis, "journal_seq": seq})
        else:
            self._send(404, {"error": "not_found"})

    def do_POST(self) -> None:
        state = cast(_JournalHTTPServer, self.server).state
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


class _StubJournalServer:
    def __init__(self) -> None:
        self._httpd = _JournalHTTPServer(("127.0.0.1", 0), _Handler)
        self._httpd.state = _JournalState()
        self.base_url = f"http://127.0.0.1:{self._httpd.server_port}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


def test_http_journal_client_end_to_end() -> None:
    server = _StubJournalServer()
    try:
        fixture = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))
        pub_rec = next(c for c in fixture["cases"] if c["id"] == "idempotent_capture")["record"]
        priv_rec = next(c for c in fixture["cases"] if c["id"] == "visibility_isolation")[
            "private_record"
        ]

        pub_client = HttpJournalClient(server.base_url, "public-token")
        priv_client = HttpJournalClient(server.base_url, "private-token")
        anon_client = HttpJournalClient(server.base_url)

        assert journal_app.check(journal_client=pub_client) is True
        assert journal_app.create(pub_rec, journal_client=pub_client) == CaptureResult(
            status="captured", journal_seq=1
        )
        assert journal_app.create(pub_rec, journal_client=pub_client) == CaptureResult(
            status="duplicate", journal_seq=None
        )
        assert journal_app.get("public", journal_client=pub_client) == 1

        with pytest.raises(JournalError) as exc_conflict:
            journal_app.create({**pub_rec, "content_hash": "c" * 64}, journal_client=pub_client)
        assert exc_conflict.value.status == 409
        assert exc_conflict.value.code == "duplicate_record_id"

        with pytest.raises(JournalError) as exc_forbidden:
            journal_app.create(priv_rec, journal_client=pub_client)
        assert exc_forbidden.value.status == 403

        with pytest.raises(JournalError) as exc_unauth:
            journal_app.list(journal_client=anon_client)
        assert exc_unauth.value.status == 401

        assert journal_app.create(priv_rec, journal_client=priv_client) == CaptureResult(
            status="captured", journal_seq=2
        )
        assert len(journal_app.list(journal_client=pub_client)) == 1
        assert len(journal_app.list(journal_client=priv_client)) == 2
        assert journal_app.get("private:acme", journal_client=pub_client) == 0
        assert journal_app.get("private:acme", journal_client=priv_client) == 2
    finally:
        server.close()


def test_http_journal_client_rejects_non_http_scheme() -> None:
    with pytest.raises(JournalError) as exc:
        HttpJournalClient("file:///etc/passwd")
    assert exc.value.code == "invalid_base_url"


@pytest.mark.integration
def test_http_journal_client_blocks_redirects_and_maps_malformed_json_and_timeouts() -> None:
    import time

    redirect_seen_auth: list[str | None] = []

    class _EdgeHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/v1/journal/records":
                port = cast(ThreadingHTTPServer, self.server).server_port
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{port}/leaked")
                self.end_headers()
            elif self.path == "/leaked":
                redirect_seen_auth.append(self.headers.get("Authorization"))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"records": []}')
            elif self.path == "/healthz":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b"{not-valid-json")
            elif self.path.startswith("/v1/journal/checkpoint/"):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "100")
                self.end_headers()
                self.wfile.write(b'{"journal_seq":')
                self.wfile.flush()
                time.sleep(0.3)

        def do_POST(self) -> None:
            self.send_response(503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "100")
            self.end_headers()
            self.wfile.write(b'{"error":')
            self.wfile.flush()
            time.sleep(0.3)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _EdgeHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        client = HttpJournalClient(
            f"http://127.0.0.1:{httpd.server_port}", "synthetic-secret-token", timeout=0.05
        )
        with pytest.raises(JournalError) as exc_redir:
            client.query()
        assert exc_redir.value.status == 302
        assert redirect_seen_auth == []

        with pytest.raises(JournalError) as exc_json:
            client.health()
        assert exc_json.value.code == "invalid_response"

        with pytest.raises(JournalError) as exc_timeout:
            client.checkpoint("public")
        assert exc_timeout.value.code == "connection_error"

        with pytest.raises(JournalError) as exc_err_timeout:
            client.capture({"record_id": "x"})
        assert exc_err_timeout.value.status == 503
        assert exc_err_timeout.value.code == "http_error"
    finally:
        httpd.shutdown()
        httpd.server_close()
