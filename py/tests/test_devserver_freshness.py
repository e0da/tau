"""Tests for dev-server served module freshness verification (#728)."""

from __future__ import annotations

import hashlib
import http.client
import http.server
import json
import math
import threading
import urllib.request
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import pytest

from tau.adapters.devserver_http import HttpDevServerFetcher
from tau.contracts.devserver import DevServerFetchError
from tau.domain.prepush_gate import (
    PrePushConfigError,
    PrePushGateReport,
    evaluate_devserver_freshness,
    format_prepush_gate_report,
    prepush_gate_report_payload,
    validate_devserver_url,
)
from tau.entrypoints.cli import main as cli_main


def _run_cli(argv: list[str]) -> int:
    try:
        cli_main(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1
    return 0


class _StubDevServer:
    """Controllable local HTTP server simulating a dev server with watcher disabled."""

    def __init__(self) -> None:
        self.body: bytes = b""
        self.status: int = 200
        self.redirect_to: str | None = None


@contextmanager
def _run_stub_devserver(stub: _StubDevServer) -> Generator[str]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if stub.redirect_to is not None:
                self.send_response(302)
                self.send_header("Location", stub.redirect_to)
                self.end_headers()
                return
            self.send_response(stub.status)
            self.send_header("Content-Type", "application/javascript")
            self.send_header("Content-Length", str(len(stub.body)))
            self.end_headers()
            self.wfile.write(stub.body)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_evaluate_freshness_hash_match() -> None:
    payload = b"export const version = 1;\n"
    verdict = evaluate_devserver_freshness(payload, payload)
    expected_sha = hashlib.sha256(payload).hexdigest()
    assert verdict.ok is True
    assert verdict.mode == "hash"
    assert verdict.disk_sha256 == expected_sha
    assert verdict.served_sha256 == expected_sha
    assert verdict.reason == "ok"


def test_evaluate_freshness_hash_mismatch_fails_closed() -> None:
    disk = b"export const version = 2;\n"
    served = b"export const version = 1;\n"
    verdict = evaluate_devserver_freshness(disk, served)
    assert verdict.ok is False
    assert verdict.mode == "hash"
    assert verdict.disk_sha256 != verdict.served_sha256
    assert "hash mismatch" in verdict.reason


def test_evaluate_freshness_empty_response_and_fetch_error_fail_closed() -> None:
    disk = b"export const x = 1;\n"
    empty_verdict = evaluate_devserver_freshness(disk, b"")
    assert empty_verdict.ok is False
    assert empty_verdict.served_sha256 == ""
    assert empty_verdict.reason == "empty served response"

    err_verdict = evaluate_devserver_freshness(disk, None, fetch_error="connection refused")
    assert err_verdict.ok is False
    assert err_verdict.served_sha256 == ""
    assert "fetch_error: connection refused" in err_verdict.reason


def test_evaluate_freshness_marker_mode() -> None:
    disk_ts = b'export const CANARY: string = "fresh-canary-42";\n'
    served_js = b'export const CANARY = "fresh-canary-42";\n'
    stale_js = b'export const CANARY = "stale-canary-01";\n'

    ok_verdict = evaluate_devserver_freshness(disk_ts, served_js, marker="fresh-canary-42")
    assert ok_verdict.ok is True
    assert ok_verdict.mode == "marker"
    assert ok_verdict.reason == "ok"

    stale_verdict = evaluate_devserver_freshness(disk_ts, stale_js, marker="fresh-canary-42")
    assert stale_verdict.ok is False
    assert stale_verdict.mode == "marker"
    assert stale_verdict.reason == "marker not found in served module"

    missing_disk = evaluate_devserver_freshness(disk_ts, served_js, marker="nonexistent-canary")
    assert missing_disk.ok is False
    assert missing_disk.reason == "marker not found in disk file"

    empty_marker = evaluate_devserver_freshness(disk_ts, served_js, marker="")
    assert empty_marker.ok is False
    assert empty_marker.reason == "empty marker"


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:5173/src/app.ts",
        "http://127.0.0.1:3000/main.js",
        "http://[::1]:5173/src/app.ts",
        "https://localhost:8443/app.js",
    ],
)
def test_validate_devserver_url_allows_loopback(url: str) -> None:
    assert validate_devserver_url(url) == url


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "file:///etc/passwd",
        "ftp://localhost/app.js",
        "http://example.com/app.js",
        "http://169.254.169.254/latest/meta-data/",
        "http://user:pass@localhost:5173/app.js",
        "http://[::1]evil.com/app.js",
        "http://localhost:abc/app.js",
        "http://localhost:0/app.js",
        "http://localhost:70000/app.js",
        "http://localhost:/app.js",
    ],
)
def test_validate_devserver_url_rejects_ssrf_and_invalid(bad_url: str) -> None:
    with pytest.raises(PrePushConfigError):
        validate_devserver_url(bad_url)


