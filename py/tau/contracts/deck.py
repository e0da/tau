"""Immutable data shapes and port protocol for the tau decision deck."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

CardState = Literal["open", "preparing", "answered"]
CardAnswer = Literal["y", "n", "edit"]
ListStateFilter = Literal["active", "open", "preparing", "answered", "all"]
AddStatus = Literal["added", "settled", "refused"]

VALID_CARD_STATES: frozenset[str] = frozenset({"open", "preparing", "answered"})
VALID_CARD_ANSWERS: frozenset[str] = frozenset({"y", "n", "edit"})


class DeckError(Exception):
    """Domain or store error raised by tau deck operations."""


@dataclass(frozen=True, slots=True)
class Card:
    id: str
    kind: str
    concern: str
    ask: str
    state: CardState
    blocked_on: str | None = None
    links: tuple[str, ...] = ()
    evidence: Mapping[str, object] | tuple[str, ...] | None = None
    outbound: bool | None = None
    answer: CardAnswer | None = None
    answered_at: str | None = None
    answer_note: str | None = None


@dataclass(frozen=True, slots=True)
class PolicyRule:
    name: str
    action: str
    kind: str | None = None
    concern: str | None = None
    ask_contains: str | None = None


@dataclass(frozen=True, slots=True)
class DeckPolicy:
    forbidden_kinds: tuple[str, ...] = ()
    policy_rules: tuple[PolicyRule, ...] = ()
    required_evidence: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    line: int
    card_id: str | None
    message: str


@dataclass(frozen=True, slots=True)
class AddCardRequest:
    deck_path: Path
    ledger_path: Path
    card_id: str
    kind: str
    concern: str
    ask: str
    state: CardState = "open"
    blocked_on: str | None = None
    links: tuple[str, ...] = ()
    evidence: Mapping[str, object] | tuple[str, ...] | None = None
    outbound: bool | None = None
    policy_path: Path | None = None


@dataclass(frozen=True, slots=True)
class AddOutcome:
    status: AddStatus
    card_id: str
    message: str


@dataclass(frozen=True, slots=True)
class AnswerOutcome:
    card: Card
    ledger_event: Mapping[str, object]


class DeckStore(Protocol):
    def read_raw_lines(
        self, deck_path: Path, *, allow_missing: bool = False
    ) -> tuple[str, ...]: ...

    def write_lines_atomic(self, deck_path: Path, lines: tuple[str, ...]) -> None: ...

    def append_ledger(self, ledger_path: Path, event: Mapping[str, object]) -> None: ...

    def load_policy(self, policy_path: Path | None) -> DeckPolicy: ...
