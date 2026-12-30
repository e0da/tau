"""Harness port (TEP-346): launch commands, screen classification, and native wake contracts."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Protocol


class ScreenStatus(StrEnum):
    """Classified state of a harness terminal screen."""

    WORKING = "working"
    WAITING_INPUT = "waiting_input"
    STUCK = "stuck"
    IDLE = "idle"
    EXITED = "exited"
    UNKNOWN = "unknown"


class SessionStatus(StrEnum):
    """Live session state reported by a harness owning endpoint."""

    ACTIVE = "active"
    IDLE = "idle"
    NOT_LOADED = "not_loaded"
    UNAVAILABLE = "unavailable"
    ERROR = "error"


class NativeOutcome(StrEnum):
    """Outcome of a single native steer/start JSON-RPC call."""

    ACKED = "acked"
    STALE_TURN = "stale_turn"
    REJECTED = "rejected"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


type DispatchAction = Literal["start", "steer", "noop", "deduped", "refused", "error"]
type MessageOutcomeStatus = Literal["native_ack", "deduped", "refused", "error"]


@dataclass(frozen=True, slots=True)
class MessageOutcome:
    """Per-message correlated outcome recorded inside a wake dispatch result."""

    message_id: str
    status: MessageOutcomeStatus
    turn_id: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "message_id": self.message_id,
            "status": self.status,
            "turn_id": self.turn_id,
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class SessionBinding:
    """Binding between a bus member, its harness session/thread, and owning control endpoint."""

    member_id: str
    harness: str
    session_id: str
    owning_endpoint: str
    generation: int = 1

    def to_dict(self) -> dict[str, object]:
        return {
            "member_id": self.member_id,
            "harness": self.harness,
            "session_id": self.session_id,
            "owning_endpoint": self.owning_endpoint,
            "generation": self.generation,
        }


@dataclass(frozen=True, slots=True)
class SessionProbe:
    """Observed session state from the owning harness control endpoint."""

    status: SessionStatus
    active_turn_id: str | None = None
    detail: str = ""


@dataclass(frozen=True, slots=True)
class NativeCallResult:
    """Direct result of a native turn/steer or turn/start request."""

    outcome: NativeOutcome
    turn_id: str | None = None
    detail: str = ""


@dataclass(frozen=True, slots=True)
class DispatchResult:
    """Observable wake dispatch outcome, strictly separate from bus inbox drain ACK."""

    watcher_exited: bool
    native_ack: bool
    action: DispatchAction
    turn_id: str | None = None
    message_ids: tuple[str, ...] = ()
    outcomes: tuple[MessageOutcome, ...] = ()
    latency_ms: float = 0.0
    error: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "watcher_exited": self.watcher_exited,
            "native_ack": self.native_ack,
            "action": self.action,
            "turn_id": self.turn_id,
            "message_ids": list(self.message_ids),
            "outcomes": [o.to_dict() for o in self.outcomes],
            "latency_ms": round(self.latency_ms, 3),
            "error": self.error,
        }


class NativeWakePort(Protocol):
    """Port for native harness session probing and turn steering/starting."""

    def probe(self, binding: SessionBinding) -> SessionProbe: ...

    def steer(
        self, binding: SessionBinding, expected_turn_id: str, message: str
    ) -> NativeCallResult: ...

    def start(self, binding: SessionBinding, message: str) -> NativeCallResult: ...


@dataclass(frozen=True, slots=True)
class ScreenState:
    """Result of classifying a captured terminal screen."""

    status: ScreenStatus
    stuck_kind: str | None = None
    snippet: str | None = None


class Harness(Protocol):
    """Port implemented by each agent harness adapter (Claude Code, Codex, Antigravity)."""

    @property
    def kind(self) -> str:
        """Canonical harness identifier (e.g. 'claude', 'codex', 'antigravity')."""
        ...

    def build_launch_cmd(self, task: str, cwd: str) -> tuple[str, ...]:
        """Command arguments to launch this harness for `task` in `cwd`."""
        ...

    def classify_screen(self, screen: str) -> ScreenState:
        """Classify captured terminal output into a ScreenState."""
        ...

    def prompt_answer(self, prompt_kind: str) -> str | None:
        """Return the text/key to answer a known startup prompt, or None if unknown."""
        ...

    def normalize_hook_event(self, event: str) -> str:
        """Normalize a native or canonical hook event name to canonical kebab-case."""
        ...

    def map_hook_exit(self, status: int) -> int:
        """Map a lefthook exit code to this harness's blocking exit-code convention."""
        ...
