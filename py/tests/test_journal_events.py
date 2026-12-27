"""Unit tests for the stdlib journal SSE client adapter."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import pytest

from tau.adapters import journal_events
from tau.contracts.journal import GithubWakeEvent, JournalError


class _FakeStreamResponse:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    def __enter__(self) -> _FakeStreamResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def __iter__(self) -> Any:
        return iter(self._chunks)


def _sample_record(
    seq: int = 42,
    *,
    event_type: str = "pull_request_review",
    repo: str = "example/repo",
    external_id: str = "pr:example/repo#17",
) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "journal_seq": seq,
        "record_id": f"github-{seq}",
        "subject": {
            "visibility": "private:ring",
            "repo": repo,
            "kind": "github_event",
            "external_id": external_id,
        },
        "payload": {
            "event_type": event_type,
            "body": {"action": "submitted"},
            "trust_boundary": "ring",
        },
    }


def test_parse_sse_lines_handles_multiline_comments_and_timeout() -> None:
    lines = [
        ": keepalive\n",
        "\n",
        "id: 10\n",
        "event: check_ready\n",
        'data: {"part": 1,\n',
        'data: "part2": 2}\r\n',
        "\r\n",
        ": heartbeat\n",
        "event: timeout\n",
        'data: {"reason":"deadline_exceeded"}\n',
        "\n",
        "event: incomplete\n",
        'data: {"dropped": true}\n',
    ]

    frames = list(journal_events.parse_sse_lines(lines))

    assert frames == [
        ("check_ready", '{"part": 1,\n"part2": 2}', "10"),
        ("timeout", '{"reason":"deadline_exceeded"}', None),
    ]


def test_decode_github_wake_event_fails_closed_on_malformed_json_and_fields() -> None:
    with pytest.raises(JournalError) as exc_info:
        journal_events.decode_github_wake_event("check_ready", "{not-json", "1")
    assert exc_info.value.code == "invalid_event"

    with pytest.raises(JournalError):
        journal_events.decode_github_wake_event("check_ready", '["not-an-object"]', "1")

    record = _sample_record(seq=99)
    with pytest.raises(JournalError):
        journal_events.decode_github_wake_event("check_ready", json.dumps(record), "100")

    bad_subject = _sample_record(seq=5)
    bad_subject["subject"] = {"repo": "example/repo"}
    with pytest.raises(JournalError):
        journal_events.decode_github_wake_event("check_ready", json.dumps(bad_subject), "5")


def test_stream_github_events_verifies_headers_params_and_deadline_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_requests: list[tuple[urllib.request.Request, float | None]] = []
    rec1 = _sample_record(seq=11, event_type="pull_request_review")
    rec2 = _sample_record(
        seq=12,
        event_type="release",
        external_id="release:example/repo:v1.2.3",
    )

    body_lines = [
        b": keepalive\n",
        b"\n",
        b"id: 11\n",
        b"event: check_ready\n",
        f"data: {json.dumps(rec1)}\n".encode(),
        b"\n",
        b"id: 12\n",
        b"event: reconcile_release_rollout\n",
        f"data: {json.dumps(rec2)}\n".encode(),
        b"\n",
        b"event: timeout\n",
        b'data: {"reason":"deadline_exceeded"}\n',
        b"\n",
        b"id: 13\n",
        b"event: should_not_yield\n",
        f"data: {json.dumps(_sample_record(seq=13))}\n".encode(),
        b"\n",
    ]

    class _FakeOpener:
        def open(
            self, req: urllib.request.Request, timeout: float | None = None
        ) -> _FakeStreamResponse:
            captured_requests.append((req, timeout))
            return _FakeStreamResponse(body_lines)

    monkeypatch.setattr(journal_events, "_OPENER", _FakeOpener())

    events = list(
        journal_events.stream_github_events(
            "https://journal.example.test/",
            token="secret-token",  # noqa: S106
            repo="example/repo",
            events=("pull_request_review", "release"),
            since_seq=10,
            timeout_ms=15_000,
            max_events=2,
        )
    )

    assert len(captured_requests) == 1
    req, timeout = captured_requests[0]
    assert req.get_method() == "GET"
    assert req.get_header("Accept") == "text/event-stream"
    assert req.get_header("Authorization") == "Bearer secret-token"
    assert timeout == 20.0

    parsed = urllib.parse.urlsplit(req.full_url)
    assert parsed.path == "/v1/events/stream"
    query = urllib.parse.parse_qs(parsed.query)
    assert query == {
        "repo": ["example/repo"],
        "events": ["pull_request_review,release"],
        "since_seq": ["10"],
        "timeout_ms": ["15000"],
        "max_events": ["2"],
    }

    assert events == [
        GithubWakeEvent(
            seq=11,
            wake="check_ready",
            event_type="pull_request_review",
            repo="example/repo",
            external_id="pr:example/repo#17",
            record=rec1,
        ),
        GithubWakeEvent(
            seq=12,
            wake="reconcile_release_rollout",
            event_type="release",
            repo="example/repo",
            external_id="release:example/repo:v1.2.3",
            record=rec2,
        ),
    ]


def test_stream_github_events_maps_http_and_url_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(JournalError) as bad_url_err:
        list(
            journal_events.stream_github_events(
                "file:///etc/passwd",
                token="tok",  # noqa: S106
                repo="example/repo",
            )
        )
    assert bad_url_err.value.code == "invalid_base_url"

    class _ErrorOpener:
        def open(self, req: urllib.request.Request, timeout: float | None = None) -> Any:
            raise urllib.error.HTTPError(
                req.full_url,
                403,
                "Forbidden",
                {},  # type: ignore[arg-type]
                io.BytesIO(b'{"error":"forbidden_subscription"}'),
            )

    monkeypatch.setattr(journal_events, "_OPENER", _ErrorOpener())

    with pytest.raises(JournalError) as http_err:
        list(
            journal_events.stream_github_events(
                "http://127.0.0.1:4080",
                token="tok",  # noqa: S106
                repo="example/repo",
            )
        )
    assert http_err.value.status == 403
    assert http_err.value.code == "forbidden_subscription"
