from __future__ import annotations

import pytest

from tau.domain.durable_resolver import (
    DurableResolverError,
    DurableSignal,
    NodeSpec,
    NodeState,
    SchedulingMode,
    SignalKind,
    apply_signal,
    create_resolver,
    demand_node,
    ready_nodes,
    replay_from_journal,
    schedule_eager,
    unresolved_dependencies,
)


def _sample_specs() -> tuple[NodeSpec, ...]:
    return (
        NodeSpec(node_id="leaf_a"),
        NodeSpec(node_id="leaf_b"),
        NodeSpec(node_id="review", dependencies=frozenset({"leaf_a"}), max_recurrence=2),
        NodeSpec(node_id="verify", dependencies=frozenset({"review", "leaf_b"})),
        NodeSpec(node_id="root", dependencies=frozenset({"verify", "leaf_a"})),
    )


def test_create_resolver_validation_errors() -> None:
    with pytest.raises(DurableResolverError, match="Invalid node_id"):
        create_resolver([NodeSpec(node_id="  ")])

    with pytest.raises(DurableResolverError, match="Duplicate node_id"):
        create_resolver([NodeSpec(node_id="a"), NodeSpec(node_id="a")])

    with pytest.raises(DurableResolverError, match="max_recurrence"):
        create_resolver([NodeSpec(node_id="a", max_recurrence=-1)])

    with pytest.raises(DurableResolverError, match="depend on itself"):
        create_resolver([NodeSpec(node_id="a", dependencies=frozenset({"a"}))])

    with pytest.raises(DurableResolverError, match="unknown dependencies"):
        create_resolver([NodeSpec(node_id="a", dependencies=frozenset({"missing"}))])

    with pytest.raises(DurableResolverError, match="Dependency cycle detected"):
        create_resolver(
            [
                NodeSpec(node_id="a", dependencies=frozenset({"b"})),
                NodeSpec(node_id="b", dependencies=frozenset({"a"})),
            ]
        )

    with pytest.raises(DurableResolverError, match="Dependency cycle detected"):
        create_resolver(
            [
                NodeSpec(node_id="root", dependencies=frozenset({"a"})),
                NodeSpec(node_id="a", dependencies=frozenset({"b"})),
                NodeSpec(node_id="b", dependencies=frozenset({"c"})),
                NodeSpec(node_id="c", dependencies=frozenset({"a"})),
            ]
        )


def test_unknown_node_and_invalid_signal_envelope_errors() -> None:
    state = create_resolver(_sample_specs())
    with pytest.raises(DurableResolverError, match="Unknown node_id"):
        demand_node(state, "ghost")
    with pytest.raises(DurableResolverError, match="Unknown node_id"):
        unresolved_dependencies(state, "ghost")
    with pytest.raises(DurableResolverError, match="Unknown node_id"):
        apply_signal(
            state,
            DurableSignal(signal_id="s1", node_id="ghost", kind=SignalKind.DEMAND),
        )
    with pytest.raises(DurableResolverError, match="Invalid signal_id"):
        apply_signal(
            state,
            DurableSignal(signal_id="   ", node_id="leaf_a", kind=SignalKind.DEMAND),
        )
    with pytest.raises(DurableResolverError, match="epoch must be >= 0"):
        apply_signal(
            state,
            DurableSignal(signal_id="s-neg", node_id="leaf_a", kind=SignalKind.DEMAND, epoch=-1),
        )
    with pytest.raises(DurableResolverError, match="Future epoch 2 > current epoch 0"):
        apply_signal(
            state,
            DurableSignal(signal_id="s-fut", node_id="leaf_a", kind=SignalKind.DEMAND, epoch=2),
        )

    # Out-of-order replay with a future-epoch signal fails closed.
    out_of_order = (
        DurableSignal(signal_id="d1", node_id="review", kind=SignalKind.DEMAND, epoch=0),
        DurableSignal(signal_id="r-fut", node_id="review", kind=SignalKind.RESOLVED, epoch=1),
    )
    with pytest.raises(DurableResolverError, match="Future epoch 1 > current epoch 0"):
        replay_from_journal(_sample_specs(), out_of_order, mode=SchedulingMode.LAZY)


