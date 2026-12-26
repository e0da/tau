"""Behavioral Quint ITF trace-replay driver binding Model 0026 to review_policy.py (#772)."""

from __future__ import annotations

import copy
import subprocess
import tempfile
from pathlib import Path
from typing import Any, cast

import pytest

from tau.contracts.system_model import (
    DraftToReadyPolicySpec,
    PrincipalSpec,
    QuorumRequirementSpec,
    ReadyToMergePolicySpec,
    ReviewGroupSpec,
    ReviewPolicySpec,
)
from tau.domain.review_policy import (
    PrincipalReview,
    PrLifecycleStatus,
    PrReviewSnapshot,
    ReviewVerdict,
    evaluate_draft_to_ready,
    evaluate_ready_to_merge,
)
from tau.testing.itf_replay import ItfTrace, load_itf_trace, run_quint_itf

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_FILE = REPO_ROOT / "models" / "review_quorum_policy" / "review_quorum_policy.qnt"
QUINT_WARMUP_SPECS = (MODEL_FILE,)

TIER_1_MEMBERS = frozenset({"bot_r1", "bot_r2"})
TIER_2_MEMBERS = frozenset({"human_1", "human_2"})
SECURITY_MEMBERS = frozenset({"human_1", "sec_1"})
HEAD_ORDER: dict[str, int] = {"h1": 1, "h2": 2, "h3": 3, "h4": 4}

MODEL_PRINCIPALS: dict[str, PrincipalSpec] = {
    "integrator_bot": PrincipalSpec(
        id="integrator_bot",
        kind="github_app",
        trust_boundary="boundary.primary",
        capabilities=("open_pr", "push_branch", "read_repo"),
        description="Integrator bot author",
    ),
    "bot_r1": PrincipalSpec(
        id="bot_r1",
        kind="github_app",
        trust_boundary="boundary.primary",
        capabilities=("post_pr_review", "post_review_check", "read_repo"),
        description="Tier-1 bot reviewer 1",
    ),
    "bot_r2": PrincipalSpec(
        id="bot_r2",
        kind="github_app",
        trust_boundary="boundary.primary",
        capabilities=("post_pr_review", "post_review_check", "read_repo"),
        description="Tier-1 bot reviewer 2",
    ),
    "human_1": PrincipalSpec(
        id="human_1",
        kind="human_sovereign",
        trust_boundary="boundary.primary",
        capabilities=("approve_pr", "post_pr_review", "read_repo"),
        description="Human sovereign reviewer 1",
    ),
    "human_2": PrincipalSpec(
        id="human_2",
        kind="human_sovereign",
        trust_boundary="boundary.primary",
        capabilities=("approve_pr", "post_pr_review", "read_repo"),
        description="Human sovereign reviewer 2",
    ),
    "sec_1": PrincipalSpec(
        id="sec_1",
        kind="human_sovereign",
        trust_boundary="boundary.primary",
        capabilities=("approve_pr", "post_pr_review", "read_repo"),
        description="Human sovereign security reviewer",
    ),
}

MODEL_REVIEW_GROUPS: dict[str, ReviewGroupSpec] = {
    "group.tier_1": ReviewGroupSpec(
        id="group.tier_1",
        description="Tier-1 automated review group",
        trust_boundary="boundary.primary",
        member_kind="github_app",
        members=("bot_r1", "bot_r2"),
    ),
    "group.tier_2": ReviewGroupSpec(
        id="group.tier_2",
        description="Tier-2 human sovereign approval group",
        trust_boundary="boundary.primary",
        member_kind="human_sovereign",
        members=("human_1", "human_2"),
    ),
    "group.security": ReviewGroupSpec(
        id="group.security",
        description="Security human sovereign review group",
        trust_boundary="boundary.primary",
        member_kind="human_sovereign",
        members=("human_1", "sec_1"),
    ),
}

