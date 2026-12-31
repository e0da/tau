"""Codex v2 native wake and steer over an isolated Unix WebSocket."""

from __future__ import annotations

import base64
import hashlib
import json
import shutil
import socket
import struct
import tempfile
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

import pytest

from tau.adapters.harness import codex_socket
from tau.adapters.harness.codex_socket import CodexSocketWakeAdapter
from tau.contracts.harness import (
    NativeOutcome,
    SessionBinding,
    SessionStatus,
)
from tau.domain.bus import member_id as make_member_id

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _ws_accept(key: str) -> str:
    digest = hashlib.sha1((key + _WS_GUID).encode("ascii"), usedforsecurity=False).digest()
    return base64.b64encode(digest).decode("ascii")


def _encode_server_frame(payload: bytes, *, opcode: int = 0x1, fin: bool = True) -> bytes:
    first = (0x80 if fin else 0x00) | opcode
    length = len(payload)
    if length < 126:
        header = bytes([first, length])
    elif length < 65536:
        header = bytes([first, 126]) + struct.pack("!H", length)
    else:
        header = bytes([first, 127]) + struct.pack("!Q", length)
    return header + payload


def _read_client_frame(conn: socket.socket) -> tuple[int, bytes]:
    def recv_exact(n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                raise EOFError("client closed")
            buf.extend(chunk)
        return bytes(buf)

    first, second = recv_exact(2)
    opcode = first & 0x0F
    masked = bool(second & 0x80)
    length = second & 0x7F
    if length == 126:
        (length,) = struct.unpack("!H", recv_exact(2))
    elif length == 127:
        (length,) = struct.unpack("!Q", recv_exact(8))
    mask = recv_exact(4) if masked else b""
    payload = recv_exact(length)
    if masked:
        payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
    return opcode, payload


def _read_http_upgrade(conn: socket.socket) -> dict[str, str]:
    buf = bytearray()
    while b"\r\n\r\n" not in buf:
        chunk = conn.recv(4096)
        if not chunk:
            raise EOFError("client closed during upgrade")
        buf.extend(chunk)
    lines = buf.decode("latin-1").split("\r\n")
    return {
        k.strip().lower(): v.strip()
        for line in lines[1:]
        if ":" in line
        for k, v in (line.split(":", 1),)
    }


_MEMBER = make_member_id(UUID(int=1))


@contextmanager
def _unix_ws_server(handler: Callable[[socket.socket], None]) -> Generator[str]:
    sock_dir = tempfile.mkdtemp(prefix="tau-ws-", dir="/tmp")
    sock_path = f"{sock_dir}/s.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(sock_path)
    server.listen(4)
    server.settimeout(0.1)
    stop = threading.Event()

    def _serve() -> None:
        try:
            while not stop.is_set():
                try:
                    conn, _ = server.accept()
                except TimeoutError:
                    continue
                with conn:
                    conn.settimeout(3.0)
                    handler(conn)
        finally:
            server.close()

    thread = threading.Thread(target=_serve, daemon=True)
    thread.start()
    try:
        yield sock_path
    finally:
        stop.set()
        thread.join(timeout=2.0)
        shutil.rmtree(sock_dir, ignore_errors=True)


def _binding(endpoint: str, *, session_id: str = "thr_1", generation: int = 1) -> SessionBinding:
    return SessionBinding(
        member_id=_MEMBER,
        harness="codex",
        session_id=session_id,
        owning_endpoint=endpoint,
        generation=generation,
    )


def _standard_upgrade(conn: socket.socket, *, extra_bytes: bytes = b"") -> None:
    headers = _read_http_upgrade(conn)
    accept = _ws_accept(headers["sec-websocket-key"])
    resp = (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
    ).encode("ascii")
    conn.sendall(resp + extra_bytes)


def _complete_initialize(conn: socket.socket) -> None:
    opcode, payload = _read_client_frame(conn)
    assert opcode == 0x1
    req = json.loads(payload.decode("utf-8"))
    assert req["method"] == "initialize"
    conn.sendall(_encode_server_frame(json.dumps({"id": req["id"], "result": {}}).encode("utf-8")))
    opcode2, payload2 = _read_client_frame(conn)
    assert opcode2 == 0x1
    assert json.loads(payload2.decode("utf-8"))["method"] == "initialized"


# --- Domain tests (bus_wake.py) ---


def test_adapter_fragmented_frames_and_interleaved_ping() -> None:
    """Blocker 1: Reassemble FIN=0 + 0x0 continuation frames with interleaved PING/PONG."""
    pong_received = threading.Event()

    def handler(conn: socket.socket) -> None:
        _standard_upgrade(conn)
        _complete_initialize(conn)
        _, raw_req = _read_client_frame(conn)
        req = json.loads(raw_req.decode("utf-8"))
        assert req["method"] == "turn/start"
        full = json.dumps({"id": req["id"], "result": {"turn": {"id": "turn_frag_42"}}}).encode(
            "utf-8"
        )
        # Split into 3 fragments with a PING interleaved between fragment 1 and 2
        p1, p2, p3 = full[:10], full[10:22], full[22:]
        conn.sendall(_encode_server_frame(p1, opcode=0x1, fin=False))
        conn.sendall(_encode_server_frame(b"hi", opcode=0x9, fin=True))
        op, pong_payload = _read_client_frame(conn)
        if op == 0xA and pong_payload == b"hi":
            pong_received.set()
        conn.sendall(_encode_server_frame(p2, opcode=0x0, fin=False))
        conn.sendall(_encode_server_frame(p3, opcode=0x0, fin=True))

    with _unix_ws_server(handler) as endpoint:
        adapter = CodexSocketWakeAdapter(connect_timeout_s=2.0, call_timeout_s=2.0)
        res = adapter.start(_binding(endpoint), "wake up")
        assert res.outcome is NativeOutcome.ACKED
        assert res.turn_id == "turn_frag_42"
        assert pong_received.is_set()


@pytest.mark.parametrize(
    ("bad_frame", "label"),
    [
        (_encode_server_frame(b"ping", opcode=0x9, fin=False), "fragmented-control"),
        (_encode_server_frame(b"x" * 126, opcode=0x9, fin=True), "oversize-control"),
        (_encode_server_frame(b"orphan", opcode=0x0, fin=True), "stray-continuation"),
    ],
)
def test_adapter_rejects_invalid_rfc6455_frames(bad_frame: bytes, label: str) -> None:
    """Blocker 1: Reject control frames with FIN=0 or len>125 and stray continuations."""
    assert label

    def handler(conn: socket.socket) -> None:
        _standard_upgrade(conn)
        _complete_initialize(conn)
        _read_client_frame(conn)
        conn.sendall(bad_frame)

    with _unix_ws_server(handler) as endpoint:
        adapter = CodexSocketWakeAdapter(connect_timeout_s=2.0, call_timeout_s=2.0)
        res = adapter.start(_binding(endpoint), "wake")
        assert res.outcome is NativeOutcome.UNKNOWN


def test_adapter_preserves_coalesced_bytes_after_http_101() -> None:
    """Blocker 3: Leftover bytes coalesced with HTTP 101 upgrade are preserved into RPC buffer."""

    def handler(conn: socket.socket) -> None:
        early_notif = _encode_server_frame(
            json.dumps({"method": "server/ready", "params": {}}).encode("utf-8")
        )
        _standard_upgrade(conn, extra_bytes=early_notif)
        _complete_initialize(conn)
        _, raw_req = _read_client_frame(conn)
        req = json.loads(raw_req.decode("utf-8"))
        conn.sendall(
            _encode_server_frame(
                json.dumps({"id": req["id"], "result": {"turn": {"id": "turn_coalesced"}}}).encode(
                    "utf-8"
                )
            )
        )

    with _unix_ws_server(handler) as endpoint:
        adapter = CodexSocketWakeAdapter(connect_timeout_s=2.0, call_timeout_s=2.0)
        res = adapter.start(_binding(endpoint), "wake")
        assert res.outcome is NativeOutcome.ACKED
        assert res.turn_id == "turn_coalesced"


def test_adapter_enforces_exact_101_status_code() -> None:
    """Blocker 3: Reject HTTP status lines that contain '101' outside the status code token."""

    def handler(conn: socket.socket) -> None:
        headers = _read_http_upgrade(conn)
        accept = _ws_accept(headers["sec-websocket-key"])
        resp = (f"HTTP/1.1 200 101-Not-Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n").encode(
            "ascii"
        )
        conn.sendall(resp)

    with _unix_ws_server(handler) as endpoint:
        adapter = CodexSocketWakeAdapter(connect_timeout_s=2.0, call_timeout_s=2.0)
        res = adapter.start(_binding(endpoint), "wake")
        assert res.outcome is NativeOutcome.UNAVAILABLE


@pytest.mark.parametrize(
    "corrupt_payload",
    [
        b"\xff\xfe\xfd",
        b"{not-valid-json",
    ],
)
def test_adapter_catches_invalid_utf8_and_json_cleanly(corrupt_payload: bytes) -> None:
    """Blocker 2: Invalid UTF-8 or JSON on RPC response yields UNKNOWN, never uncaught crash."""

    def handler(conn: socket.socket) -> None:
        _standard_upgrade(conn)
        _complete_initialize(conn)
        _read_client_frame(conn)
        conn.sendall(_encode_server_frame(corrupt_payload, opcode=0x1, fin=True))

    with _unix_ws_server(handler) as endpoint:
        adapter = CodexSocketWakeAdapter(connect_timeout_s=2.0, call_timeout_s=2.0)
        res = adapter.start(_binding(endpoint), "wake")
        assert res.outcome is NativeOutcome.UNKNOWN


def test_adapter_initialize_failure_maps_to_unavailable_never_unknown() -> None:
    """Blocker 2: Pre-RPC initialize failure MUST map to UNAVAILABLE, NEVER UNKNOWN."""

    def handler(conn: socket.socket) -> None:
        _standard_upgrade(conn)
        _, raw_req = _read_client_frame(conn)
        req = json.loads(raw_req.decode("utf-8"))
        assert req["method"] == "initialize"
        conn.close()

    with _unix_ws_server(handler) as endpoint:
        adapter = CodexSocketWakeAdapter(connect_timeout_s=2.0, call_timeout_s=2.0)
        res = adapter.start(_binding(endpoint), "wake")
        assert res.outcome is NativeOutcome.UNAVAILABLE
        probe = adapter.probe(_binding(endpoint))
        assert probe.status is SessionStatus.UNAVAILABLE


def test_adapter_probe_frontier_rpc_error_with_empty_preview_fails_closed() -> None:
    """Blocker 4: Non--32601 error on thread/turns/list with preview=='' returns ERROR, not IDLE."""

    def handler(conn: socket.socket) -> None:
        _standard_upgrade(conn)
        _complete_initialize(conn)
        _, raw_read = _read_client_frame(conn)
        req_read = json.loads(raw_read.decode("utf-8"))
        assert req_read["method"] == "thread/read"
        conn.sendall(
            _encode_server_frame(
                json.dumps(
                    {
                        "id": req_read["id"],
                        "result": {
                            "thread": {
                                "id": "thr_1",
                                "status": {"type": "active", "activeFlags": []},
                                "preview": "",
                            }
                        },
                    }
                ).encode("utf-8")
            )
        )
        _, raw_turns = _read_client_frame(conn)
        req_turns = json.loads(raw_turns.decode("utf-8"))
        assert req_turns["method"] == "thread/turns/list"
        conn.sendall(
            _encode_server_frame(
                json.dumps(
                    {
                        "id": req_turns["id"],
                        "error": {"code": -32000, "message": "temporary backend error"},
                    }
                ).encode("utf-8")
            )
        )

    with _unix_ws_server(handler) as endpoint:
        adapter = CodexSocketWakeAdapter(connect_timeout_s=2.0, call_timeout_s=2.0)
        probe = adapter.probe(_binding(endpoint))
        assert probe.status is SessionStatus.ERROR
        assert "temporary backend error" in probe.detail


def test_adapter_ignores_boolean_msg_id_and_rejects_internal_error_on_steer() -> None:
    """Blocker 4: id=True must not match req_id=1; -32603 on turn/steer is REJECTED."""

    def handler(conn: socket.socket) -> None:
        _standard_upgrade(conn)
        _, raw_init = _read_client_frame(conn)
        req_init: dict[str, Any] = json.loads(raw_init.decode("utf-8"))
        assert req_init["id"] == 1
        conn.sendall(
            _encode_server_frame(
                json.dumps({"id": True, "error": {"code": -1, "message": "bool trap"}}).encode(
                    "utf-8"
                )
            )
        )
        conn.sendall(_encode_server_frame(json.dumps({"id": 1, "result": {}}).encode("utf-8")))
        _read_client_frame(conn)
        _, raw_steer = _read_client_frame(conn)
        req_steer = json.loads(raw_steer.decode("utf-8"))
        assert req_steer["method"] == "turn/steer"
        conn.sendall(
            _encode_server_frame(
                json.dumps(
                    {
                        "id": req_steer["id"],
                        "error": {"code": -32603, "message": "internal server error"},
                    }
                ).encode("utf-8")
            )
        )

    with _unix_ws_server(handler) as endpoint:
        adapter = CodexSocketWakeAdapter(connect_timeout_s=2.0, call_timeout_s=2.0)
        res = adapter.steer(_binding(endpoint), "turn_1", "steer msg")
        assert res.outcome is NativeOutcome.REJECTED
        assert "internal server error" in res.detail


def test_adapter_refuses_colliding_server_request_id_and_awaits_real_response() -> None:
    """Server-initiated request with colliding id == req_id is refused (-32601), not matched."""
    refusal_seen: list[dict[str, Any]] = []

    def handler(conn: socket.socket) -> None:
        _standard_upgrade(conn)
        _complete_initialize(conn)
        _, raw_req = _read_client_frame(conn)
        req = json.loads(raw_req.decode("utf-8"))
        assert req["method"] == "turn/start"
        req_id = req["id"]
        # Send server-initiated request with the EXACT SAME id as client's in-flight turn/start
        conn.sendall(
            _encode_server_frame(
                json.dumps(
                    {"id": req_id, "method": "item/commandExecution/requestApproval", "params": {}}
                ).encode("utf-8")
            )
        )
        # Client must send -32601 refusal and keep waiting for the real response
        _, raw_refusal = _read_client_frame(conn)
        refusal_seen.append(json.loads(raw_refusal.decode("utf-8")))
        conn.sendall(
            _encode_server_frame(
                json.dumps(
                    {"id": req_id, "result": {"turn": {"id": "turn_real_after_refusal"}}}
                ).encode("utf-8")
            )
        )

    with _unix_ws_server(handler) as endpoint:
        adapter = CodexSocketWakeAdapter(connect_timeout_s=2.0, call_timeout_s=2.0)
        res = adapter.start(_binding(endpoint), "wake")
        assert res.outcome is NativeOutcome.ACKED
        assert res.turn_id == "turn_real_after_refusal"
        assert len(refusal_seen) == 1
        assert refusal_seen[0]["error"]["code"] == -32601


@pytest.mark.parametrize(
    "bad_response",
    [
        {"error": "string-not-dict"},
        {"status": "ok-but-missing-result"},
        {"result": ["list-not-dict"]},
        {"result": {}},
        {"result": {"turn": {"id": " "}}},
        {"result": {"turnId": "not-a-start-result"}},
        {"result": {}, "error": {"code": -32600, "message": "error and success"}},
        {"error": {"code": False, "message": "invalid code"}},
        {"error": {"code": -32600}},
    ],
)
def test_adapter_fails_closed_on_malformed_rpc_response(bad_response: dict[str, Any]) -> None:
    """Non-dict error or missing/non-dict result MUST return UNKNOWN, never false ACKED."""

    def handler(conn: socket.socket) -> None:
        _standard_upgrade(conn)
        _complete_initialize(conn)
        _, raw_req = _read_client_frame(conn)
        req = json.loads(raw_req.decode("utf-8"))
        payload = {"id": req["id"], **bad_response}
        conn.sendall(_encode_server_frame(json.dumps(payload).encode("utf-8")))

    with _unix_ws_server(handler) as endpoint:
        adapter = CodexSocketWakeAdapter(connect_timeout_s=2.0, call_timeout_s=2.0)
        res = adapter.start(_binding(endpoint), "wake")
        assert res.outcome is NativeOutcome.UNKNOWN


@pytest.mark.parametrize(
    "bad_turns_result",
    [
        {"data": "not-a-list"},
        {"data": ["not-a-dict"]},
        {"data": []},
        {"data": [{"id": "turn_1"}]},
        {"data": [{"status": "completed", "id": "turn_1"}]},
        {"data": [{"status": "unknown", "id": "turn_1"}]},
        {"data": [{"status": "inProgress", "id": ""}]},
        {"data": [{"status": "inProgress"}]},
    ],
)
def test_adapter_probe_frontier_malformed_data_fails_closed(
    bad_turns_result: dict[str, Any],
) -> None:
    """Malformed turns data or inProgress without non-empty string id returns ERROR, never IDLE."""

    def handler(conn: socket.socket) -> None:
        _standard_upgrade(conn)
        _complete_initialize(conn)
        _, raw_read = _read_client_frame(conn)
        req_read = json.loads(raw_read.decode("utf-8"))
        conn.sendall(
            _encode_server_frame(
                json.dumps(
                    {
                        "id": req_read["id"],
                        "result": {
                            "thread": {
                                "id": "thr_1",
                                "status": {"type": "active", "activeFlags": []},
                            }
                        },
                    }
                ).encode("utf-8")
            )
        )
        _, raw_turns = _read_client_frame(conn)
        req_turns = json.loads(raw_turns.decode("utf-8"))
        conn.sendall(
            _encode_server_frame(
                json.dumps({"id": req_turns["id"], "result": bad_turns_result}).encode("utf-8")
            )
        )

    with _unix_ws_server(handler) as endpoint:
        adapter = CodexSocketWakeAdapter(connect_timeout_s=2.0, call_timeout_s=2.0)
        probe = adapter.probe(_binding(endpoint))
        assert probe.status is SessionStatus.ERROR


@pytest.mark.parametrize("thread_status", [{"type": "systemError"}, {"type": "future"}, None])
def test_adapter_refuses_unknown_thread_status(thread_status: object) -> None:
    def handler(conn: socket.socket) -> None:
        _standard_upgrade(conn)
        _complete_initialize(conn)
        _, raw_read = _read_client_frame(conn)
        request = json.loads(raw_read)
        reply = {
            "id": request["id"],
            "result": {"thread": {"id": "thr_1", "status": thread_status}},
        }
        conn.sendall(_encode_server_frame(json.dumps(reply).encode()))

    with _unix_ws_server(handler) as endpoint:
        assert CodexSocketWakeAdapter().probe(_binding(endpoint)).status is SessionStatus.ERROR


@pytest.mark.parametrize(
    ("reply", "outcome"),
    [
        ({"result": {}}, NativeOutcome.UNKNOWN),
        ({"result": {"turnId": "other"}}, NativeOutcome.UNKNOWN),
        ({"result": {"turnId": "turn_1"}}, NativeOutcome.ACKED),
        (
            {"error": {"code": -32600, "message": "no active turn to steer"}},
            NativeOutcome.STALE_TURN,
        ),
        (
            {
                "error": {
                    "code": -32600,
                    "message": "expected active turn id turn_1 but found turn_2",
                }
            },
            NativeOutcome.STALE_TURN,
        ),
        (
            {"error": {"code": -32600, "message": "thread unavailable"}},
            NativeOutcome.REJECTED,
        ),
    ],
)
def test_adapter_requires_steer_ack_for_expected_turn(
    reply: dict[str, object], outcome: NativeOutcome
) -> None:
    def handler(conn: socket.socket) -> None:
        _standard_upgrade(conn)
        _complete_initialize(conn)
        _, raw_request = _read_client_frame(conn)
        request = json.loads(raw_request)
        assert request["params"]["expectedTurnId"] == "turn_1"
        conn.sendall(_encode_server_frame(json.dumps({"id": request["id"], **reply}).encode()))

    with _unix_ws_server(handler) as endpoint:
        actual = CodexSocketWakeAdapter().steer(_binding(endpoint), "turn_1", "wake")
        assert actual.outcome is outcome
        assert actual.turn_id == ("turn_1" if outcome is NativeOutcome.ACKED else None)


@pytest.mark.parametrize(
    ("thread_type", "expected"),
    [
        ("idle", SessionStatus.IDLE),
        ("notLoaded", SessionStatus.NOT_LOADED),
        ("active", SessionStatus.ACTIVE),
    ],
)
def test_adapter_reports_state_from_owning_thread(
    thread_type: str, expected: SessionStatus
) -> None:
    def handler(conn: socket.socket) -> None:
        _standard_upgrade(conn)
        _complete_initialize(conn)
        _, raw_read = _read_client_frame(conn)
        request = json.loads(raw_read)
        assert request["params"]["threadId"] == "thr_1"
        thread: dict[str, object] = {
            "id": "thr_1",
            "status": {"type": thread_type, "activeFlags": []},
        }
        result: dict[str, object] = {"id": request["id"], "result": {"thread": thread}}
        conn.sendall(_encode_server_frame(json.dumps(result).encode()))
        if thread_type == "active":
            _, raw_turns = _read_client_frame(conn)
            turns = json.loads(raw_turns)
            assert turns["method"] == "thread/turns/list"
            frontier = {"data": [{"id": "turn_active", "status": "inProgress"}]}
            conn.sendall(
                _encode_server_frame(json.dumps({"id": turns["id"], "result": frontier}).encode())
            )
        else:
            assert conn.recv(1) == b""

    with _unix_ws_server(handler) as endpoint:
        probe = CodexSocketWakeAdapter().probe(_binding(endpoint))
        assert probe.status is expected
        assert probe.active_turn_id == ("turn_active" if expected is SessionStatus.ACTIVE else None)


class _ScriptedDeadlineSocket:
    def __init__(self, slow_stage: str) -> None:
        self.stage = ""
        self.slow_stage = slow_stage
        self.clock = 0.0
        self.response = bytearray()

    def settimeout(self, timeout: float) -> None:
        assert 0 < timeout <= 1.0

    def connect(self, endpoint: str) -> None:
        assert endpoint == "/scripted.sock"

    def sendall(self, data: bytes) -> None:
        if not self.stage:
            self.stage = "upgrade"
            key = data.split(b"Sec-WebSocket-Key: ", 1)[1].split(b"\r\n", 1)[0]
            header = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                f"Sec-WebSocket-Accept: {_ws_accept(key.decode())}\r\n\r\n"
            )
            self.response.extend(header.encode())
        elif self.stage == "upgrade":
            self.stage = "initialize"
            self.response.extend(_encode_server_frame(b'{"id":1,"result":{}}'))
        elif self.stage == "initialize":
            self.stage = "initialized"
        else:
            self.stage = "start"
            self.response.extend(
                _encode_server_frame(b'{"id":2,"result":{"turn":{"id":"turn_1"}}}')
            )

    def recv(self, size: int) -> bytes:
        if self.stage == self.slow_stage:
            size = min(size, 1)
            self.clock += 0.4
        elif self.slow_stage == "start-last-byte" and self.stage == "start":
            if len(self.response) == 1:
                self.clock += 1.1
            elif len(self.response) <= size:
                size = len(self.response) - 1
        result = bytes(self.response[:size])
        del self.response[:size]
        return result

    def close(self) -> None:
        pass


@pytest.mark.parametrize(
    ("slow_stage", "expected"),
    [
        ("", NativeOutcome.ACKED),
        ("upgrade", NativeOutcome.UNAVAILABLE),
        ("start", NativeOutcome.UNKNOWN),
        ("start-last-byte", NativeOutcome.UNKNOWN),
    ],
)
def test_adapter_enforces_absolute_deadline_with_receives_that_make_progress(
    monkeypatch: pytest.MonkeyPatch, slow_stage: str, expected: NativeOutcome
) -> None:
    scripted = _ScriptedDeadlineSocket(slow_stage)

    def scripted_socket(_family: int, _kind: int) -> _ScriptedDeadlineSocket:
        return scripted

    monkeypatch.setattr(codex_socket.time, "monotonic", lambda: scripted.clock)
    monkeypatch.setattr(codex_socket.socket, "socket", scripted_socket)
    adapter = CodexSocketWakeAdapter(connect_timeout_s=1.0, call_timeout_s=1.0)
    result = adapter.start(_binding("/scripted.sock"), "synthetic")
    assert result.outcome is expected
    assert result.turn_id == ("turn_1" if expected is NativeOutcome.ACKED else None)