def test_lazy_outside_in_demand_and_signal_join_fan_in() -> None:
    state = create_resolver(_sample_specs(), mode=SchedulingMode.LAZY)
    # Schedule eager in lazy mode is a strict no-op (inv_lazy_demand_only).
    assert schedule_eager(state) == state
    assert ready_nodes(state) == ()

    # Demand only review -> activates leaf_a (Ready) and review (Waiting); leaf_b stays Pending.
    state = apply_signal(
        state,
        DurableSignal(signal_id="d1", node_id="review", kind=SignalKind.DEMAND),
    )
    assert ready_nodes(state) == ("leaf_a",)
    assert state.nodes["review"].state is NodeState.WAITING
    assert state.nodes["leaf_b"].state is NodeState.PENDING
    assert unresolved_dependencies(state, "review") == frozenset({"leaf_a"})

    # Demand again is idempotent for already-demanded nodes.
    state_redemand = demand_node(state, "review")
    assert state_redemand.nodes == state.nodes

    # Resolving leaf_a promotes review to Ready.
    state = apply_signal(
        state,
        DurableSignal(signal_id="r1", node_id="leaf_a", kind=SignalKind.RESOLVED, payload="ok-a"),
    )
    assert state.nodes["leaf_a"].state is NodeState.RESOLVED
    assert state.nodes["leaf_a"].last_payload == "ok-a"
    assert ready_nodes(state) == ("review",)

    # Now demand root -> activates verify, leaf_b, root; leaf_b is Ready, verify/root Waiting.
    state = apply_signal(
        state,
        DurableSignal(signal_id="d2", node_id="root", kind=SignalKind.DEMAND),
    )
    assert set(ready_nodes(state)) == {"leaf_b", "review"}
    assert state.nodes["verify"].state is NodeState.WAITING
    assert state.nodes["root"].state is NodeState.WAITING

    # Resolve review alone -> verify still Waiting on leaf_b.
    state = apply_signal(
        state,
        DurableSignal(signal_id="r2", node_id="review", kind=SignalKind.RESOLVED),
    )
    assert state.nodes["verify"].state is NodeState.WAITING
    assert unresolved_dependencies(state, "verify") == frozenset({"leaf_b"})

    # Resolve leaf_b -> verify join fires (Ready), root still Waiting on verify.
    state = apply_signal(
        state,
        DurableSignal(signal_id="r3", node_id="leaf_b", kind=SignalKind.RESOLVED),
    )
    assert ready_nodes(state) == ("verify",)
    assert state.nodes["root"].state is NodeState.WAITING

    # Resolve verify -> root join fires (Ready) -> resolve root.
    state = apply_signal(
        state,
        DurableSignal(signal_id="r4", node_id="verify", kind=SignalKind.RESOLVED),
    )
    assert ready_nodes(state) == ("root",)
    state = apply_signal(
        state,
        DurableSignal(signal_id="r5", node_id="root", kind=SignalKind.RESOLVED, payload="shipped"),
    )
    assert state.nodes["root"].state is NodeState.RESOLVED
    assert state.nodes["root"].last_payload == "shipped"
    assert ready_nodes(state) == ()


def test_eager_scheduling_activates_all_pending_nodes() -> None:
    state = create_resolver(_sample_specs(), mode=SchedulingMode.EAGER)
    state = schedule_eager(state)
    assert ready_nodes(state) == ("leaf_a", "leaf_b")
    assert state.nodes["review"].state is NodeState.WAITING
    assert state.nodes["verify"].state is NodeState.WAITING
    assert state.nodes["root"].state is NodeState.WAITING

    # Resolving leaf_a in eager mode works without explicit demand_node.
    state = apply_signal(
        state,
        DurableSignal(signal_id="e1", node_id="leaf_a", kind=SignalKind.RESOLVED),
    )
    assert set(ready_nodes(state)) == {"leaf_b", "review"}

    # Replaying journal in eager mode reproduces identical state.
    replayed = replay_from_journal(_sample_specs(), state.journal, mode=SchedulingMode.EAGER)
    assert replayed == state