MODEL_POLICY = ReviewPolicySpec(
    id="review_policy.model_0026",
    description="Model 0026 two-tier policy with conditional disjoint security quorum",
    trust_boundary="boundary.primary",
    draft_to_ready=DraftToReadyPolicySpec(
        quorums=(QuorumRequirementSpec(group="group.tier_1", min_approvals=1),),
        require_ci_green=True,
        require_zero_unresolved_threads=True,
        require_zero_changes_requested=True,
        require_zero_unresolved_decisions=True,
    ),
    ready_to_merge=ReadyToMergePolicySpec(
        require_draft_to_ready=True,
        quorums=(
            QuorumRequirementSpec(group="group.tier_2", min_approvals=1),
            QuorumRequirementSpec(
                group="group.security",
                min_approvals=1,
                path_globs=("security/**",),
            ),
        ),
        stacked_merge_method="merge",
        standalone_merge_method="squash",
    ),
)


def _model_current_approvers(pr: dict[str, Any], members: frozenset[str]) -> set[str]:
    reviews = cast(dict[str, dict[str, Any]], pr["reviews"])
    head_id = int(pr["head_id"])
    author = str(pr["author"])
    return {
        reviewer
        for reviewer, rec in reviews.items()
        if reviewer != author
        and reviewer in members
        and rec["verdict"] == "APPROVED"
        and int(rec["head_id"]) == head_id
    }


def _model_has_active_rc(pr: dict[str, Any]) -> bool:
    reviews = cast(dict[str, dict[str, Any]], pr["reviews"])
    return any(rec["verdict"] == "CHANGES_REQUESTED" for rec in reviews.values())


def _model_draft_to_ready_holds(pr: dict[str, Any]) -> bool:
    return (
        int(pr["head_id"]) >= 1
        and bool(pr["ci_green"])
        and int(pr["open_threads"]) == 0
        and int(pr["unresolved_decisions"]) == 0
        and not _model_has_active_rc(pr)
        and len(_model_current_approvers(pr, TIER_1_MEMBERS)) >= 1
    )


def _model_has_disjoint_merge_quorum(pr: dict[str, Any]) -> bool:
    t1 = _model_current_approvers(pr, TIER_1_MEMBERS)
    t2 = _model_current_approvers(pr, TIER_2_MEMBERS)
    if bool(pr["touches_security"]):
        sec = _model_current_approvers(pr, SECURITY_MEMBERS)
        return any(len({r1, r2, r3}) == 3 for r1 in t1 for r2 in t2 for r3 in sec)
    return any(r1 != r2 for r1 in t1 for r2 in t2)


def _model_merge_enabled(pr: dict[str, Any]) -> bool:
    return (
        str(pr["status"]) == "ready"
        and _model_draft_to_ready_holds(pr)
        and _model_has_disjoint_merge_quorum(pr)
    )


def _head_label(head_id: int) -> str:
    return "" if head_id <= 0 else f"h{head_id}"


def _snapshot_from_pr_state(
    pr: dict[str, Any],
    *,
    reviews_override: tuple[PrincipalReview, ...] | None = None,
) -> PrReviewSnapshot:
    if reviews_override is not None:
        reviews = reviews_override
    else:
        raw_reviews = cast(dict[str, dict[str, Any]], pr["reviews"])
        reviews = tuple(
            PrincipalReview(
                principal_id=reviewer,
                verdict=cast(ReviewVerdict, rec["verdict"]),
                head_id=_head_label(int(rec["head_id"])),
                seq=idx,
            )
            for idx, (reviewer, rec) in enumerate(sorted(raw_reviews.items()), start=1)
        )
    changed_files = ("security/policy.py",) if bool(pr["touches_security"]) else ("py/tau/app.py",)
    return PrReviewSnapshot(
        status=cast(PrLifecycleStatus, pr["status"]),
        author=str(pr["author"]),
        head_id=_head_label(int(pr["head_id"])),
        ci_green=bool(pr["ci_green"]),
        open_threads=int(pr["open_threads"]),
        unresolved_decisions=int(pr["unresolved_decisions"]),
        reviews=reviews,
        changed_files=changed_files,
        head_order=HEAD_ORDER,
    )


