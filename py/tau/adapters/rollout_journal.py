"""Central journal-backed rollout state store (`store.rollout_state`, #780)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any, cast

from tau.adapters.journal_outbox import default_journal_client
from tau.contracts.journal import JournalClient, JournalError
from tau.contracts.rollout import RolloutError, TargetRolloutState
from tau.domain.journal import build_journal_record, query_all, record_subject, utc_now_iso

ROLLOUT_KIND = "rollout_state"
_EVENT_TYPE = "target_state"


def _subject_prefix(policy_id: str) -> str:
    return f"rollout:{policy_id}:"


def _external_id(policy_id: str, target_id: str) -> str:
    return f"{_subject_prefix(policy_id)}{target_id}"


def _require_non_empty_str(mapping: Mapping[str, Any], field: str, context: str) -> str:
    value = mapping.get(field)
    if not isinstance(value, str) or not value:
        raise RolloutError(f"Malformed rollout_state payload ({context}): invalid {field!r}")
    return value


def _parse_quarantined(raw: object, context: str) -> frozenset[str]:
    if not isinstance(raw, list):
        raise RolloutError(
            f"Malformed rollout_state payload ({context}): quarantined_releases must be a list"
        )
    items: list[str] = []
    for entry in cast(list[object], raw):
        if not isinstance(entry, str) or not entry:
            raise RolloutError(
                f"Malformed rollout_state payload ({context}): invalid quarantined release entry"
            )
        items.append(entry)
    return frozenset(items)


def _deserialize_state(
    policy_id: str,
    expected_target_id: str,
    payload: object,
) -> TargetRolloutState:
    context = f"{policy_id}/{expected_target_id}"
    if not isinstance(payload, Mapping):
        raise RolloutError(f"Malformed rollout_state payload ({context}): expected object")
    data = cast(Mapping[str, Any], payload)
    if data.get("event_type") != _EVENT_TYPE:
        raise RolloutError(
            f"Malformed rollout_state payload ({context}): unexpected event_type "
            f"{data.get('event_type')!r}"
        )
    target_id = _require_non_empty_str(data, "target_id", context)
    if target_id != expected_target_id:
        raise RolloutError(
            f"Malformed rollout_state payload ({context}): target_id {target_id!r} "
            f"does not match subject {expected_target_id!r}"
        )
    current_release = _require_non_empty_str(data, "current_release", context)
    last_known_good = _require_non_empty_str(data, "last_known_good", context)
    healthy = data.get("healthy")
    if not isinstance(healthy, bool):
        raise RolloutError(f"Malformed rollout_state payload ({context}): healthy must be a bool")
    quarantined = _parse_quarantined(data.get("quarantined_releases"), context)
    return TargetRolloutState(
        target_id=target_id,
        current_release=current_release,
        last_known_good=last_known_good,
        healthy=healthy,
        quarantined_releases=quarantined,
    )


class JournalRolloutStore:
    """Durable central journal adapter implementing `RolloutStore` (#780).

    Persists target rollout snapshots exclusively to `store.rollout_state` via
    the canonical journal client with zero local filesystem state.
    """

    def __init__(self, *, journal_client: JournalClient | None = None) -> None:
        self._client: JournalClient = (
            journal_client if journal_client is not None else default_journal_client()
        )

    def load_states(self, policy_id: str) -> dict[str, TargetRolloutState]:
        if not policy_id:
            raise RolloutError("policy_id must be a non-empty string")
        try:
            records = query_all(self._client, kind=ROLLOUT_KIND)
        except JournalError as err:
            raise RolloutError(
                f"Failed to load rollout states for {policy_id} from journal: {err}"
            ) from err

        prefix = _subject_prefix(policy_id)
        states: dict[str, TargetRolloutState] = {}
        for rec in records:
            subject = record_subject(rec)
            if subject is None:
                continue
            ext_id = subject.get("external_id")
            if not isinstance(ext_id, str) or not ext_id.startswith(prefix):
                continue
            target_id = ext_id[len(prefix) :]
            if not target_id:
                raise RolloutError(f"Malformed rollout_state external_id: {ext_id!r}")
            states[target_id] = _deserialize_state(policy_id, target_id, rec.get("payload"))
        return states

    def save_state(self, policy_id: str, state: TargetRolloutState) -> None:
        if not policy_id:
            raise RolloutError("policy_id must be a non-empty string")
        if not state.target_id:
            raise RolloutError("state.target_id must be a non-empty string")
        record = build_journal_record(
            kind=ROLLOUT_KIND,
            external_id=_external_id(policy_id, state.target_id),
            payload={
                "event_type": _EVENT_TYPE,
                "policy_id": policy_id,
                "target_id": state.target_id,
                "current_release": state.current_release,
                "last_known_good": state.last_known_good,
                "healthy": state.healthy,
                "quarantined_releases": sorted(state.quarantined_releases),
                "recorded_at": utc_now_iso(),
                "nonce": uuid.uuid4().hex[:12],
            },
        )
        try:
            self._client.capture(record)
        except JournalError as err:
            raise RolloutError(
                f"Failed to save rollout state for {policy_id}/{state.target_id}: {err}"
            ) from err
