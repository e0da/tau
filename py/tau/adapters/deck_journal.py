"""Journal-backed decision deck store (#649)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

from tau.adapters.deck_fs import load_policy
from tau.adapters.journal_outbox import default_journal_client
from tau.contracts.deck import DeckError, DeckPolicy
from tau.contracts.journal import JournalClient

DECK_SNAPSHOT_KIND = "deck_snapshot"
DECK_LEDGER_KIND = "deck_ledger"


class JournalDeckStore:
    """Durable journal adapter implementing DeckStore."""

    def __init__(self, *, journal_client: JournalClient | None = None) -> None:
        self._client: JournalClient = (
            journal_client if journal_client is not None else default_journal_client()
        )

    def read_raw_lines(self, deck_path: Path, *, allow_missing: bool = False) -> tuple[str, ...]:
        records = self._client.query(kind=DECK_SNAPSHOT_KIND, subject_id=str(deck_path))
        if not records:
            if deck_path.is_file():
                return tuple(deck_path.read_text(encoding="utf-8").splitlines())
            if allow_missing:
                return ()
            raise DeckError(f"Deck not found in journal: {deck_path}")
        payload = records[-1].get("payload")
        raw_lines: object = (
            cast(dict[str, Any], payload).get("lines", []) if isinstance(payload, dict) else []
        )
        return (
            tuple(str(line) for line in cast(list[object], raw_lines))
            if isinstance(raw_lines, list)
            else ()
        )

    def write_lines_atomic(self, deck_path: Path, lines: tuple[str, ...]) -> None:
        self._client.capture(
            {
                "kind": DECK_SNAPSHOT_KIND,
                "subject_id": str(deck_path),
                "visibility": "public",
                "payload": {"lines": list(lines)},
            }
        )

    def append_ledger(self, ledger_path: Path, event: Mapping[str, object]) -> None:
        if ledger_path.is_dir():
            raise DeckError(f"Failed to append ledger {ledger_path}: is a directory")
        self._client.capture(
            {
                "kind": DECK_LEDGER_KIND,
                "subject_id": str(ledger_path),
                "visibility": "public",
                "payload": dict(event),
            }
        )

    def read_ledger(self, ledger_path: Path) -> tuple[dict[str, Any], ...]:
        records = self._client.query(kind=DECK_LEDGER_KIND, subject_id=str(ledger_path))
        return tuple(
            cast(dict[str, Any], rec["payload"])
            for rec in records
            if isinstance(rec.get("payload"), dict)
        )

    def load_policy(self, policy_path: Path | None) -> DeckPolicy:
        return load_policy(policy_path)