def test_join_soundness_and_lazy_guards_reject_illegal_transitions() -> None:
    state = create_resolver(_sample_specs(), mode=SchedulingMode.LAZY)
    # Undemanded nodes in lazy mode cannot be resolved, reworked, or failed.
    with pytest.raises(DurableResolverError, match="undemanded"):
        apply_signal(
            state,
            DurableSignal(signal_id="bad1", node_id="leaf_a", kind=SignalKind.RESOLVED),
        )
    with pytest.raises(DurableResolverError, match="undemanded"):
        apply_signal(
            state,
            DurableSignal(signal_id="bad-rw", node_id="review", kind=SignalKind.REWORK_REQUESTED),
        )
    with pytest.raises(DurableResolverError, match="undemanded"):
        apply_signal(
            state,
            DurableSignal(signal_id="bad-fail", node_id="leaf_b", kind=SignalKind.FAILED),
        )

    state = demand_node(state, "root")
    # Node with unresolved deps cannot be resolved prematurely.
    with pytest.raises(DurableResolverError, match="unresolved dependencies"):
        apply_signal(
            state,
            DurableSignal(signal_id="bad2", node_id="root", kind=SignalKind.RESOLVED),
        )

    # Already-resolved node cannot be resolved a second time with a new signal_id.
    state = apply_signal(
        state,
        DurableSignal(signal_id="ok1", node_id="leaf_a", kind=SignalKind.RESOLVED),
    )
    with pytest.raises(DurableResolverError, match="from state Resolved"):
        apply_signal(
            state,
            DurableSignal(signal_id="bad3", node_id="leaf_a", kind=SignalKind.RESOLVED),
        )


def test_bounded_recurrence_reverify_exhaustion_and_downstream_invalidation() -> None:
    specs = _sample_specs()
    state = create_resolver(specs, mode=SchedulingMode.LAZY)
    state = apply_signal(
        state,
        DurableSignal(signal_id="d1", node_id="root", kind=SignalKind.DEMAND),
    )
    state = apply_signal(
        state,
        DurableSignal(signal_id="r1", node_id="leaf_a", kind=SignalKind.RESOLVED),
    )
    state = apply_signal(
        state,
        DurableSignal(signal_id="r2", node_id="leaf_b", kind=SignalKind.RESOLVED),
    )
    state = apply_signal(
        state,
        DurableSignal(signal_id="r3", node_id="review", kind=SignalKind.RESOLVED),
    )
    state = apply_signal(
        state,
        DurableSignal(signal_id="r4", node_id="verify", kind=SignalKind.RESOLVED),
    )

    # First rework: recurrence_count 0 -> 1, epoch bumps for review, verify, root.
    state = apply_signal(
        state,
        DurableSignal(
            signal_id="rw1",
            node_id="review",
            kind=SignalKind.REWORK_REQUESTED,
            epoch=0,
            payload="fix-lint",
        ),
    )
    assert state.nodes["review"].recurrence_count == 1
    assert state.nodes["review"].epoch == 1
    assert state.nodes["review"].state is NodeState.READY
    assert state.nodes["verify"].state is NodeState.WAITING
    assert state.nodes["verify"].epoch == 1
    assert state.nodes["root"].state is NodeState.WAITING
    assert state.nodes["root"].epoch == 1

    # Stale epoch=0 signal is ignored safely.
    stale = apply_signal(
        state,
        DurableSignal(signal_id="stale", node_id="review", kind=SignalKind.RESOLVED, epoch=0),
    )
    assert stale == state

    # Re-resolve review at epoch 1 -> verify becomes Ready.
    state = apply_signal(
        state,
        DurableSignal(signal_id="r5", node_id="review", kind=SignalKind.RESOLVED, epoch=1),
    )
    assert state.nodes["verify"].state is NodeState.READY

    # Second rework: recurrence_count 1 -> 2 (at max_recurrence).
    state = apply_signal(
        state,
        DurableSignal(
            signal_id="rw2",
            node_id="review",
            kind=SignalKind.REWORK_REQUESTED,
            epoch=1,
            payload="fix-types",
        ),
    )
    assert state.nodes["review"].recurrence_count == 2
    assert state.nodes["review"].epoch == 2

    # Re-resolve review and verify at epoch 2 so verify is Resolved and root is Ready!
    state = apply_signal(
        state,
        DurableSignal(signal_id="r6", node_id="review", kind=SignalKind.RESOLVED, epoch=2),
    )
    state = apply_signal(
        state,
        DurableSignal(signal_id="r7", node_id="verify", kind=SignalKind.RESOLVED, epoch=2),
    )
    assert state.nodes["verify"].state is NodeState.RESOLVED
    assert state.nodes["root"].state is NodeState.READY

    # Third rework exceeds max_recurrence=2 -> transitions review to FAILED AND
    # invalidates downstream verify and root back to WAITING (inv_join_soundness).
    state = apply_signal(
        state,
        DurableSignal(
            signal_id="rw3",
            node_id="review",
            kind=SignalKind.REWORK_REQUESTED,
            epoch=2,
            payload="exhausted",
        ),
    )
    assert state.nodes["review"].state is NodeState.FAILED
    assert state.nodes["review"].recurrence_count == 2
    assert state.nodes["verify"].state is NodeState.WAITING
    assert state.nodes["verify"].epoch == 3
    assert state.nodes["root"].state is NodeState.WAITING
    assert state.nodes["root"].epoch == 3

    # Rework on a terminal FAILED node is rejected (cannot resurrect).
    with pytest.raises(DurableResolverError, match="terminal Failed node"):
        apply_signal(
            state,
            DurableSignal(
                signal_id="rw4",
                node_id="review",
                kind=SignalKind.REWORK_REQUESTED,
                epoch=2,
            ),
        )

    # Crash/restart replay from journal reproduces exact state!
    replayed = replay_from_journal(specs, state.journal, mode=SchedulingMode.LAZY)
    assert replayed == state


