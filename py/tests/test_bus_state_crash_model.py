"""Hypothesis crash-point model & localhost NATS tests for set_state (audit item 3)."""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import Iterator

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule
from typeid import TypeID

from tau.adapters import env
from tau.app import bus
from tau.contracts.bus import BusError
from tau.domain.bus import state_event_id
from tests.test_bus_conformance_model import _LocalNatsCluster  # pyright: ignore[reportPrivateUsage]

_cluster_ref: list[_LocalNatsCluster] = []
_seq: list[int] = [0]


def _cluster() -> _LocalNatsCluster:
    if not _cluster_ref:
        _cluster_ref.append(_LocalNatsCluster())
    return _cluster_ref[0]


@pytest.fixture(scope="module", autouse=True)
def _teardown() -> Iterator[None]:
    yield
    if _cluster_ref:
        _cluster_ref.pop().close()


def test_set_state_crash_window_recovery_and_bounded_retries() -> None:
    """Crash between state_put and publish recovers idempotently via sync_state; retries bound."""
    cluster = _cluster()
    member = str(TypeID("member"))
    key = "crash.window"

    def crash_after_put(_rev: int) -> None:
        raise RuntimeError("simulated crash after KV write")

    with env.scope({"TAU_BUS_URL": cluster.url, "TAU_BUS_DOMAIN": "t1"}):
        bus.subscribe(member, f"state.{key}")
        with pytest.raises(RuntimeError, match="simulated crash"):
            bus.set_state(member, key, '{"a":1}', on_after_put=crash_after_put)
        assert bus.get(key) == '{"a":1}'
        assert bus.drain(member, wait_s=0.2) == ()

        rev1 = bus.sync_state(member, key)
        rev2 = bus.sync_state(member, key)
        assert rev1 is not None and rev1 == rev2

        received = ()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not received:
            received = bus.drain(member, wait_s=0.2)
        assert len(received) == 1
        assert received[0].body == '{"a":1}'
        assert received[0].revision == rev1
        assert received[0].id == state_event_id(key, rev1)
        assert bus.drain(member, wait_s=0.2) == ()

        with pytest.raises(BusError, match="CAS retries"):
            bus.set_state(member, key, '{"a":2}', max_retries=0)


class StateCrashMachine(RuleBasedStateMachine):
    """Models set_state, crash between KV write and publish, sync_state recovery, and drain."""

    def __init__(self) -> None:
        super().__init__()
        _seq[0] += 1
        self.cluster = _cluster()
        self.member = str(TypeID("member"))
        self.key = f"sm.{_seq[0]}"
        self.seen_revisions: list[int] = []
        self.duplicates: list[int] = []
        self.latest_written_rev: int | None = None
        with env.scope({"TAU_BUS_URL": self.cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            bus.subscribe(self.member, f"state.{self.key}")

    @rule(val=st.integers(min_value=1, max_value=5), crash=st.booleans())
    def update_state(self, val: int, crash: bool) -> None:
        patch = json.dumps({"v": val})
        captured: list[int] = []

        def hook(rev: int) -> None:
            captured.append(rev)
            if crash:
                raise RuntimeError("crash after put")

        with (
            env.scope({"TAU_BUS_URL": self.cluster.url, "TAU_BUS_DOMAIN": "t1"}),
            contextlib.suppress(RuntimeError),
        ):
            bus.set_state(self.member, self.key, patch, on_after_put=hook)
        if captured:
            self.latest_written_rev = captured[-1]

    @rule()
    def recover_sync(self) -> None:
        with env.scope({"TAU_BUS_URL": self.cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            rev = bus.sync_state(self.member, self.key)
            if rev is not None:
                self.latest_written_rev = rev

    @rule()
    def drain(self) -> None:
        with env.scope({"TAU_BUS_URL": self.cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            batch = bus.drain(self.member, wait_s=0.15)
        for item in batch:
            assert item.revision is not None
            assert item.id == state_event_id(self.key, item.revision)
            if item.revision in self.seen_revisions:
                self.duplicates.append(item.revision)
            self.seen_revisions.append(item.revision)

    @invariant()
    def no_duplicate_revisions(self) -> None:
        assert not self.duplicates, f"duplicate revisions: {self.duplicates}"

    def teardown(self) -> None:
        if self.latest_written_rev is None:
            return
        self.recover_sync()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and self.latest_written_rev not in self.seen_revisions:
            self.drain()
        assert not self.duplicates
        assert self.latest_written_rev in self.seen_revisions


StateCrashMachine.TestCase.settings = settings(
    max_examples=8, stateful_step_count=8, derandomize=True, deadline=None
)
TestStateCrashMachine = StateCrashMachine.TestCase
