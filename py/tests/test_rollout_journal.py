"""Tests for central journal-backed rollout state store (`store.rollout_state`, #780)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from tau.adapters.rollout_journal import ROLLOUT_KIND, JournalRolloutStore
from tau.contracts.journal import CaptureResult, JournalError
from tau.contracts.rollout import RolloutError, TargetRolloutState

_REPO_ROOT = Path(__file__).resolve().parents[2]


class _FakeJournalClient:
    def __init__(self, *, fail_on: str | None = None) -> None:
        self.records: list[dict[str, Any]] = []
        self._fail_on = fail_on

    def capture(self, record: dict[str, Any]) -> CaptureResult:
        if self._fail_on == "capture":
            raise JournalError(500, "capture_failed", "simulated capture failure")
        stored = dict(record)
        seq = len(self.records) + 1
        stored["journal_seq"] = seq
        self.records.append(stored)
        return CaptureResult(status="captured", journal_seq=seq)

    def query(
        self,
        *,
        kind: str | None = None,
        subject_id: str | None = None,
        since_seq: int | None = None,
        limit: int | None = None,
    ) -> tuple[dict[str, Any], ...]:
        if self._fail_on == "query":
            raise JournalError(500, "query_failed", "simulated query failure")
        out: list[dict[str, Any]] = []
        for rec in self.records:
            if since_seq is not None and int(rec.get("journal_seq", 0)) <= since_seq:
                continue
            subject = rec.get("subject", {})
            if kind is not None and subject.get("kind") != kind:
                continue
            if subject_id is not None and subject.get("external_id") != subject_id:
                continue
            out.append(rec)
        return tuple(out[:limit] if limit is not None else out)

    def health(self) -> bool:
        return True

    def checkpoint(self, visibility: str) -> int:
        return len(self.records)


def test_save_and_load_latest_snapshot_across_multiple_targets() -> None:
    client = _FakeJournalClient()
    store = JournalRolloutStore(journal_client=client)
    policy_id = "rollout_policy.default_managed"

    store.save_state(
        policy_id,
        TargetRolloutState(
            target_id="target.control_plane_journal",
            current_release="1.0.0",
            last_known_good="1.0.0",
            healthy=True,
            quarantined_releases=frozenset(),
        ),
    )
    store.save_state(
        policy_id,
        TargetRolloutState(
            target_id="target.fleet_workstation_cli",
            current_release="1.0.0",
            last_known_good="1.0.0",
            healthy=True,
            quarantined_releases=frozenset(),
        ),
    )
    # Overwrite stage-1 target with newer snapshot including quarantine
    store.save_state(
        policy_id,
        TargetRolloutState(
            target_id="target.control_plane_journal",
            current_release="1.0.0",
            last_known_good="1.0.0",
            healthy=True,
            quarantined_releases=frozenset({"1.1.0"}),
        ),
    )
    # Unrelated policy must not bleed into load_states(policy_id)
    store.save_state(
        "rollout_policy.other",
        TargetRolloutState(
            target_id="target.control_plane_journal",
            current_release="9.9.9",
            last_known_good="9.9.9",
            healthy=True,
            quarantined_releases=frozenset(),
        ),
    )

    states = store.load_states(policy_id)
    assert set(states.keys()) == {
        "target.control_plane_journal",
        "target.fleet_workstation_cli",
    }
    assert states["target.control_plane_journal"].quarantined_releases == frozenset({"1.1.0"})
    assert states["target.fleet_workstation_cli"].current_release == "1.0.0"
    assert client.records[0]["subject"]["kind"] == ROLLOUT_KIND
    assert (
        client.records[0]["subject"]["external_id"]
        == f"rollout:{policy_id}:target.control_plane_journal"
    )


@pytest.mark.parametrize(
    "bad_payload",
    [
        "not-a-dict",
        {"event_type": "wrong"},
        {
            "event_type": "target_state",
            "policy_id": "rollout_policy.wrong",
            "target_id": "target.control_plane_journal",
            "current_release": "1.0.0",
            "last_known_good": "1.0.0",
            "healthy": True,
            "quarantined_releases": [],
        },
        {
            "event_type": "target_state",
            "policy_id": "rollout_policy.default_managed",
            "target_id": "target.other",
            "current_release": "1.0.0",
            "last_known_good": "1.0.0",
            "healthy": True,
            "quarantined_releases": [],
        },
        {
            "event_type": "target_state",
            "policy_id": "rollout_policy.default_managed",
            "target_id": "target.control_plane_journal",
            "current_release": "",
            "last_known_good": "1.0.0",
            "healthy": True,
            "quarantined_releases": [],
        },
        {
            "event_type": "target_state",
            "policy_id": "rollout_policy.default_managed",
            "target_id": "target.control_plane_journal",
            "current_release": "1.0.0",
            "last_known_good": "1.0.0",
            "healthy": "yes",
            "quarantined_releases": [],
        },
        {
            "event_type": "target_state",
            "policy_id": "rollout_policy.default_managed",
            "target_id": "target.control_plane_journal",
            "current_release": "1.0.0",
            "last_known_good": "1.0.0",
            "healthy": True,
            "quarantined_releases": "1.1.0",
        },
        {
            "event_type": "target_state",
            "policy_id": "rollout_policy.default_managed",
            "target_id": "target.control_plane_journal",
            "current_release": "1.0.0",
            "last_known_good": "1.0.0",
            "healthy": True,
            "quarantined_releases": [123],
        },
        {
            "event_type": "target_state",
            "policy_id": "rollout_policy.default_managed",
            "target_id": "target.control_plane_journal",
            "current_release": "1.0.0",
            "last_known_good": "1.0.0",
            "healthy": True,
            "quarantined_releases": [""],
        },
    ],
)
def test_load_states_fails_closed_on_malformed_payload(bad_payload: object) -> None:
    client = _FakeJournalClient()
    client.records.append(
        {
            "journal_seq": 1,
            "subject": {
                "visibility": "public",
                "repo": "e0da/tau",
                "kind": ROLLOUT_KIND,
                "external_id": (
                    "rollout:rollout_policy.default_managed:target.control_plane_journal"
                ),
            },
            "payload": bad_payload,
        }
    )
    store = JournalRolloutStore(journal_client=client)
    with pytest.raises(RolloutError, match="Malformed rollout_state payload"):
        store.load_states("rollout_policy.default_managed")


def test_journal_errors_wrap_as_rollout_error() -> None:
    store_q = JournalRolloutStore(journal_client=_FakeJournalClient(fail_on="query"))
    with pytest.raises(RolloutError, match="Failed to load rollout states"):
        store_q.load_states("rollout_policy.default_managed")

    store_c = JournalRolloutStore(journal_client=_FakeJournalClient(fail_on="capture"))
    with pytest.raises(RolloutError, match="Failed to save rollout state"):
        store_c.save_state(
            "rollout_policy.default_managed",
            TargetRolloutState(
                target_id="target.control_plane_journal",
                current_release="1.0.0",
                last_known_good="1.0.0",
                healthy=True,
            ),
        )


def test_rollout_journal_adapter_has_zero_local_fs_usage() -> None:
    path = _REPO_ROOT / "py" / "tau" / "adapters" / "rollout_journal.py"
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "pathlib":
            pytest.fail("rollout_journal.py must not import pathlib")
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "open"
        ):
            pytest.fail("rollout_journal.py must not call open()")


def test_load_states_preserves_newer_journal_seq_over_out_of_order_older_snapshot() -> None:
    policy_id = "rollout_policy.default_managed"
    target_id = "target.control_plane_journal"
    ext_id = f"rollout:{policy_id}:{target_id}"

    client = _FakeJournalClient()
    # Newer seq=10 appears BEFORE older seq=3
    client.records.append(
        {
            "journal_seq": 10,
            "subject": {
                "visibility": "public",
                "repo": "e0da/tau",
                "kind": ROLLOUT_KIND,
                "external_id": ext_id,
            },
            "payload": {
                "event_type": "target_state",
                "policy_id": policy_id,
                "target_id": target_id,
                "current_release": "2.0.0",
                "last_known_good": "2.0.0",
                "healthy": True,
                "quarantined_releases": ["1.9.0"],
            },
        }
    )
    client.records.append(
        {
            "journal_seq": 3,
            "subject": {
                "visibility": "public",
                "repo": "e0da/tau",
                "kind": ROLLOUT_KIND,
                "external_id": ext_id,
            },
            "payload": {
                "event_type": "target_state",
                "policy_id": policy_id,
                "target_id": target_id,
                "current_release": "1.0.0",
                "last_known_good": "1.0.0",
                "healthy": True,
                "quarantined_releases": [],
            },
        }
    )

    store = JournalRolloutStore(journal_client=client)
    states = store.load_states(policy_id)
    assert states[target_id].current_release == "2.0.0"
    assert states[target_id].quarantined_releases == frozenset({"1.9.0"})


@pytest.mark.parametrize("bad_seq", [None, "10", True, False, 1.5])
def test_load_states_fails_closed_on_invalid_journal_seq(bad_seq: Any) -> None:
    policy_id = "rollout_policy.default_managed"
    target_id = "target.control_plane_journal"
    client = _FakeJournalClient()
    client.records.append(
        {
            "journal_seq": bad_seq,
            "subject": {
                "visibility": "public",
                "repo": "e0da/tau",
                "kind": ROLLOUT_KIND,
                "external_id": f"rollout:{policy_id}:{target_id}",
            },
            "payload": {
                "event_type": "target_state",
                "policy_id": policy_id,
                "target_id": target_id,
                "current_release": "1.0.0",
                "last_known_good": "1.0.0",
                "healthy": True,
                "quarantined_releases": [],
            },
        }
    )
    store = JournalRolloutStore(journal_client=client)
    with pytest.raises(RolloutError, match="Malformed rollout_state journal_seq"):
        store.load_states(policy_id)


def test_load_states_fails_closed_on_malformed_external_id() -> None:
    policy_id = "rollout_policy.default_managed"
    client = _FakeJournalClient()
    client.records.append(
        {
            "journal_seq": 1,
            "subject": {
                "visibility": "public",
                "repo": "e0da/tau",
                "kind": ROLLOUT_KIND,
                "external_id": f"rollout:{policy_id}:",
            },
            "payload": {
                "event_type": "target_state",
                "policy_id": policy_id,
                "target_id": "target.control_plane_journal",
                "current_release": "1.0.0",
                "last_known_good": "1.0.0",
                "healthy": True,
                "quarantined_releases": [],
            },
        }
    )
    store = JournalRolloutStore(journal_client=client)
    with pytest.raises(RolloutError, match="Malformed rollout_state external_id"):
        store.load_states(policy_id)
