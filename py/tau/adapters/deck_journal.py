"""Journal-backed decision deck store (#649)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

from tau.adapters.deck_fs import load_policy
from tau.adapters.journal_outbox import default_journal_client
from tau.contracts.deck import DeckError, DeckPolicy
from tau.contracts.journal import JournalClient, JournalError
from tau.domain.journal import build_journal_record, query_all, utc_now_iso

DECK_KIND = "deck_state"


def _portable_subject_id(path: Path, event_type: str) -> str:
    """Normalize a deck or ledger path to a fleet-portable logical subject ID."""
    name = path.name or "default"
    return f"deck:{event_type}:{name}"


class JournalDeckStore:
    """Durable journal adapter implementing DeckStore."""

    def __init__(self, *, journal_client: JournalClient | None = None) -> None:
        self._client: JournalClient = (
            journal_client if journal_client is not None else default_journal_client()
        )

    def read_raw_lines(self, deck_path: Path, *, allow_missing: bool = False) -> tuple[str, ...]:
        subject_id = _portable_subject_id(deck_path, "snapshot")
        try:
            records = query_all(self._client, kind=DECK_KIND, subject_id=subject_id)
        except JournalError as err:
            raise DeckError(f"Failed to read deck {deck_path} from journal: {err}") from err
        snapshots = [
            rec
            for rec in records
            if isinstance(rec.get("payload"), dict)
            and cast(dict[str, Any], rec["payload"]).get("event_type") == "snapshot"
        ]
        if not snapshots:
            if deck_path.is_file():
                return tuple(deck_path.read_text(encoding="utf-8").splitlines())
            if allow_missing:
                return ()
            raise DeckError(f"Deck not found in journal: {deck_path}")
        payload = cast(dict[str, Any], snapshots[-1]["payload"])
        raw_lines: object = payload.get("lines", [])
        return (
            tuple(str(line) for line in cast(list[object], raw_lines))
            if isinstance(raw_lines, list)
            else ()
        )

    def write_lines_atomic(self, deck_path: Path, lines: tuple[str, ...]) -> None:
        subject_id = _portable_subject_id(deck_path, "snapshot")
        try:
            self._client.capture(
                build_journal_record(
                    kind=DECK_KIND,
                    external_id=subject_id,
                    payload={
                        "event_type": "snapshot",
                        "lines": list(lines),
                        "recorded_at": utc_now_iso(),
                        "nonce": uuid.uuid4().hex[:12],
                    },
                )
            )
        except JournalError as err:
            raise DeckError(f"Failed to write deck {deck_path} to journal: {err}") from err

    def append_ledger(self, ledger_path: Path, event: Mapping[str, object]) -> None:
        if ledger_path.is_dir():
            raise DeckError(f"Failed to append ledger {ledger_path}: is a directory")
        subject_id = _portable_subject_id(ledger_path, "ledger")
        payload: dict[str, Any] = dict(event)
        payload["event_type"] = "ledger"
        try:
            self._client.capture(
                build_journal_record(
                    kind=DECK_KIND,
                    external_id=subject_id,
                    payload=payload,
                )
            )
        except JournalError as err:
            raise DeckError(f"Failed to append ledger {ledger_path} to journal: {err}") from err

    def read_ledger(self, ledger_path: Path) -> tuple[dict[str, Any], ...]:
        subject_id = _portable_subject_id(ledger_path, "ledger")
        try:
            records = query_all(self._client, kind=DECK_KIND, subject_id=subject_id)
        except JournalError as err:
            raise DeckError(f"Failed to read ledger {ledger_path} from journal: {err}") from err
        entries: list[dict[str, Any]] = []
        for rec in records:
            payload = rec.get("payload")
            if isinstance(payload, dict):
                row = cast(dict[str, Any], payload)
                if row.get("event_type") == "ledger":
                    entries.append({k: v for k, v in row.items() if k != "event_type"})
        return tuple(entries)

    def load_policy(self, policy_path: Path | None) -> DeckPolicy:
        return load_policy(policy_path)
