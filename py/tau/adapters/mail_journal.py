"""Journal-backed agent mailbox adapter (#649)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, cast

from tau.adapters.journal_outbox import default_journal_client
from tau.contracts.journal import JournalClient
from tau.domain.journal import build_journal_record, query_all

MAIL_KIND = "agent_mail"


class JournalMailbox:
    """Durable journal mailbox implementing deliver/unread/take/beat/heartbeats/agents."""

    def __init__(
        self,
        root: Path | None = None,
        *,
        journal_client: JournalClient | None = None,
    ) -> None:
        del root
        self._client: JournalClient = (
            journal_client if journal_client is not None else default_journal_client()
        )

    def deliver(self, recipient: str, name: str, body: str) -> None:
        self._client.capture(
            build_journal_record(
                kind=MAIL_KIND,
                external_id=f"deliver:{recipient}",
                payload={
                    "event_type": "deliver",
                    "recipient": recipient,
                    "name": name,
                    "body": body,
                },
            )
        )

    def unread(self, agent: str) -> tuple[str, ...]:
        delivered = query_all(self._client, kind=MAIL_KIND, subject_id=f"deliver:{agent}")
        taken = query_all(self._client, kind=MAIL_KIND, subject_id=f"take:{agent}")
        taken_names = {
            str(cast(dict[str, Any], rec["payload"])["name"])
            for rec in taken
            if isinstance(rec.get("payload"), dict)
            and cast(dict[str, Any], rec["payload"]).get("event_type") == "take"
            and "name" in cast(dict[str, Any], rec["payload"])
        }
        names = [
            str(cast(dict[str, Any], rec["payload"])["name"])
            for rec in delivered
            if isinstance(rec.get("payload"), dict)
            and cast(dict[str, Any], rec["payload"]).get("event_type") == "deliver"
            and "name" in cast(dict[str, Any], rec["payload"])
            and str(cast(dict[str, Any], rec["payload"])["name"]) not in taken_names
        ]
        return tuple(sorted(set(names)))

    def taken(self, agent: str) -> tuple[str, ...]:
        taken = query_all(self._client, kind=MAIL_KIND, subject_id=f"take:{agent}")
        names = {
            str(cast(dict[str, Any], rec["payload"])["name"])
            for rec in taken
            if isinstance(rec.get("payload"), dict)
            and cast(dict[str, Any], rec["payload"]).get("event_type") == "take"
            and "name" in cast(dict[str, Any], rec["payload"])
        }
        return tuple(sorted(names))

    def take(self, agent: str, name: str) -> str | None:
        delivered = query_all(self._client, kind=MAIL_KIND, subject_id=f"deliver:{agent}")
        body: str | None = None
        for rec in delivered:
            payload = rec.get("payload")
            if (
                isinstance(payload, dict)
                and cast(dict[str, Any], payload).get("event_type") == "deliver"
                and str(cast(dict[str, Any], payload).get("name")) == name
            ):
                body = str(cast(dict[str, Any], payload).get("body", ""))
                break
        if body is None:
            return None
        take_record = build_journal_record(
            kind=MAIL_KIND,
            external_id=f"take:{agent}",
            payload={"event_type": "take", "agent": agent, "name": name},
        )
        res = self._client.capture(take_record)
        if res.status == "duplicate":
            return None
        return body

    def beat(self, agent: str, at: datetime) -> None:
        iso = at.isoformat()
        self._client.capture(
            build_journal_record(
                kind=MAIL_KIND,
                external_id=f"heartbeat:{agent}",
                observed_at=iso,
                source_updated_at=iso,
                payload={"event_type": "heartbeat", "agent": agent, "at": iso},
            )
        )

    def heartbeats(self) -> dict[str, datetime]:
        records = query_all(self._client, kind=MAIL_KIND)
        beats: dict[str, datetime] = {}
        for rec in records:
            payload = rec.get("payload")
            if not isinstance(payload, dict):
                continue
            row = cast(dict[str, Any], payload)
            if row.get("event_type") != "heartbeat":
                continue
            agent = row.get("agent")
            at_raw = row.get("at")
            if isinstance(agent, str) and isinstance(at_raw, str):
                try:
                    parsed_ts = datetime.fromisoformat(at_raw)
                except ValueError:
                    continue
                existing = beats.get(agent)
                if existing is None or parsed_ts > existing:
                    beats[agent] = parsed_ts
        return beats

    def agents(self) -> tuple[str, ...]:
        records = query_all(self._client, kind=MAIL_KIND)
        names = {
            str(cast(dict[str, Any], rec["payload"])["recipient"])
            for rec in records
            if isinstance(rec.get("payload"), dict)
            and cast(dict[str, Any], rec["payload"]).get("event_type") == "deliver"
            and "recipient" in cast(dict[str, Any], rec["payload"])
        }
        return tuple(sorted(names))