def test_http_adapter_refuses_redirect_and_http_error() -> None:
    stub = _StubDevServer()
    fetcher = HttpDevServerFetcher()
    with _run_stub_devserver(stub) as base_url:
        stub.redirect_to = "http://169.254.169.254/latest/meta-data/"
        with pytest.raises(DevServerFetchError, match="redirect refused"):
            fetcher.fetch_bytes(f"{base_url}/src/app.js")

        stub.redirect_to = None
        stub.status = 500
        stub.body = b"internal error"
        with pytest.raises(DevServerFetchError, match="HTTP 500"):
            fetcher.fetch_bytes(f"{base_url}/src/app.js")


def test_red_green_fixture_stale_devserver_fails_closed_then_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Red-green fixture (#728): editing disk while watcher is disabled MUST fail closed."""
    module_file = tmp_path / "app.js"
    v1 = b'export const banner = "v1";\n'
    v2 = b'export const banner = "v2";\n'
    module_file.write_bytes(v1)

    stub = _StubDevServer()
    stub.body = v1

    with _run_stub_devserver(stub) as base_url:
        url = f"{base_url}/src/app.js"

        # 1. Initial sync: server serves v1 matching disk -> PASS (exit 0)
        rc = _run_cli(
            [
                "gate",
                "check",
                "--freshness-url",
                url,
                "--freshness-file",
                str(module_file),
                "--json",
            ]
        )
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["accepted"] is True
        assert payload["freshness"]["ok"] is True
        assert payload["freshness"]["mode"] == "hash"

        # 2. RED: edit file on disk while dev server (watcher disabled) serves v1 -> exit 1
        module_file.write_bytes(v2)
        rc = _run_cli(
            [
                "gate",
                "check",
                "--freshness-url",
                url,
                "--freshness-file",
                str(module_file),
                "--json",
            ]
        )
        assert rc == 1
        payload = json.loads(capsys.readouterr().out)
        assert payload["accepted"] is False
        assert payload["freshness"]["ok"] is False
        assert "hash mismatch" in payload["freshness"]["reason"]

        # 3. GREEN: dev server restarted / reloaded and now serves v2 -> PASS (exit 0)
        stub.body = v2
        rc = _run_cli(
            ["gate", "check", "--freshness-url", url, "--freshness-file", str(module_file)]
        )
        assert rc == 0
        out = capsys.readouterr().out
        assert "freshness PASS (hash):" in out


def test_cli_freshness_marker_mode_transpiled_module(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ts_file = tmp_path / "widget.ts"
    ts_file.write_text('export const CANARY: string = "canary-v2";\n', encoding="utf-8")

    stub = _StubDevServer()
    stub.body = b'export const CANARY = "canary-v1";\n'

    with _run_stub_devserver(stub) as base_url:
        url = f"{base_url}/src/widget.ts"

        # Stale transpiled module -> exit 1
        rc = _run_cli(
            [
                "gate",
                "check",
                "--freshness-url",
                url,
                "--freshness-file",
                str(ts_file),
                "--freshness-marker",
                "canary-v2",
                "--json",
            ]
        )
        assert rc == 1
        payload = json.loads(capsys.readouterr().out)
        assert payload["accepted"] is False
        assert payload["freshness"]["mode"] == "marker"
        assert payload["freshness"]["reason"] == "marker not found in served module"

        # Updated transpiled module -> exit 0
        stub.body = b'export const CANARY = "canary-v2";\n'
        rc = _run_cli(
            [
                "gate",
                "check",
                "--freshness-url",
                url,
                "--freshness-file",
                str(ts_file),
                "--freshness-marker",
                "canary-v2",
                "--json",
            ]
        )
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["accepted"] is True
        assert payload["freshness"]["ok"] is True


def test_cli_freshness_config_errors_exit_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module_file = tmp_path / "app.js"
    module_file.write_text("export const x = 1;\n", encoding="utf-8")

    # Non-localhost URL rejected fail-closed with exit 2
    rc = _run_cli(
        [
            "gate",
            "check",
            "--freshness-url",
            "http://example.com/app.js",
            "--freshness-file",
            str(module_file),
        ]
    )
    assert rc == 2
    assert "not in allowed local hosts" in capsys.readouterr().err

    # Missing paired flag -> exit 2
    rc = _run_cli(["gate", "check", "--freshness-url", "http://127.0.0.1:5173/app.js"])
    assert rc == 2
    assert "must be provided together" in capsys.readouterr().err


def test_report_payload_and_formatting_with_freshness() -> None:
    verdict = evaluate_devserver_freshness(b"abc", b"xyz")
    report = PrePushGateReport(plan=None, worktree=None, freshness=verdict)
    assert report.accepted is False
    payload = prepush_gate_report_payload(report)
    assert payload["accepted"] is False
    assert isinstance(payload["freshness"], dict)
    rendered = format_prepush_gate_report(report)
    assert "freshness REFUSE (hash):" in rendered


@pytest.mark.parametrize("bad_timeout", [0.0, -1.0, math.nan, math.inf, -math.inf])
def test_non_finite_or_non_positive_timeout_rejected(
    bad_timeout: float, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fetcher = HttpDevServerFetcher()
    with pytest.raises(DevServerFetchError, match="finite and positive"):
        fetcher.fetch_bytes("http://127.0.0.1:5173/app.js", timeout_s=bad_timeout)

    module_file = tmp_path / "app.js"
    module_file.write_text("export const x = 1;\n", encoding="utf-8")
    rc = _run_cli(
        [
            "gate",
            "check",
            "--freshness-url",
            "http://127.0.0.1:5173/app.js",
            "--freshness-file",
            str(module_file),
            f"--freshness-timeout={bad_timeout}",
        ]
    )
    assert rc == 2
    assert "finite and positive" in capsys.readouterr().err


def test_http_adapter_disables_proxies_and_wraps_http_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Even with HTTP_PROXY pointing to an unreachable remote proxy, localhost fetch succeeds
    monkeypatch.setenv("HTTP_PROXY", "http://192.0.2.1:9")
    monkeypatch.setenv("http_proxy", "http://192.0.2.1:9")
    stub = _StubDevServer()
    stub.body = b"export const ok = true;\n"
    fetcher = HttpDevServerFetcher()
    with _run_stub_devserver(stub) as base_url:
        assert fetcher.fetch_bytes(f"{base_url}/app.js") == stub.body

    # Unhandled http.client.HTTPException is wrapped in DevServerFetchError
    def _boom(*args: object, **kwargs: object) -> object:
        raise http.client.RemoteDisconnected("closed without response")

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", _boom)
    with pytest.raises(DevServerFetchError, match="network error:"):
        fetcher.fetch_bytes("http://127.0.0.1:5173/app.js")