def _record_review_delta(
    prev_reviews: dict[str, dict[str, Any]],
    curr_reviews: dict[str, dict[str, Any]],
    chronicle: list[PrincipalReview],
    step_idx: int,
) -> None:
    for reviewer in sorted(curr_reviews):
        curr_rec = curr_reviews[reviewer]
        if prev_reviews.get(reviewer) != curr_rec:
            chronicle.append(
                PrincipalReview(
                    principal_id=reviewer,
                    verdict=cast(ReviewVerdict, curr_rec["verdict"]),
                    head_id=_head_label(int(curr_rec["head_id"])),
                    seq=step_idx,
                )
            )


def _count_rc_clears(
    prev_reviews: dict[str, dict[str, Any]],
    curr_reviews: dict[str, dict[str, Any]],
) -> int:
    count = 0
    for reviewer, old_rec in prev_reviews.items():
        new_rec = curr_reviews.get(reviewer)
        if (
            old_rec["verdict"] == "CHANGES_REQUESTED"
            and new_rec is not None
            and new_rec["verdict"] == "APPROVED"
        ):
            count += 1
    return count


def _assert_state_parity(
    pr: dict[str, Any],
    chronicle: tuple[PrincipalReview, ...],
    step_idx: int,
) -> None:
    expected_d2r = str(pr["status"]) in ("draft", "ready") and _model_draft_to_ready_holds(pr)
    expected_merge = _model_merge_enabled(pr)
    for reviews_override in (None, chronicle):
        snap = _snapshot_from_pr_state(pr, reviews_override=reviews_override)
        d2r_eval = evaluate_draft_to_ready(
            MODEL_POLICY, MODEL_REVIEW_GROUPS, snap, principals=MODEL_PRINCIPALS
        )
        r2m_eval = evaluate_ready_to_merge(
            MODEL_POLICY, MODEL_REVIEW_GROUPS, snap, principals=MODEL_PRINCIPALS
        )
        assert d2r_eval.passed is expected_d2r, (
            f"step {step_idx} draft_to_ready mismatch: expected={expected_d2r}, "
            f"actual={d2r_eval}, pr={pr}"
        )
        assert r2m_eval.passed is expected_merge, (
            f"step {step_idx} ready_to_merge mismatch: expected={expected_merge}, "
            f"actual={r2m_eval}, pr={pr}"
        )


def _record_transition(
    prev_pr: dict[str, Any] | None,
    curr_pr: dict[str, Any],
    stats: dict[str, int],
) -> None:
    if prev_pr is None:
        return
    prev_status = str(prev_pr["status"])
    curr_status = str(curr_pr["status"])
    if prev_status == "draft" and curr_status == "ready":
        stats["promotions"] += 1
        prev_snap = _snapshot_from_pr_state(prev_pr)
        assert evaluate_draft_to_ready(
            MODEL_POLICY, MODEL_REVIEW_GROUPS, prev_snap, principals=MODEL_PRINCIPALS
        ).passed
    elif prev_status == "ready" and curr_status == "merged":
        stats["merges"] += 1
        prev_snap = _snapshot_from_pr_state(prev_pr)
        assert evaluate_ready_to_merge(
            MODEL_POLICY, MODEL_REVIEW_GROUPS, prev_snap, principals=MODEL_PRINCIPALS
        ).passed
    elif prev_status == "ready" and curr_status == "draft":
        stats["demotions"] += 1


def replay_review_quorum_trace(states: tuple[dict[str, Any], ...]) -> dict[str, int]:
    """Replay every state of a Model 0026 ITF trace against Python domain evaluators."""
    chronicle: list[PrincipalReview] = []
    prev_reviews: dict[str, dict[str, Any]] = {}
    prev_pr: dict[str, Any] | None = None
    stats = {"states": 0, "promotions": 0, "merges": 0, "demotions": 0, "rc_clears": 0}

    for step_idx, state in enumerate(states):
        pr = cast(dict[str, Any], state["pr"])
        curr_reviews = cast(dict[str, dict[str, Any]], pr["reviews"])
        stats["rc_clears"] += _count_rc_clears(prev_reviews, curr_reviews)
        _record_review_delta(prev_reviews, curr_reviews, chronicle, step_idx)
        _assert_state_parity(pr, tuple(chronicle), step_idx)
        _record_transition(prev_pr, pr, stats)
        prev_reviews = copy.deepcopy(curr_reviews)
        prev_pr = pr
        stats["states"] += 1

    return stats


