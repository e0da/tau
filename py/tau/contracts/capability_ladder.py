"""Typed ports for capability execution drivers and durable browser seat-pool stores (#667)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

DriverKind = Literal["native_api", "cli", "managed_browser", "human_vnc"]

SeatEventKind = Literal[
    "checkout",
    "release",
    "auth_expired",
    "vnc_escalate",
    "human_reauth",
]

VALID_SEAT_EVENT_KINDS: frozenset[SeatEventKind] = frozenset(
    {
        "checkout",
        "release",
        "auth_expired",
        "vnc_escalate",
        "human_reauth",
    }
)


class SeatPoolStoreError(RuntimeError):
    """Raised when reading, validating, or persisting browser seat pool state or events fails."""

    def __init__(self, reason: str, *, line_number: int | None = None) -> None:
        if line_number is not None and (isinstance(line_number, bool) or line_number < 1):
            raise ValueError(f"line_number must be a 1-based positive int, got {line_number!r}")
        self.reason = reason
        self.line_number = line_number
        prefix = f"line {line_number}: " if line_number is not None else ""
        super().__init__(f"seat pool store error ({prefix}{reason})")


@dataclass(frozen=True, slots=True)
class SeatPoolEvent:
    """Durable transition record for a managed browser seat pool."""

    kind: SeatEventKind
    seat_id: str
    ring: str
    now: int
    lease_owner: str | None = None
    reason: str | None = None
    intent_id: str | None = None


class CapabilityDriverPort[IntentT, ResultT](Protocol):
    """Typed outbound port for a single capability execution driver."""

    @property
    def driver_id(self) -> str: ...

    @property
    def kind(self) -> DriverKind: ...

    @property
    def ring(self) -> str: ...

    def is_available(self) -> bool: ...

    def execute(self, intent: IntentT) -> ResultT: ...


class SeatPoolStore[StateT](Protocol):
    """Outbound port for durable browser seat-pool state and transition journaling."""

    def save_state(self, state: StateT) -> None: ...

    def load_state(self) -> StateT | None: ...

    def append_event(self, event: SeatPoolEvent) -> None: ...

    def load_events(self) -> tuple[SeatPoolEvent, ...]: ...