def test_rework_with_unresolved_dep_and_explicit_failed_invalidates_downstream() -> None:
    specs = (
        NodeSpec(node_id="a"),
        NodeSpec(node_id="b", dependencies=frozenset({"a"}), max_recurrence=1),
        NodeSpec(node_id="c", dependencies=frozenset({"b"})),
    )
    state = create_resolver(specs, mode=SchedulingMode.LAZY)
    state = apply_signal(
        state,
        DurableSignal(signal_id="d1", node_id="b", kind=SignalKind.DEMAND),
    )
    # c is still Pending; rework on b while a is unresolved keeps b Waiting and c Pending.
    state = apply_signal(
        state,
        DurableSignal(signal_id="rw1", node_id="b", kind=SignalKind.REWORK_REQUESTED, epoch=0),
    )
    assert state.nodes["b"].state is NodeState.WAITING
    assert state.nodes["c"].state is NodeState.PENDING

    # Resolve a -> b becomes Ready -> explicit FAILED on a invalidates b back to Waiting!
    state = apply_signal(
        state,
        DurableSignal(signal_id="ra", node_id="a", kind=SignalKind.RESOLVED, epoch=0),
    )
    assert state.nodes["b"].state is NodeState.READY

    state = apply_signal(
        state,
        DurableSignal(signal_id="fa", node_id="a", kind=SignalKind.FAILED, epoch=0, payload="boom"),
    )
    assert state.nodes["a"].state is NodeState.FAILED
    assert state.nodes["a"].last_payload == "boom"
    assert state.nodes["b"].state is NodeState.WAITING
    assert state.nodes["b"].epoch == 2
    assert state.nodes["c"].state is NodeState.PENDING


def test_crash_replay_idempotency_and_level_triggered_wake() -> None:
    specs = _sample_specs()
    state = create_resolver(specs, mode=SchedulingMode.LAZY)
    sig_d = DurableSignal(signal_id="d1", node_id="review", kind=SignalKind.DEMAND)
    sig_a = DurableSignal(signal_id="r1", node_id="leaf_a", kind=SignalKind.RESOLVED)
    sig_wake = DurableSignal(signal_id="w1", node_id="review", kind=SignalKind.WAKE)

    state = apply_signal(state, sig_d)
    state = apply_signal(state, sig_a)
    # Level-triggered WAKE does not pollute journal or emit duplicate effects.
    after_wake = apply_signal(state, sig_wake)
    assert after_wake == state

    # Duplicate delivery of sig_a is a pure no-op with zero duplicate effects.
    after_dup = apply_signal(state, sig_a)
    assert after_dup == state
    assert state.effects_emitted == ("leaf_a@0:resolved",)

    # Replay with duplicated journal signals produces identical state and effects.
    duplicated_log = (*state.journal, sig_d, sig_a, sig_wake)
    replayed = replay_from_journal(specs, duplicated_log, mode=SchedulingMode.LAZY)
    assert replayed == state
    assert replayed.effects_emitted == ("leaf_a@0:resolved",)
