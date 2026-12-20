"""Behavioral ITF trace-replay driver binding models/decision_graph/algebra.qnt to Python."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, cast

import pytest

from tau.domain.decision_graph import (
    LeafKind,
    LeafResult,
    ReducerKind,
    SequenceStep,
    Verdict,
    eval_all,
    eval_any,
    eval_branch,
    eval_fallback,
    eval_k_of_n,
    eval_map,
    eval_sequence,
    evaluate_pr_ready,
    verdict_rank,
)
from tau.testing.itf_replay import run_quint_itf, unwrap_itf_value

REPO_ROOT = Path(__file__).resolve().parents[2]
ALGEBRA_QNT = REPO_ROOT / "models" / "decision_graph" / "algebra.qnt"


def _replay_leaf_evals(records: list[dict[str, Any]]) -> int:
    for rec in records:
        leaf = LeafResult(
            name="itf_leaf",
            kind=cast(LeafKind, rec["kind"]),
            verdict=cast(Verdict, rec["verdict"]),
            confidence=int(rec["confidence"]) / 100.0,
            max_prob=int(rec["max_prob"]) / 100.0,
            min_confidence=int(rec["min_confidence"]) / 100.0,
            cost=float(rec["cost"]),
        )
        assert leaf.verdict == rec["verdict"]
    return len(records)


def _replay_order_checks(records: list[dict[str, Any]]) -> int:
    for rec in records:
        va = cast(list[Verdict], rec["verdicts_a"])
        vb = cast(list[Verdict], rec["verdicts_b"])
        k = int(rec["k"])
        assert eval_all(va) == rec["all_a"]
        assert eval_all(vb) == rec["all_b"]
        assert eval_any(va) == rec["any_a"]
        assert eval_any(vb) == rec["any_b"]
        assert eval_k_of_n(k, va) == rec["kofn_a"]
        assert eval_k_of_n(k, vb) == rec["kofn_b"]
    return len(records)


def _replay_sequence_checks(records: list[dict[str, Any]]) -> int:
    for rec in records:
        verdicts = cast(list[Verdict], rec["verdicts"])
        costs = [float(c) for c in rec["costs"]]
        steps = [
            SequenceStep(name=f"s{i}", cost=cost, evaluator=lambda v=v: v)
            for i, (v, cost) in enumerate(zip(verdicts, costs, strict=True))
        ]
        outcome = eval_sequence(steps)
        assert outcome.verdict == rec["seq_verdict"]
        assert outcome.total_cost == float(rec["seq_cost"])
        assert eval_all(verdicts) == rec["full_verdict"]
        assert sum(costs) == float(rec["full_cost"])
    return len(records)


def _replay_monotonicity_checks(records: list[dict[str, Any]]) -> int:
    for rec in records:
        before = cast(list[Verdict], rec["before"])
        after = cast(list[Verdict], rec["after"])
        k = int(rec["k"])
        assert eval_all(before) == rec["all_before"]
        assert eval_all(after) == rec["all_after"]
        assert eval_any(before) == rec["any_before"]
        assert eval_any(after) == rec["any_after"]
        assert eval_k_of_n(k, before) == rec["kofn_before"]
        assert eval_k_of_n(k, after) == rec["kofn_after"]
        assert verdict_rank(eval_all(after)) >= verdict_rank(eval_all(before))
    return len(records)


def _replay_kofn_endpoint_checks(records: list[dict[str, Any]]) -> int:
    for rec in records:
        verdicts = cast(list[Verdict], rec["verdicts"])
        assert eval_k_of_n(len(verdicts), verdicts) == rec["k_eq_n"]
        assert eval_all(verdicts) == rec["all_v"]
        assert eval_k_of_n(1, verdicts) == rec["k_eq_1"]
        assert eval_any(verdicts) == rec["any_v"]
    return len(records)


def _replay_branch_checks(records: list[dict[str, Any]]) -> int:
    for rec in records:
        declared = frozenset(str(n) for n in rec["declared_nodes"])
        target = str(rec["selected_target"])
        terminal = cast(Verdict, rec["terminal_verdict"])
        actual = eval_branch(
            declared_nodes=declared,
            target=target,
            evaluator=lambda _, t=terminal: t,
            depth=int(rec["depth"]),
        )
        assert actual == terminal
    return len(records)


def _replay_map_checks(records: list[dict[str, Any]]) -> int:
    for rec in records:
        items = cast(list[Verdict], rec["item_verdicts"])
        reducer = cast(ReducerKind, rec["reducer"])
        actual = eval_map(items, lambda v: v, reducer=reducer, k=int(rec["k"]))
        assert actual == rec["result"]
    return len(records)


def _replay_fallback_checks(records: list[dict[str, Any]]) -> int:
    for rec in records:
        primary = cast(Verdict, rec["primary"])
        secondary = cast(Verdict, rec["secondary"])
        human = cast(Verdict, rec["human_verdict"])
        outcome = eval_fallback(
            [
                ("primary", lambda v=primary: v),
                ("secondary", lambda v=secondary: v),
                ("human", lambda v=human: v),
            ]
        )
        assert outcome.verdict == rec["final_verdict"]
        assert outcome.resolved_by == rec["resolved_by"]
        assert outcome.depth == int(rec["depth"])
    return len(records)


def _replay_worked_examples(state: dict[str, Any]) -> int:
    count = 0
    for rec in state["pr_ready_evals"]:
        actual = evaluate_pr_ready(
            ci_green=cast(Verdict, rec["ci_green"]),
            approved=cast(Verdict, rec["approved"]),
            no_unresolved_threads=cast(Verdict, rec["no_unresolved_threads"]),
            carried_approval_patch_id=cast(Verdict, rec["carried_approval_patch_id"]),
            not_draft=cast(Verdict, rec["not_draft"]),
        )
        assert actual == rec["verdict"]
        count += 1

    for rec in state["risk_evals"]:
        vs: list[Verdict] = [
            cast(Verdict, rec["touches_accounting"]),
            cast(Verdict, rec["touches_auth"]),
            cast(Verdict, rec["touches_data_migration"]),
            cast(Verdict, rec["touches_public_api"]),
            cast(Verdict, rec["missing_tests"]),
        ]
        combined = eval_all(vs)
        assert combined == rec["combined_verdict"]
        human = cast(Verdict, rec["human_verdict"])
        outcome = eval_fallback([("combiner", lambda v=combined: v), ("human", lambda v=human: v)])
        assert outcome.verdict == rec["final_verdict"]
        assert outcome.resolved_by == rec["resolved_by"]
        count += 1
    return count


def replay_algebra_state(state: dict[str, Any]) -> int:
    """Replay every record in a Quint algebra.qnt state against Python domain combinators."""
    return (
        _replay_leaf_evals(state["leaf_evals"])
        + _replay_order_checks(state["order_checks"])
        + _replay_sequence_checks(state["sequence_checks"])
        + _replay_monotonicity_checks(state["monotonicity_checks"])
        + _replay_kofn_endpoint_checks(state["kofn_endpoint_checks"])
        + _replay_branch_checks(state["branch_checks"])
        + _replay_map_checks(state["map_checks"])
        + _replay_fallback_checks(state["fallback_checks"])
        + _replay_worked_examples(state)
    )


def test_unwrap_itf_value_handles_all_tags() -> None:
    raw = {
        "n": {"#bigint": "42"},
        "s": {"#set": [{"#bigint": "1"}, {"#bigint": "2"}]},
        "t": {"#tup": ["a", {"#bigint": "3"}]},
        "m": {"#map": [["k1", {"#bigint": "10"}], ["k2", {"#bigint": "20"}]]},
        "v": {"#variant": {"tag": "Some", "value": {"#bigint": "7"}}},
    }
    assert unwrap_itf_value(raw) == {
        "n": 42,
        "s": [1, 2],
        "t": ("a", 3),
        "m": {"k1": 10, "k2": 20},
        "v": {"tag": "Some", "value": 7},
    }


@pytest.mark.parametrize("seed", [42, 1337, 9001])
def test_decision_graph_algebra_itf_replay(seed: int) -> None:
    trace = run_quint_itf(ALGEBRA_QNT, max_samples=1, max_steps=25, seed=seed)
    assert len(trace.states) > 1
    replayed_records = 0
    for state in trace.states:
        replayed_records += replay_algebra_state(state)
    assert replayed_records > 0


def test_decision_graph_itf_replay_fails_loudly_on_mutated_state() -> None:
    trace = run_quint_itf(ALGEBRA_QNT, max_samples=1, max_steps=15, seed=42)
    final_state = copy.deepcopy(trace.states[-1])
    final_state["order_checks"].append(
        {
            "verdicts_a": ["pass", "fail", "pass"],
            "verdicts_b": ["pass", "pass", "fail"],
            "k": 2,
            "all_a": "pass",  # corrupted: fail must dominate
            "all_b": "fail",
            "any_a": "pass",
            "any_b": "pass",
            "kofn_a": "pass",
            "kofn_b": "pass",
        }
    )
    with pytest.raises(AssertionError):
        replay_algebra_state(final_state)
