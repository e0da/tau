"""Stdlib SSE client adapter for the tau durable journal event stream."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable, Iterator, Sequence
from typing import Any, cast

from tau.contracts.journal import GithubWakeEvent, JournalError

_MAX_TIMEOUT_MS = 300_000
_MAX_EVENTS_LIMIT = 1_000


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(  # type: ignore[override]
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        raise urllib.error.HTTPError(
            req.full_url, code, f"Redirect not allowed: {msg}", headers, fp
        )


_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def parse_sse_lines(lines: Iterable[str]) -> Iterator[tuple[str, str, str | None]]:
    """Parse SSE text lines into `(event, data, event_id)` frames."""
    event_name: str | None = None
    event_id: str | None = None
    data_lines: list[str] = []

    for raw_line in lines:
        line = raw_line.rstrip("\r\n")
        if line == "":
            if data_lines:
                yield (event_name or "message", "\n".join(data_lines), event_id)
            event_name = None
            event_id = None
            data_lines = []
            continue
        if line.startswith(":"):
            continue
        field, value = _split_sse_field(line)
        if field == "event":
            event_name = value
        elif field == "data":
            data_lines.append(value)
        elif field == "id" and "\x00" not in value:
            event_id = value


def _split_sse_field(line: str) -> tuple[str, str]:
    field, sep, value = line.partition(":")
    if not sep:
        return field, ""
    if value.startswith(" "):
        return field, value[1:]
    return field, value


def decode_github_wake_event(event: str, data: str, event_id: str | None) -> GithubWakeEvent:
    """Decode and validate a GitHub wake SSE frame into a `GithubWakeEvent`."""
    if not event:
        raise JournalError(500, "invalid_event", "Missing SSE event name")
    record = _decode_json_object(data)
    seq = _extract_seq(record, event_id)
    repo, external_id = _extract_subject(record)
    event_type = _extract_event_type(record)
    return GithubWakeEvent(
        seq=seq,
        wake=event,
        event_type=event_type,
        repo=repo,
        external_id=external_id,
        record=record,
    )


def _decode_json_object(raw: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as err:
        raise JournalError(500, "invalid_event", f"Malformed SSE JSON: {err}") from err
    if not isinstance(parsed, dict):
        raise JournalError(500, "invalid_event", "Expected JSON object in SSE data")
    return cast(dict[str, Any], parsed)


def _extract_seq(record: dict[str, Any], event_id: str | None) -> int:
    seq = record.get("journal_seq")
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 0:
        raise JournalError(500, "invalid_event", "Missing non-negative integer journal_seq")
    if event_id is not None:
        try:
            parsed_id = int(event_id)
        except ValueError as err:
            raise JournalError(500, "invalid_event", f"Invalid SSE id: {event_id!r}") from err
        if parsed_id != seq:
            raise JournalError(
                500, "invalid_event", f"SSE id {parsed_id} does not match journal_seq {seq}"
            )
    return seq


def _extract_subject(record: dict[str, Any]) -> tuple[str, str]:
    subject = record.get("subject")
    if not isinstance(subject, dict):
        raise JournalError(500, "invalid_event", "Missing subject object")
    subject_map = cast(dict[str, Any], subject)
    repo = subject_map.get("repo")
    external_id = subject_map.get("external_id")
    if not isinstance(repo, str) or not repo:
        raise JournalError(500, "invalid_event", "Missing subject.repo")
    if not isinstance(external_id, str) or not external_id:
        raise JournalError(500, "invalid_event", "Missing subject.external_id")
    return repo, external_id


def _extract_event_type(record: dict[str, Any]) -> str:
    payload = record.get("payload")
    if not isinstance(payload, dict):
        raise JournalError(500, "invalid_event", "Missing payload object")
    event_type = cast(dict[str, Any], payload).get("event_type")
    if not isinstance(event_type, str) or not event_type:
        raise JournalError(500, "invalid_event", "Missing payload.event_type")
    return event_type


def stream_github_events(  # noqa: PLR0913
    base_url: str,
    *,
    token: str,
    repo: str,
    events: Sequence[str] | None = None,
    since_seq: int | None = None,
    timeout_ms: int = 30_000,
    max_events: int | None = None,
) -> Iterator[GithubWakeEvent]:
    """Stream authorized GitHub wake events from `GET /v1/events/stream`."""
    url = _build_stream_url(
        base_url,
        repo=repo,
        events=events,
        since_seq=since_seq,
        timeout_ms=timeout_ms,
        max_events=max_events,
    )
    req = urllib.request.Request(  # noqa: S310
        url,
        headers={"Accept": "text/event-stream"},
        method="GET",
    )
    if token:
        req.add_unredirected_header("Authorization", f"Bearer {token}")

    socket_timeout = max((timeout_ms / 1000.0) + 5.0, 10.0)
    deadline = time.monotonic() + socket_timeout
    try:
        with _OPENER.open(req, timeout=socket_timeout) as resp:
            _verify_event_stream_content_type(resp)
            yield from _iter_response_events(resp, deadline=deadline, max_events=max_events)
    except urllib.error.HTTPError as err:
        raw_err = _read_error_body(err)
        code = _extract_error_code(raw_err)
        raise JournalError(err.code, code, raw_err) from err
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        raise JournalError(0, "connection_error", str(err)) from err


def _validate_query_params(
    *,
    repo: object,
    events: object,
    since_seq: object,
    timeout_ms: object,
    max_events: object,
) -> None:
    if not isinstance(repo, str) or not repo.strip():
        raise JournalError(0, "invalid_query_params", "repo must be a non-empty string")
    if events is not None:
        if isinstance(events, (str, bytes)) or not isinstance(events, Sequence) or not events:
            raise JournalError(
                0, "invalid_query_params", "events must be a non-empty sequence of strings"
            )
        if any(
            not isinstance(item, str) or not item.strip() for item in cast(Sequence[object], events)
        ):
            raise JournalError(0, "invalid_query_params", "events items must be non-empty strings")
    if since_seq is not None and (
        isinstance(since_seq, bool) or not isinstance(since_seq, int) or since_seq < 0
    ):
        raise JournalError(0, "invalid_query_params", "since_seq must be a non-negative integer")
    if (
        isinstance(timeout_ms, bool)
        or not isinstance(timeout_ms, int)
        or not (1 <= timeout_ms <= _MAX_TIMEOUT_MS)
    ):
        raise JournalError(
            0, "invalid_query_params", f"timeout_ms must be an integer in 1..{_MAX_TIMEOUT_MS}"
        )
    if max_events is not None and (
        isinstance(max_events, bool)
        or not isinstance(max_events, int)
        or not (1 <= max_events <= _MAX_EVENTS_LIMIT)
    ):
        raise JournalError(
            0, "invalid_query_params", f"max_events must be an integer in 1..{_MAX_EVENTS_LIMIT}"
        )


def _build_stream_url(
    base_url: str,
    *,
    repo: str,
    events: Sequence[str] | None,
    since_seq: int | None,
    timeout_ms: int,
    max_events: int | None,
) -> str:
    parsed = urllib.parse.urlsplit(base_url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.query
        or parsed.fragment
    ):
        raise JournalError(
            0, "invalid_base_url", f"Expected http(s) URL without query/fragment, got {base_url!r}"
        )
    _validate_query_params(
        repo=repo,
        events=events,
        since_seq=since_seq,
        timeout_ms=timeout_ms,
        max_events=max_events,
    )
    params: dict[str, str] = {"repo": repo, "timeout_ms": str(timeout_ms)}
    if events is not None:
        params["events"] = ",".join(events)
    if since_seq is not None:
        params["since_seq"] = str(since_seq)
    if max_events is not None:
        params["max_events"] = str(max_events)
    return f"{base_url.rstrip('/')}/v1/events/stream?{urllib.parse.urlencode(params)}"


def _verify_event_stream_content_type(resp: Any) -> None:
    headers = getattr(resp, "headers", None)
    content_type: str | None = None
    if headers is not None:
        if hasattr(headers, "get_content_type"):
            content_type = headers.get_content_type()
        elif hasattr(headers, "get"):
            raw = headers.get("Content-Type") or headers.get("content-type")
            if isinstance(raw, str):
                content_type = raw
    media_type = (
        content_type.split(";", 1)[0].strip().lower() if isinstance(content_type, str) else ""
    )
    if media_type != "text/event-stream":
        raise JournalError(
            500,
            "invalid_content_type",
            f"Expected text/event-stream response, got {content_type!r}",
        )


def _read_error_body(err: urllib.error.HTTPError) -> str:
    try:
        return err.read().decode("utf-8", errors="replace")
    except (TimeoutError, OSError):
        return ""
    finally:
        err.close()


def _extract_error_code(raw: str) -> str:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return "http_error"
    if isinstance(parsed, dict):
        err = cast(dict[str, Any], parsed).get("error")
        if isinstance(err, str) and err:
            return err
    return "http_error"


def _decode_utf8_lines(
    resp: Iterable[bytes],
    *,
    deadline: float | None = None,
) -> Iterator[str]:
    for raw in resp:
        if deadline is not None and time.monotonic() >= deadline:
            return
        try:
            yield raw.decode("utf-8")
        except UnicodeDecodeError as err:
            raise JournalError(
                500, "invalid_event", f"Malformed UTF-8 in SSE stream: {err}"
            ) from err


def _iter_response_events(
    resp: Iterable[bytes],
    *,
    deadline: float | None = None,
    max_events: int | None = None,
) -> Iterator[GithubWakeEvent]:
    for yielded, (event_name, data, event_id) in enumerate(
        parse_sse_lines(_decode_utf8_lines(resp, deadline=deadline)),
        start=1,
    ):
        if deadline is not None and time.monotonic() >= deadline:
            return
        if event_name == "timeout":
            return
        yield decode_github_wake_event(event_name, data, event_id)
        if max_events is not None and yielded >= max_events:
            return
