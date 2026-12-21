"""Unit and crash-recovery tests for durable resolver JSONL adapter & compute strategy registry."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from tau.adapters.durable_resolver_jsonl import JsonlResolverJournal
from tau.contracts.durable_resolver import (
    ComputeStrategy,
    JournalIntegrityReport,
    ResolverJournal,
    ResolverJournalError,
    StrategyKind,
)
from tau.domain.compute_strategy import (
    COLUMNAR_BATCH_THRESHOLD,
    ComputeStrategyError,
    ComputeStrategyRegistry,
    DuplicateStrategyError,
    UnknownStrategyError,
    WorkloadProfile,
    select_strategy_kind,
    validate_strategy_kind,
)
from tau.domain.durable_resolver import (
    DurableSignal,
    NodeSpec,
    NodeState,
    SchedulingMode,
    SignalKind,
    apply_signal,
    create_resolver,
    ready_nodes,
    replay_from_journal,
)


@dataclass(frozen=True)
class _StubStrategy:
    name: str
    kind: StrategyKind
    tag: str

    def execute(self, request: int) -> str:
        return f"{self.tag}:{request}"


def _build_full_registry() -> ComputeStrategyRegistry[int, str]:
    registry: ComputeStrategyRegistry[int, str] = ComputeStrategyRegistry()
    return (
        registry.register(_StubStrategy("decider-default", "pure_decider", "decider"))
        .register(_StubStrategy("columnar-v1", "columnar_batch", "columnar"))
        .register(_StubStrategy("wasm-ecs-v1", "wasm_ecs", "wasm"))
        .register(_StubStrategy("worker-pool-v1", "external_worker", "worker"))
    )


def _sample_specs() -> tuple[NodeSpec, ...]:
    return (
        NodeSpec("lint"),
        NodeSpec("test"),
        NodeSpec("review", dependencies=frozenset({"lint", "test"}), max_recurrence=2),
        NodeSpec("merge", dependencies=frozenset({"review"})),
    )


# ---------------------------------------------------------------------------
# ComputeStrategyRegistry & deterministic workload selection tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_select_strategy_kind_deterministic_workload_profiles() -> None:
    assert select_strategy_kind(WorkloadProfile()) == "pure_decider"
    assert select_strategy_kind(WorkloadProfile(batch_size=COLUMNAR_BATCH_THRESHOLD - 1)) == (
        "pure_decider"
    )
    assert select_strategy_kind(WorkloadProfile(batch_size=COLUMNAR_BATCH_THRESHOLD)) == (
        "columnar_batch"
    )
    assert select_strategy_kind(WorkloadProfile(requires_sandbox=True)) == "wasm_ecs"
    assert select_strategy_kind(WorkloadProfile(ecs_simulation=True)) == "wasm_ecs"
    assert select_strategy_kind(WorkloadProfile(requires_external_io=True)) == "external_worker"
    # Precedence: preferred_kind > external_io > sandbox/ecs > columnar > pure_decider
    assert (
        select_strategy_kind(
            WorkloadProfile(
                batch_size=500,
                requires_sandbox=True,
                requires_external_io=True,
            )
        )
        == "external_worker"
    )
    assert (
        select_strategy_kind(
            WorkloadProfile(
                batch_size=500,
                requires_sandbox=True,
                requires_external_io=True,
                preferred_kind="pure_decider",
            )
        )
        == "pure_decider"
    )


@pytest.mark.unit
def test_registry_select_and_execute_across_all_strategy_kinds() -> None:
    registry = _build_full_registry()
    strategy: ComputeStrategy[int, str] = registry.select(WorkloadProfile())
    assert strategy.kind == "pure_decider"
    assert registry.execute(WorkloadProfile(), 7) == "decider:7"
    assert registry.execute(WorkloadProfile(batch_size=128), 7) == "columnar:7"
    assert registry.execute(WorkloadProfile(ecs_simulation=True), 7) == "wasm:7"
    assert registry.execute(WorkloadProfile(requires_external_io=True), 7) == "worker:7"


@pytest.mark.unit
def test_registry_priority_and_lexicographic_tie_breaking() -> None:
    registry: ComputeStrategyRegistry[int, str] = (
        ComputeStrategyRegistry[int, str]()
        .register(_StubStrategy("decider-z", "pure_decider", "z"), priority=10)
        .register(_StubStrategy("decider-a", "pure_decider", "a"), priority=10)
        .register(_StubStrategy("decider-top", "pure_decider", "top"), priority=20)
        .register(_StubStrategy("columnar-a", "columnar_batch", "col"), priority=5)
    )
    assert [s.name for s in registry.list_strategies()] == [
        "decider-top",
        "decider-a",
        "decider-z",
        "columnar-a",
    ]
    assert [s.name for s in registry.list_strategies(kind="pure_decider")] == [
        "decider-top",
        "decider-a",
        "decider-z",
    ]
    assert registry.select(WorkloadProfile()).name == "decider-top"

    tied: ComputeStrategyRegistry[int, str] = (
        ComputeStrategyRegistry[int, str]()
        .register(_StubStrategy("decider-b", "pure_decider", "b"), priority=5)
        .register(_StubStrategy("decider-a", "pure_decider", "a"), priority=5)
    )
    assert tied.select(WorkloadProfile()).name == "decider-a"


@pytest.mark.unit
def test_registry_preferred_name_and_kind_consistency() -> None:
    registry = _build_full_registry()
    selected = registry.select(
        WorkloadProfile(preferred_name="wasm-ecs-v1", preferred_kind="wasm_ecs")
    )
    assert selected.name == "wasm-ecs-v1"
    assert registry.select(WorkloadProfile(preferred_name="columnar-v1")).name == "columnar-v1"

    with pytest.raises(ComputeStrategyError, match="has kind 'wasm_ecs', expected 'pure_decider'"):
        registry.select(
            WorkloadProfile(preferred_name="wasm-ecs-v1", preferred_kind="pure_decider")
        )


@pytest.mark.unit
def test_registry_fail_closed_errors() -> None:
    empty: ComputeStrategyRegistry[int, str] = ComputeStrategyRegistry()

    with pytest.raises(UnknownStrategyError, match="Unknown compute strategy kind"):
        validate_strategy_kind("invalid_kind")

    with pytest.raises(ComputeStrategyError, match="batch_size must be >= 1"):
        select_strategy_kind(WorkloadProfile(batch_size=0))

    with pytest.raises(UnknownStrategyError, match="Unknown compute strategy kind"):
        select_strategy_kind(WorkloadProfile(preferred_kind=cast(StrategyKind, "bogus")))

    with pytest.raises(ComputeStrategyError, match="Invalid compute strategy name"):
        empty.register(_StubStrategy("   ", "pure_decider", "x"))

    with pytest.raises(ComputeStrategyError, match="Invalid compute strategy name"):
        empty.register(_StubStrategy(" padded ", "pure_decider", "x"))

    with pytest.raises(UnknownStrategyError, match="Unknown compute strategy kind"):
        empty.register(_StubStrategy("bad-kind", cast(StrategyKind, "nope"), "x"))

    with pytest.raises(UnknownStrategyError, match="Unknown compute strategy: 'missing'"):
        empty.get("missing")

    with pytest.raises(UnknownStrategyError, match="Unknown compute strategy: 'missing'"):
        empty.select(WorkloadProfile(preferred_name="missing"))

    with pytest.raises(
        UnknownStrategyError, match="No compute strategy registered for kind 'wasm_ecs'"
    ):
        empty.select(WorkloadProfile(requires_sandbox=True))

    single = empty.register(_StubStrategy("decider-1", "pure_decider", "d1"))
    with pytest.raises(DuplicateStrategyError, match="already registered"):
        single.register(_StubStrategy("decider-1", "pure_decider", "d1-dup"))

    with pytest.raises(UnknownStrategyError, match="Unknown compute strategy kind"):
        single.list_strategies(kind=cast(StrategyKind, "unknown"))


@pytest.mark.unit
@pytest.mark.parametrize("bad_value", [True, False, float("nan"), 1.5, "64"])
def test_registry_rejects_bool_nan_and_non_int_numeric_fields(bad_value: object) -> None:
    registry = _build_full_registry()
    with pytest.raises(ComputeStrategyError, match="Workload batch_size must be an integer"):
        select_strategy_kind(WorkloadProfile(batch_size=cast(int, bad_value)))
    with pytest.raises(ComputeStrategyError, match="Workload batch_size must be an integer"):
        registry.select(WorkloadProfile(batch_size=cast(int, bad_value)))
    with pytest.raises(ComputeStrategyError, match="Strategy priority must be an integer"):
        registry.register(
            _StubStrategy("decider-bad-prio", "pure_decider", "x"),
            priority=cast(int, bad_value),
        )


# ---------------------------------------------------------------------------
# JsonlResolverJournal crash-safety, fsync, and restart recovery tests
# ---------------------------------------------------------------------------


@pytest.mark.conformance
def test_jsonl_journal_empty_and_protocol_conformance(tmp_path: Path) -> None:
    journal_path = tmp_path / "resolver.jsonl"
    journal: ResolverJournal[DurableSignal] = JsonlResolverJournal(journal_path)
    assert journal.load() == ()
    assert journal.truncate_check() == JournalIntegrityReport(
        healthy=True,
        total_lines=0,
        valid_records=0,
    )
    assert not journal_path.exists()


@pytest.mark.conformance
def test_jsonl_journal_append_invokes_fsync_and_persists_cleanly(tmp_path: Path) -> None:
    fsync_calls: list[int] = []

    def _spy_fsync(fd: int) -> None:
        fsync_calls.append(fd)

    journal_path = tmp_path / "nested" / "journal.jsonl"
    journal = JsonlResolverJournal(journal_path, fsync=_spy_fsync)
    assert journal.path == journal_path

    sig1 = DurableSignal("sig-1", "lint", SignalKind.DEMAND, epoch=0, payload="start")
    sig2 = DurableSignal("sig-2", "lint", SignalKind.RESOLVED, epoch=0, payload="ok")
    journal.append(sig1)
    journal.append(sig2)

    assert len(fsync_calls) == 2
    assert journal.load() == (sig1, sig2)
    assert journal.truncate_check() == JournalIntegrityReport(
        healthy=True,
        total_lines=2,
        valid_records=2,
    )


@pytest.mark.conformance
def test_jsonl_journal_round_trip_restart_recovery_and_duplicate_replay(tmp_path: Path) -> None:
    specs = _sample_specs()
    journal_path = tmp_path / "workflow.jsonl"
    writer = JsonlResolverJournal(journal_path)

    signals = (
        DurableSignal("s1", "merge", SignalKind.DEMAND),
        DurableSignal("s2", "lint", SignalKind.RESOLVED, epoch=0, payload="lint-pass"),
        DurableSignal("s3", "test", SignalKind.RESOLVED, epoch=0, payload="test-pass"),
        DurableSignal("s4", "review", SignalKind.RESOLVED, epoch=0, payload="changes-requested"),
        DurableSignal("s5", "review", SignalKind.REWORK_REQUESTED, epoch=0, payload="fix-nits"),
        DurableSignal("s6", "review", SignalKind.RESOLVED, epoch=1, payload="approved"),
        DurableSignal("s7", "merge", SignalKind.WAKE),
        DurableSignal("s8", "merge", SignalKind.RESOLVED, epoch=1, payload="merged"),
    )

    live_state = create_resolver(specs, mode=SchedulingMode.LAZY)
    for sig in signals:
        writer.append(sig)
        live_state = apply_signal(live_state, sig)

    assert live_state.nodes["merge"].state is NodeState.RESOLVED
    assert live_state.nodes["review"].epoch == 1
    assert live_state.nodes["review"].recurrence_count == 1

    # Simulated process restart: fresh adapter instance reads only from disk.
    restarted_reader = JsonlResolverJournal(journal_path)
    recovered = restarted_reader.replay(specs, mode=SchedulingMode.LAZY)
    assert recovered == live_state
    assert replay_from_journal(specs, restarted_reader.load(), mode=SchedulingMode.LAZY) == (
        live_state
    )

    # Duplicate replay & stale epoch appended after restart stay idempotent (no duplicate effects).
    restarted_reader.append(DurableSignal("s6", "review", SignalKind.RESOLVED, epoch=1))
    restarted_reader.append(DurableSignal("s-stale", "review", SignalKind.RESOLVED, epoch=0))
    recovered_after_dupes = JsonlResolverJournal(journal_path).replay(
        specs,
        mode=SchedulingMode.LAZY,
    )
    assert recovered_after_dupes.nodes == live_state.nodes
    assert recovered_after_dupes.effects_emitted == live_state.effects_emitted
    assert ready_nodes(recovered_after_dupes) == ()


@pytest.mark.conformance
def test_jsonl_journal_eager_mode_restart_recovery(tmp_path: Path) -> None:
    specs = _sample_specs()
    journal_path = tmp_path / "eager.jsonl"
    journal = JsonlResolverJournal(journal_path)
    journal.append(DurableSignal("e1", "lint", SignalKind.RESOLVED, epoch=0, payload="ok"))
    recovered = JsonlResolverJournal(journal_path).replay(specs, mode=SchedulingMode.EAGER)
    assert recovered.nodes["lint"].state is NodeState.RESOLVED
    assert recovered.nodes["test"].state is NodeState.READY
    assert recovered.nodes["review"].state is NodeState.WAITING


@pytest.mark.conformance
def test_jsonl_journal_fail_closed_on_truncated_line(tmp_path: Path) -> None:
    journal_path = tmp_path / "truncated.jsonl"
    journal = JsonlResolverJournal(journal_path)
    journal.append(DurableSignal("s1", "lint", SignalKind.DEMAND))
    # Simulate mid-write crash: partial JSON line with no trailing newline on line 2.
    with journal_path.open("ab") as fh:
        fh.write(b'{"epoch":0,"kind":"resolved","node_id":"lint"')

    report = journal.truncate_check()
    assert report.healthy is False
    assert report.total_lines == 2
    assert report.valid_records == 1
    assert report.first_corrupt_line == 2
    assert report.reason == "truncated line missing trailing newline"

    with pytest.raises(ResolverJournalError, match="line 2: truncated line") as exc_info:
        journal.load()
    assert exc_info.value.line_number == 2


@pytest.mark.conformance
@pytest.mark.parametrize(
    ("bad_bytes", "expected_fragment"),
    [
        (b"{not-json\n", "malformed JSON"),
        (b"\xff\xfe\n", "invalid UTF-8"),
        (b"\n", "empty journal line"),
        (b"[1,2,3]\n", "must be a JSON object"),
        (
            b'{"epoch":0,"kind":"demand","node_id":"lint","payload":"","signal_id":""}\n',
            "field 'signal_id' must be a non-empty string",
        ),
        (
            b'{"epoch":0,"kind":"bogus","node_id":"lint","payload":"","signal_id":"s2"}\n',
            "unknown signal kind 'bogus'",
        ),
        (
            b'{"epoch":-1,"kind":"demand","node_id":"lint","payload":"","signal_id":"s2"}\n',
            "field 'epoch' must be a non-negative integer",
        ),
        (
            b'{"epoch":true,"kind":"demand","node_id":"lint","payload":"","signal_id":"s2"}\n',
            "field 'epoch' must be a non-negative integer",
        ),
        (
            b'{"epoch":0,"kind":"demand","node_id":"lint","payload":123,"signal_id":"s2"}\n',
            "field 'payload' must be a string",
        ),
    ],
)
def test_jsonl_journal_fail_closed_on_corrupted_lines_with_line_numbers(
    tmp_path: Path,
    bad_bytes: bytes,
    expected_fragment: str,
) -> None:
    journal_path = tmp_path / "corrupt.jsonl"
    journal = JsonlResolverJournal(journal_path)
    journal.append(DurableSignal("s1", "lint", SignalKind.DEMAND))
    with journal_path.open("ab") as fh:
        fh.write(bad_bytes)

    report = journal.truncate_check()
    assert report.healthy is False
    assert report.total_lines == 2
    assert report.valid_records == 1
    assert report.first_corrupt_line == 2
    assert report.reason is not None and expected_fragment in report.reason

    with pytest.raises(ResolverJournalError, match=f"line 2: .*{expected_fragment}") as exc_info:
        journal.load()
    assert exc_info.value.line_number == 2


@pytest.mark.conformance
def test_jsonl_journal_rejects_invalid_signal_bool_epoch_and_directory_path(tmp_path: Path) -> None:
    journal_path = tmp_path / "valid.jsonl"
    journal = JsonlResolverJournal(journal_path)

    with pytest.raises(ResolverJournalError, match="invalid signal_id"):
        journal.append(DurableSignal(" ", "lint", SignalKind.DEMAND))
    with pytest.raises(ResolverJournalError, match="invalid node_id"):
        journal.append(DurableSignal("s1", "", SignalKind.DEMAND))
    for bad_epoch in (-1, True, False, float("nan")):
        with pytest.raises(ResolverJournalError, match="epoch must be a non-negative integer"):
            journal.append(
                DurableSignal("s1", "lint", SignalKind.DEMAND, epoch=cast(int, bad_epoch))
            )
    assert not journal_path.exists()

    target_dir = tmp_path / "dir_target"
    target_dir.mkdir()
    dir_journal = JsonlResolverJournal(target_dir)
    with pytest.raises(ResolverJournalError, match="not a file"):
        dir_journal.append(DurableSignal("s1", "lint", SignalKind.DEMAND))
    with pytest.raises(ResolverJournalError, match="not a file"):
        dir_journal.load()
    with pytest.raises(ResolverJournalError, match="not a file"):
        dir_journal.truncate_check()
    # Defense-in-depth: rejecting a directory must not create a sidecar .lock file.
    assert not (tmp_path / "dir_target.lock").exists()