def _run_quint_witness_itf(invariant_expr: str, *, seed: int = 38) -> ItfTrace:
    """Run Quint to capture a live ITF witness trace violating ``invariant_expr``."""
    with tempfile.TemporaryDirectory(prefix="tau-0026-itf-") as tmpdir:
        out_path = Path(tmpdir) / "witness.itf.json"
        cmd = [
            "quint",
            "run",
            "--backend=rust",
            f"--out-itf={out_path}",
            "--max-samples=2000",
            "--max-steps=50",
            f"--seed={seed}",
            f"--invariant={invariant_expr}",
            str(MODEL_FILE),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        assert proc.returncode != 0 and out_path.is_file(), (
            f"expected Quint witness trace for {invariant_expr!r}, exit={proc.returncode}\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        )
        return load_itf_trace(out_path)


@pytest.mark.parametrize("seed", [2, 6, 10, 12, 22])
def test_review_quorum_policy_seeded_itf_replay(seed: int) -> None:
    trace = run_quint_itf(MODEL_FILE, max_samples=1, max_steps=60, seed=seed)
    assert len(trace.states) > 1
    stats = replay_review_quorum_trace(trace.states)
    assert stats["states"] == len(trace.states)


@pytest.mark.parametrize(
    ("scenario_id", "witness_invariant"),
    [
        (
            "integrator_bot_standard_merge",
            (
                'not(pr.status == "merged" and pr.author == "integrator_bot" '
                "and not(pr.touches_security))"
            ),
        ),
        (
            "integrator_bot_security_merge",
            'not(pr.status == "merged" and pr.author == "integrator_bot" and pr.touches_security)',
        ),
        (
            "human_author_standard_merge",
            'not(pr.status == "merged" and pr.author == "human_1" and not(pr.touches_security))',
        ),
        (
            "human_author_security_merge",
            'not(pr.status == "merged" and pr.author == "human_1" and pr.touches_security)',
        ),
    ],
)
def test_review_quorum_policy_merge_witness_itf_replay(
    scenario_id: str,
    witness_invariant: str,
) -> None:
    trace = _run_quint_witness_itf(witness_invariant, seed=38)
    stats = replay_review_quorum_trace(trace.states)
    assert stats["promotions"] >= 1, f"[{scenario_id}] expected draft->ready promotion"
    assert stats["merges"] == 1, f"[{scenario_id}] expected ready->merged transition"


def test_review_quorum_policy_itf_replay_covers_rc_clear_and_demote() -> None:
    # Seed 22 hits both CHANGES_REQUESTED -> fixup -> APPROVED and convert_to_draft.
    trace = run_quint_itf(MODEL_FILE, max_samples=1, max_steps=60, seed=22)
    stats = replay_review_quorum_trace(trace.states)
    assert stats["rc_clears"] >= 1
    assert stats["demotions"] >= 1


def test_review_quorum_policy_itf_replay_fails_loudly_on_mutated_state() -> None:
    trace = _run_quint_witness_itf('pr.status != "merged"', seed=38)
    mutated = [copy.deepcopy(s) for s in trace.states]
    # Corrupt the pre-merge state with an unresolved review thread while the trace claims merge.
    for idx in range(len(mutated) - 1):
        if mutated[idx]["pr"]["status"] == "ready" and mutated[idx + 1]["pr"]["status"] == "merged":
            mutated[idx]["pr"]["open_threads"] = 1
            break
    with pytest.raises(AssertionError):
        replay_review_quorum_trace(tuple(mutated))
