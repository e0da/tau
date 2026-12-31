"""Unix-domain WebSocket JSON-RPC client for a per-session Codex app-server control socket."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import socket
import struct
import time
from collections.abc import Callable
from typing import cast

from tau.contracts.harness import (
    NativeCallResult,
    NativeOutcome,
    SessionBinding,
    SessionProbe,
    SessionStatus,
)

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_METHOD_NOT_FOUND = -32601
_INVALID_REQUEST = -32600
_MAX_FRAME_BYTES = 8_388_608
_MAX_HEADER_BYTES = 65_536
_MAX_CONTROL_PAYLOAD = 125
_LEN_EXT16 = 126
_LEN_EXT64 = 127
_OP_CONT = 0x0
_OP_TEXT = 0x1
_OP_BINARY = 0x2
_OP_CLOSE = 0x8
_OP_PING = 0x9
_OP_PONG = 0xA


class _UnreachableError(Exception):
    """Socket connection, WebSocket upgrade, or initialize failed before any target RPC was sent."""


class _UnknownOutcomeError(Exception):
    """Transport or protocol failed after a target JSON-RPC request was sent."""


class _RpcRejectedError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("socket deadline expired")
    return remaining


def _recv_before(sock: socket.socket, count: int, deadline: float) -> bytes:
    sock.settimeout(_remaining(deadline))
    chunk = sock.recv(count)
    _remaining(deadline)
    return chunk


def _read_http_headers(sock: socket.socket, deadline: float) -> tuple[bytes, bytes]:
    buf = bytearray()
    while True:
        sep = buf.find(b"\r\n\r\n")
        if sep != -1:
            end = sep + 4
            return bytes(buf[:end]), bytes(buf[end:])
        chunk = _recv_before(sock, 4096, deadline)
        if not chunk:
            raise _UnreachableError("socket closed during WebSocket upgrade")
        buf.extend(chunk)
        if len(buf) > _MAX_HEADER_BYTES:
            raise _UnreachableError("WebSocket upgrade header too large")


def _ws_handshake(sock: socket.socket, deadline: float) -> bytes:
    key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
    req = (
        "GET / HTTP/1.1\r\n"
        "Host: localhost\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n\r\n"
    ).encode("ascii")
    sock.settimeout(_remaining(deadline))
    sock.sendall(req)
    header_bytes, leftover = _read_http_headers(sock, deadline)
    raw = header_bytes.decode("latin-1")
    lines = raw.split("\r\n")
    status_parts = lines[0].split(" ", 2) if lines else []
    if (
        len(status_parts) < 2  # noqa: PLR2004
        or not status_parts[0].startswith("HTTP/1.")
        or status_parts[1] != "101"
    ):
        raise _UnreachableError(f"WebSocket upgrade rejected: {lines[0] if lines else 'empty'}")
    digest = hashlib.sha1((key + _WS_GUID).encode("ascii"), usedforsecurity=False).digest()
    expected = base64.b64encode(digest).decode("ascii")
    headers = {
        k.strip().lower(): v.strip()
        for line in lines[1:]
        if ":" in line
        for k, v in (line.split(":", 1),)
    }
    if headers.get("sec-websocket-accept") != expected:
        raise _UnreachableError("invalid Sec-WebSocket-Accept header")
    _remaining(deadline)
    return leftover


def _send_frame(sock: socket.socket, opcode: int, payload: bytes) -> None:
    mask = secrets.token_bytes(4)
    length = len(payload)
    header = bytearray([0x80 | opcode])
    if length < _LEN_EXT16:
        header.append(0x80 | length)
    elif length < _MAX_HEADER_BYTES:
        header.extend([0x80 | _LEN_EXT16, *struct.pack("!H", length)])
    else:
        header.extend([0x80 | _LEN_EXT64, *struct.pack("!Q", length)])
    masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
    sock.sendall(bytes(header) + mask + masked)


class _CodexRpcSession:
    """One initialized JSON-RPC session over a Codex app-server Unix WebSocket."""

    def __init__(
        self, sock: socket.socket, timeout_s: float, *, initial_buffer: bytes = b""
    ) -> None:
        self._sock = sock
        self._timeout_s = timeout_s
        self._next_id = 0
        self._buf = bytearray(initial_buffer)

    def _recv_exact(self, count: int, deadline: float) -> bytes:
        while len(self._buf) < count:
            chunk = _recv_before(self._sock, count - len(self._buf), deadline)
            if not chunk:
                raise _UnknownOutcomeError("socket closed mid-frame")
            self._buf.extend(chunk)
        out = bytes(self._buf[:count])
        del self._buf[:count]
        return out

    def _read_frame(self, deadline: float) -> tuple[bool, int, bytes]:
        first, second = self._recv_exact(2, deadline)
        fin = bool(first & 0x80)
        opcode = first & 0x0F
        masked = bool(second & 0x80)
        length = second & 0x7F
        if length == _LEN_EXT16:
            (length,) = struct.unpack("!H", self._recv_exact(2, deadline))
        elif length == _LEN_EXT64:
            (length,) = struct.unpack("!Q", self._recv_exact(8, deadline))
        if opcode >= _OP_CLOSE and (not fin or length > _MAX_CONTROL_PAYLOAD):
            raise _UnknownOutcomeError("invalid RFC 6455 control frame")
        if length > _MAX_FRAME_BYTES:
            raise _UnknownOutcomeError("WebSocket frame exceeds limit")
        mask = self._recv_exact(4, deadline) if masked else b""
        payload = self._recv_exact(length, deadline)
        if masked:
            payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        return fin, opcode, payload

    def _send_checked(self, opcode: int, payload: bytes, context: str, deadline: float) -> None:
        try:
            self._sock.settimeout(_remaining(deadline))
            _send_frame(self._sock, opcode, payload)
            _remaining(deadline)
        except OSError as err:
            raise _UnknownOutcomeError(f"send failed for {context}: {err}") from err

    def notify(self, method: str) -> None:
        body = json.dumps({"method": method}).encode("utf-8")
        self._send_checked(_OP_TEXT, body, method, time.monotonic() + self._timeout_s)

    def call(self, method: str, params: dict[str, object]) -> dict[str, object]:
        self._next_id += 1
        req_id = self._next_id
        body = json.dumps({"id": req_id, "method": method, "params": params}).encode("utf-8")
        deadline = time.monotonic() + self._timeout_s
        self._send_checked(_OP_TEXT, body, method, deadline)
        return self._await_response(req_id, method, deadline)

    def _read_next_frame(self, deadline: float, method: str) -> tuple[bool, int, bytes]:
        try:
            _remaining(deadline)
            return self._read_frame(deadline)
        except (OSError, _UnknownOutcomeError) as err:
            raise _UnknownOutcomeError(f"no response to {method}: {err}") from err

    def _handle_control(self, opcode: int, payload: bytes, method: str, deadline: float) -> bool:
        if opcode == _OP_PING:
            self._send_checked(_OP_PONG, payload, f"pong during {method}", deadline)
            return True
        if opcode == _OP_PONG:
            return True
        if opcode == _OP_CLOSE:
            raise _UnknownOutcomeError(f"server closed socket during {method}")
        return False

    @staticmethod
    def _append_fragment(frag_opcode: int | None, frag_buf: bytearray, payload: bytes) -> int:
        if frag_opcode is None:
            raise _UnknownOutcomeError("unexpected WebSocket continuation frame")
        frag_buf.extend(payload)
        if len(frag_buf) > _MAX_FRAME_BYTES:
            raise _UnknownOutcomeError("WebSocket fragmented message exceeds limit")
        return frag_opcode

    def _read_message(self, deadline: float, method: str) -> tuple[int, bytes]:
        frag_opcode: int | None = None
        frag_buf = bytearray()
        while True:
            fin, opcode, payload = self._read_next_frame(deadline, method)
            if self._handle_control(opcode, payload, method, deadline):
                continue
            if opcode == _OP_CONT:
                op = self._append_fragment(frag_opcode, frag_buf, payload)
                if fin:
                    return op, bytes(frag_buf)
                continue
            if opcode not in (_OP_TEXT, _OP_BINARY) or frag_opcode is not None:
                raise _UnknownOutcomeError(f"unexpected WebSocket frame opcode {opcode:#x}")
            if fin:
                return opcode, payload
            frag_opcode = opcode
            frag_buf.extend(payload)

    def _await_response(self, req_id: int, method: str, deadline: float) -> dict[str, object]:
        while True:
            opcode, payload = self._read_message(deadline, method)
            if opcode != _OP_TEXT:
                continue
            parsed = self._handle_text(req_id, payload, deadline)
            if parsed is not None:
                try:
                    _remaining(deadline)
                except TimeoutError as err:
                    raise _UnknownOutcomeError(f"timeout awaiting {method}") from err
                return parsed

    @staticmethod
    def _decode_rpc_response(msg: dict[str, object]) -> dict[str, object]:
        if "error" in msg:
            raw_err = msg["error"]
            if "result" in msg or not isinstance(raw_err, dict):
                raise _UnknownOutcomeError("malformed JSON-RPC error payload")
            err = cast("dict[str, object]", raw_err)
            code = err.get("code")
            message = err.get("message")
            if type(code) is not int or not isinstance(message, str):
                raise _UnknownOutcomeError("malformed JSON-RPC error code or message")
            raise _RpcRejectedError(code, message)
        if "result" not in msg or not isinstance(msg["result"], dict):
            raise _UnknownOutcomeError("malformed JSON-RPC response: missing object result")
        return cast("dict[str, object]", msg["result"])

    def _handle_text(
        self, req_id: int, payload: bytes, deadline: float
    ) -> dict[str, object] | None:
        try:
            raw: object = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as err:
            raise _UnknownOutcomeError(f"malformed JSON-RPC text frame: {err}") from err
        if not isinstance(raw, dict):
            return None
        msg = cast("dict[str, object]", raw)
        if "id" in msg and "method" in msg:
            refusal: dict[str, object] = {
                "id": msg["id"],
                "error": {"code": _METHOD_NOT_FOUND, "message": "tau wake refuses server requests"},
            }
            self._send_checked(
                _OP_TEXT, json.dumps(refusal).encode("utf-8"), "server request refusal", deadline
            )
            return None
        msg_id = msg.get("id")
        if isinstance(msg_id, int) and not isinstance(msg_id, bool) and msg_id == req_id:
            return self._decode_rpc_response(msg)
        return None


def _classify_frontier(raw_data: object) -> SessionProbe:
    if not isinstance(raw_data, list):
        return SessionProbe(
            status=SessionStatus.ERROR, detail="malformed turns data: expected list"
        )
    items = cast("list[object]", raw_data)
    if len(items) != 1 or not isinstance(items[0], dict):
        return SessionProbe(
            status=SessionStatus.ERROR, detail="active thread has no unique frontier turn"
        )
    latest = cast("dict[str, object]", items[0])
    turn_id = latest.get("id")
    if latest.get("status") != "inProgress" or not isinstance(turn_id, str) or not turn_id.strip():
        return SessionProbe(
            status=SessionStatus.ERROR, detail="active thread frontier lacks an in-progress turn ID"
        )
    return SessionProbe(status=SessionStatus.ACTIVE, active_turn_id=turn_id)


def _probe_rejected(err: _RpcRejectedError) -> SessionProbe:
    lower = err.message.lower()
    if "not loaded" in lower or "notloaded" in lower or "not found" in lower:
        return SessionProbe(status=SessionStatus.NOT_LOADED, detail=err.message)
    return SessionProbe(status=SessionStatus.ERROR, detail=err.message)


class CodexSocketWakeAdapter:
    """NativeWakePort speaking Codex app-server JSON-RPC over its owning Unix WebSocket."""

    def __init__(self, *, connect_timeout_s: float = 5.0, call_timeout_s: float = 10.0) -> None:
        self._connect_timeout_s = connect_timeout_s
        self._call_timeout_s = call_timeout_s

    def _run_session[T](self, endpoint: str, fn: Callable[[_CodexRpcSession], T]) -> T:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        deadline = time.monotonic() + self._connect_timeout_s
        try:
            sock.settimeout(_remaining(deadline))
            sock.connect(endpoint)
            leftover = _ws_handshake(sock, deadline)
        except (OSError, _UnreachableError) as err:
            sock.close()
            raise _UnreachableError(f"endpoint unreachable at {endpoint}: {err}") from err
        try:
            rpc = _CodexRpcSession(sock, self._call_timeout_s, initial_buffer=leftover)
            try:
                rpc.call(
                    "initialize",
                    {
                        "clientInfo": {"name": "tau", "version": "0.1.0"},
                        "capabilities": {"experimentalApi": True},
                    },
                )
                rpc.notify("initialized")
            except (_UnreachableError, _UnknownOutcomeError, _RpcRejectedError, OSError) as err:
                raise _UnreachableError(f"session initialize failed at {endpoint}: {err}") from err
            return fn(rpc)
        finally:
            sock.close()

    def probe(self, binding: SessionBinding) -> SessionProbe:
        try:
            return self._run_session(
                binding.owning_endpoint,
                lambda rpc: self._probe_thread(rpc, binding.session_id),
            )
        except _UnreachableError as err:
            return SessionProbe(status=SessionStatus.UNAVAILABLE, detail=str(err))
        except _RpcRejectedError as err:
            return _probe_rejected(err)
        except _UnknownOutcomeError as err:
            return SessionProbe(status=SessionStatus.ERROR, detail=str(err))

    def _probe_thread(self, rpc: _CodexRpcSession, session_id: str) -> SessionProbe:
        read = rpc.call("thread/read", {"threadId": session_id, "includeTurns": False})
        raw_thread = read.get("thread")
        if not isinstance(raw_thread, dict):
            return SessionProbe(
                status=SessionStatus.ERROR, detail="thread/read result lacks a thread"
            )
        thread = cast("dict[str, object]", raw_thread)
        raw_status = thread.get("status")
        status = (
            cast("dict[str, object]", raw_status).get("type")
            if isinstance(raw_status, dict)
            else None
        )
        if thread.get("id") != session_id or status == "notLoaded":
            return SessionProbe(
                status=SessionStatus.NOT_LOADED,
                detail=f"thread {session_id} is not loaded on owning endpoint",
            )
        match status:
            case "idle":
                probe = SessionProbe(status=SessionStatus.IDLE)
            case "active":
                probe = self._probe_frontier(rpc, session_id)
            case _:
                probe = SessionProbe(
                    status=SessionStatus.ERROR, detail=f"unexpected thread status: {status!r}"
                )
        return probe

    def _probe_frontier(self, rpc: _CodexRpcSession, session_id: str) -> SessionProbe:
        try:
            turns = rpc.call(
                "thread/turns/list",
                {
                    "threadId": session_id,
                    "limit": 1,
                    "sortDirection": "desc",
                    "itemsView": "notLoaded",
                },
            )
        except _RpcRejectedError as err:
            return SessionProbe(status=SessionStatus.ERROR, detail=err.message)
        return _classify_frontier(turns.get("data"))

    def steer(
        self, binding: SessionBinding, expected_turn_id: str, message: str
    ) -> NativeCallResult:
        params: dict[str, object] = {
            "threadId": binding.session_id,
            "expectedTurnId": expected_turn_id,
            "input": [{"type": "text", "text": message}],
        }
        try:
            res = self._run_session(
                binding.owning_endpoint, lambda rpc: rpc.call("turn/steer", params)
            )
            turn_id = res.get("turnId")
            if not isinstance(turn_id, str) or not turn_id.strip() or turn_id != expected_turn_id:
                raise _UnknownOutcomeError("turn/steer did not acknowledge the expected turn ID")
            return NativeCallResult(outcome=NativeOutcome.ACKED, turn_id=turn_id)
        except _UnreachableError as err:
            return NativeCallResult(outcome=NativeOutcome.UNAVAILABLE, detail=str(err))
        except _RpcRejectedError as err:
            # Codex reports the stale-turn cases as unstructured invalid-request messages.
            stale = err.code == _INVALID_REQUEST and (
                err.message == "no active turn to steer"
                or err.message.startswith(f"expected active turn id {expected_turn_id} but found ")
            )
            outcome = NativeOutcome.STALE_TURN if stale else NativeOutcome.REJECTED
            return NativeCallResult(outcome=outcome, detail=err.message)
        except _UnknownOutcomeError as err:
            return NativeCallResult(outcome=NativeOutcome.UNKNOWN, detail=str(err))

    def start(self, binding: SessionBinding, message: str) -> NativeCallResult:
        params: dict[str, object] = {
            "threadId": binding.session_id,
            "input": [{"type": "text", "text": message}],
        }
        try:
            res = self._run_session(
                binding.owning_endpoint, lambda rpc: rpc.call("turn/start", params)
            )
            turn = res.get("turn")
            turn_id = cast("dict[str, object]", turn).get("id") if isinstance(turn, dict) else None
            if not isinstance(turn_id, str) or not turn_id.strip():
                raise _UnknownOutcomeError("turn/start response lacks a native turn ID")
            return NativeCallResult(outcome=NativeOutcome.ACKED, turn_id=turn_id)
        except _UnreachableError as err:
            return NativeCallResult(outcome=NativeOutcome.UNAVAILABLE, detail=str(err))
        except _RpcRejectedError as err:
            return NativeCallResult(outcome=NativeOutcome.REJECTED, detail=err.message)
        except _UnknownOutcomeError as err:
            return NativeCallResult(outcome=NativeOutcome.UNKNOWN, detail=str(err))
