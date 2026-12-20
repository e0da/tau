"""Journal-backed agent mailbox adapter (#649)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, cast

from tau.adapters.journal_outbox import default_journal_client
from tau.contracts.journal import JournalClient

MAIL_DELIVER_KIND = "agent_mail_deliver"
MAIL_TAKE_KIND = "agent_mail_take"
MAIL_HEARTBEAT_KIND = "agent_mail_heartbeat"


class JournalMailbox:
    """Durable journal mailbox implementing deliver/unread/take/beat/heartbeats/agents."""

    def __init__(
        self,
        root: Path | None = None,
        *,
        journal_client: JournalClient | None = None,
    ) -> None:
        outbox_path = root / "mail_outbox" if root is not None else None
        self._client: JournalClient = (
            journal_client
            if journal_client is not None
            else default_journal_client(outbox_path=outbox_path)
        )

    def deliver(self, recipient: str, name: str, body: str) -> None:
        self._client.capture(
            {
                "kind": MAIL_DELIVER_KIND,
                "subject_id": recipient,
                "idempotency_key": f"mail:deliver:{recipient}:{name}",
                "visibility": "public",
                "payload": {"recipient": recipient, "name": name, "body": body},
            }
        )

    def unread(self, agent: str) -> tuple[str, ...]:
        delivered = self._client.query(kind=MAIL_DELIVER_KIND, subject_id=agent)
        taken = self._client.query(kind=MAIL_TAKE_KIND, subject_id=agent)
        taken_names = {
            str(cast(dict[str, Any], rec["payload"])["name"])
            for rec in taken
            if isinstance(rec.get("payload"), dict)
            and "name" in cast(dict[str, Any], rec["payload"])
        }
        names = [
            str(cast(dict[str, Any], rec["payload"])["name"])
            for rec in delivered
            if isinstance(rec.get("payload"), dict)
            and "name" in cast(dict[str, Any], rec["payload"])
            and str(cast(dict[str, Any], rec["payload"])["name"]) not in taken_names
        ]
        return tuple(sorted(set(names)))

    def taken(self, agent: str) -> tuple[str, ...]:
        taken = self._client.query(kind=MAIL_TAKE_KIND, subject_id=agent)
        names = {
            str(cast(dict[str, Any], rec["payload"])["name"])
            for rec in taken
            if isinstance(rec.get("payload"), dict)
            and "name" in cast(dict[str, Any], rec["payload"])
        }
        return tuple(sorted(names))

    def take(self, agent: str, name: str) -> str | None:
        if name not in self.unread(agent):
            return None
        delivered = self._client.query(kind=MAIL_DELIVER_KIND, subject_id=agent)
        body: str | None = None
        for rec in delivered:
            payload = rec.get("payload")
            if isinstance(payload, dict) and str(cast(dict[str, Any], payload).get("name")) == name:
                body = str(cast(dict[str, Any], payload).get("body", ""))
                break
        if body is None:
            return None
        self._client.capture(
            {
                "kind": MAIL_TAKE_KIND,
                "subject_id": agent,
                "idempotency_key": f"mail:take:{agent}:{name}",
                "visibility": "public",
                "payload": {"agent": agent, "name": name},
            }
        )
        return body

    def beat(self, agent: str, at: datetime) -> None:
        iso = at.isoformat()
        self._client.capture(
            {
                "kind": MAIL_HEARTBEAT_KIND,
                "subject_id": agent,
                "idempotency_key": f"mail:beat:{agent}:{iso}",
                "visibility": "public",
                "payload": {"agent": agent, "at": iso},
            }
        )

    def heartbeats(self) -> dict[str, datetime]:
        records = self._client.query(kind=MAIL_HEARTBEAT_KIND)
        beats: dict[str, datetime] = {}
        for rec in records:
            payload = rec.get("payload")
            if not isinstance(payload, dict):
                continue
            row = cast(dict[str, Any], payload)
            agent = row.get("agent")
            at_raw = row.get("at")
            if isinstance(agent, str) and isinstance(at_raw, str):
                beats[agent] = datetime.fromisoformat(at_raw)
        return beats

    def agents(self) -> tuple[str, ...]:
        records = self._client.query(kind=MAIL_DELIVER_KIND)
        names = {
            str(cast(dict[str, Any], rec["payload"])["recipient"])
            for rec in records
            if isinstance(rec.get("payload"), dict)
            and "recipient" in cast(dict[str, Any], rec["payload"])
        }
        return tuple(sorted(names))
