"""Pure domain evaluator for declarative PR review quorum policies (#772, #665, #637).

Evaluates Draft-to-Ready and Ready-to-Merge policy transitions against a PR
snapshot using exact bipartite maximum matching (Kuhn's augmenting-path
algorithm) for disjoint quorum slots. Zero I/O; depends only on Python stdlib
and ``tau.contracts.system_model``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Literal

from tau.contracts.system_model import (
    MergeMethod,
    PrincipalSpec,
    QuorumRequirementSpec,
    ReadyToMergePolicySpec,
    ReviewGroupSpec,
    ReviewPolicySpec,
)

ReviewVerdict = Literal["APPROVED", "CHANGES_REQUESTED"]
PrLifecycleStatus = Literal["unopened", "draft", "ready", "merged"]
PolicyTransition = Literal["draft_to_ready", "ready_to_merge"]

_VALID_REVIEW_VERDICTS: frozenset[str] = frozenset({"APPROVED", "CHANGES_REQUESTED"})
_VALID_STACKED_MERGE_METHODS: frozenset[str] = frozenset({"merge", "rebase"})
_VALID_STANDALONE_MERGE_METHODS: frozenset[str] = frozenset({"merge", "squash", "rebase"})


@dataclass(frozen=True)
class PrincipalReview:
    """Single decisive PR review event attributed to a principal."""

    principal_id: str
    verdict: ReviewVerdict
    head_id: str
    seq: int


@dataclass(frozen=True)
class PrReviewSnapshot:
    """Immutable snapshot of PR state evaluated against a review quorum policy."""

    status: PrLifecycleStatus
    author: str
    head_id: str
    ci_green: bool
    open_threads: int
    unresolved_decisions: int
    reviews: tuple[PrincipalReview, ...] = ()
    changed_files: tuple[str, ...] = ()
    same_change_heads: frozenset[str] = frozenset()
    stacked: bool = False
    merge_method: MergeMethod | None = None
    head_order: Mapping[str, int] | None = None


@dataclass(frozen=True)
class QuorumSlotResult:
    """Evaluation outcome for a single declared quorum requirement."""

    stage: PolicyTransition
    group: str
    min_approvals: int
    active: bool
    allow_overlap: bool
    eligible_approvers: tuple[str, ...]
    assigned_approvers: tuple[str, ...]
    satisfied: bool
    reason: str


@dataclass(frozen=True)
class PolicyEvaluation:
    """Deterministic evaluation result for a Draft-to-Ready or Ready-to-Merge transition."""

    transition: PolicyTransition
    passed: bool
    slots: tuple[QuorumSlotResult, ...]
    errors: tuple[str, ...]


@dataclass(frozen=True)
class _SlotCandidate:
    stage: PolicyTransition
    quorum: QuorumRequirementSpec
    active: bool
    eligible_approvers: tuple[str, ...]


def _split_posix_path(raw: str) -> tuple[str, ...] | None:
    parts: list[str] = []
    for part in raw.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            return None
        parts.append(part)
    return tuple(parts)


def _advance_glob_segment(
    seg: str,
    *,
    is_last: bool,
    path_parts: tuple[str, ...],
    reachable: set[int],
) -> set[int]:
    if seg == "**":
        start = min(reachable) + (1 if is_last else 0)
        return set(range(start, len(path_parts) + 1))
    return {
        idx + 1 for idx in reachable if idx < len(path_parts) and fnmatchcase(path_parts[idx], seg)
    }


def glob_matches_path(pattern: str, path: str) -> bool:
    """Match a POSIX path against a glob pattern with recursive ``**`` support."""
    normalized_pattern = pattern.replace("\\", "/")
    pat_parts = _split_posix_path(normalized_pattern)
    path_parts = _split_posix_path(path)
    if not pat_parts or not path_parts:
        return False
    if normalized_pattern.endswith("/") and pat_parts[-1] != "**":
        pat_parts = (*pat_parts, "**")

    reachable: set[int] = {0}
    last_idx = len(pat_parts) - 1
    for idx, seg in enumerate(pat_parts):
        reachable = _advance_glob_segment(
            seg,
            is_last=idx == last_idx,
            path_parts=path_parts,
            reachable=reachable,
        )
        if not reachable:
            return False
    return len(path_parts) in reachable


def _is_quorum_active(quorum: QuorumRequirementSpec, changed_files: Sequence[str]) -> bool:
    if not quorum.path_globs:
        return True
    return any(
        glob_matches_path(pattern, path) for pattern in quorum.path_globs for path in changed_files
    )


def _is_strictly_later_head(
    earlier_head: str,
    later_head: str,
    head_order: Mapping[str, int] | None,
    *,
    current_head: str,
) -> bool:
    if head_order is None:
        return later_head == current_head and earlier_head != current_head
    earlier_rank = head_order.get(earlier_head)
    later_rank = head_order.get(later_head)
    if earlier_rank is None or later_rank is None:
        return False
    return later_rank > earlier_rank


def _resolve_reviewer_state(
    reviews: Sequence[PrincipalReview],
    head_order: Mapping[str, int] | None,
    *,
    current_head: str,
) -> tuple[PrincipalReview | None, bool]:
    """Compute a single reviewer's latest effective review and active RC flag.

    Ties on ``seq`` break fail-closed so ``CHANGES_REQUESTED`` wins over
    ``APPROVED``. All active ``CHANGES_REQUESTED`` heads are tracked so an
    older ``CHANGES_REQUESTED`` cannot downgrade a newer watermark; a later
    ``APPROVED`` clears them only if strictly later than every active RC head
    (#637).
    """
    ordered = sorted(
        reviews,
        key=lambda r: (r.seq, 1 if r.verdict == "CHANGES_REQUESTED" else 0, r.head_id),
    )
    active_rc_heads: set[str] = set()
    latest: PrincipalReview | None = None
    for rev in ordered:
        if rev.verdict == "CHANGES_REQUESTED":
            active_rc_heads.add(rev.head_id)
            latest = rev
        elif rev.verdict == "APPROVED" and all(
            _is_strictly_later_head(rc_head, rev.head_id, head_order, current_head=current_head)
            for rc_head in active_rc_heads
        ):
            active_rc_heads.clear()
            latest = rev
    return latest, bool(active_rc_heads)


def _summarize_reviews(
    snapshot: PrReviewSnapshot,
) -> tuple[dict[str, PrincipalReview], tuple[str, ...]]:
    by_principal: dict[str, list[PrincipalReview]] = {}
    for rev in snapshot.reviews:
        by_principal.setdefault(rev.principal_id, []).append(rev)

    approvals: dict[str, PrincipalReview] = {}
    active_rc: list[str] = []
    for principal_id in sorted(by_principal):
        latest, has_rc = _resolve_reviewer_state(
            by_principal[principal_id],
            snapshot.head_order,
            current_head=snapshot.head_id,
        )
        if has_rc:
            active_rc.append(principal_id)
        elif latest is not None and latest.verdict == "APPROVED":
            approvals[principal_id] = latest
    return approvals, tuple(active_rc)


def _validate_snapshot_reviews(reviews: Sequence[PrincipalReview]) -> list[str]:
    errors: list[str] = []
    for idx, rev in enumerate(reviews):
        if not rev.principal_id.strip() or not rev.head_id.strip():
            errors.append(f"snapshot review[{idx}] must have non-empty principal_id and head_id")
        if rev.verdict not in _VALID_REVIEW_VERDICTS:
            errors.append(
                f"snapshot review[{idx}] verdict {rev.verdict!r} "
                "must be 'APPROVED' or 'CHANGES_REQUESTED'"
            )
    return errors


def _validate_snapshot(snapshot: PrReviewSnapshot) -> list[str]:
    errors: list[str] = []
    if not snapshot.author.strip():
        errors.append("snapshot author must be non-empty")
    if not snapshot.head_id.strip():
        errors.append("snapshot head_id must be non-empty")
    if snapshot.open_threads < 0:
        errors.append("snapshot open_threads must be non-negative")
    if snapshot.unresolved_decisions < 0:
        errors.append("snapshot unresolved_decisions must be non-negative")
    errors.extend(_validate_snapshot_reviews(snapshot.reviews))
    return errors


def _validate_group_principals(
    group: ReviewGroupSpec,
    principals: Mapping[str, PrincipalSpec],
) -> list[str]:
    errors: list[str] = []
    for member in group.members:
        principal = principals.get(member)
        if principal is None:
            errors.append(f"unknown principal {member!r} in review group {group.id!r}")
            continue
        if principal.trust_boundary != group.trust_boundary:
            errors.append(
                f"principal {member!r} trust_boundary {principal.trust_boundary!r} "
                f"does not match review group {group.id!r} ({group.trust_boundary!r})"
            )
        if group.member_kind not in ("any", principal.kind):
            errors.append(
                f"principal {member!r} kind {principal.kind!r} "
                f"does not match review group {group.id!r} member_kind {group.member_kind!r}"
            )
    return errors


def _validate_quorum_globs(quorum: QuorumRequirementSpec) -> list[str]:
    return [
        f"quorum {quorum.group!r} path_globs[{idx}] must be non-empty"
        for idx, glob in enumerate(quorum.path_globs)
        if not glob.strip()
    ]


def _validate_single_quorum(
    quorum: QuorumRequirementSpec,
    policy: ReviewPolicySpec,
    review_groups: Mapping[str, ReviewGroupSpec],
    principals: Mapping[str, PrincipalSpec] | None,
) -> list[str]:
    errors: list[str] = []
    if quorum.min_approvals < 1:
        errors.append(f"quorum {quorum.group!r} min_approvals must be >= 1")
    if not quorum.exclude_author:
        errors.append(f"quorum {quorum.group!r} must enforce exclude_author=True")
    errors.extend(_validate_quorum_globs(quorum))
    group = review_groups.get(quorum.group)
    if group is None:
        errors.append(f"unknown review group {quorum.group!r}")
        return errors
    if group.trust_boundary != policy.trust_boundary:
        errors.append(
            f"review group {group.id!r} trust_boundary {group.trust_boundary!r} "
            f"does not match policy {policy.id!r} ({policy.trust_boundary!r})"
        )
    if not group.members:
        errors.append(f"review group {group.id!r} must declare at least one member")
    if principals is not None:
        errors.extend(_validate_group_principals(group, principals))
    return errors


def _validate_stage_quorums(
    stage: PolicyTransition,
    quorums: Sequence[QuorumRequirementSpec],
    policy: ReviewPolicySpec,
    review_groups: Mapping[str, ReviewGroupSpec],
    principals: Mapping[str, PrincipalSpec] | None,
) -> list[str]:
    if not quorums:
        return [f"{stage} policy must declare at least one quorum"]
    errors: list[str] = []
    seen_groups: set[str] = set()
    for quorum in quorums:
        if quorum.group in seen_groups:
            errors.append(f"duplicate review group {quorum.group!r} in {stage} policy")
        seen_groups.add(quorum.group)
        errors.extend(_validate_single_quorum(quorum, policy, review_groups, principals))
    return errors


def _validate_draft_policy(
    policy: ReviewPolicySpec,
    review_groups: Mapping[str, ReviewGroupSpec],
    principals: Mapping[str, PrincipalSpec] | None,
) -> list[str]:
    errors: list[str] = []
    d2r = policy.draft_to_ready
    if not d2r.require_ci_green:
        errors.append("draft_to_ready must require_ci_green=True")
    if not d2r.require_zero_unresolved_threads:
        errors.append("draft_to_ready must require_zero_unresolved_threads=True")
    if not d2r.require_zero_changes_requested:
        errors.append("draft_to_ready must require_zero_changes_requested=True")
    errors.extend(
        _validate_stage_quorums("draft_to_ready", d2r.quorums, policy, review_groups, principals)
    )
    return errors


def _has_unconditional_human_quorum(
    quorums: Sequence[QuorumRequirementSpec],
    review_groups: Mapping[str, ReviewGroupSpec],
) -> bool:
    for quorum in quorums:
        group = review_groups.get(quorum.group)
        if group is not None and group.member_kind == "human_sovereign" and not quorum.path_globs:
            return True
    return False


def _validate_merge_policy(
    policy: ReviewPolicySpec,
    review_groups: Mapping[str, ReviewGroupSpec],
    principals: Mapping[str, PrincipalSpec] | None,
) -> list[str]:
    errors = _validate_draft_policy(policy, review_groups, principals)
    r2m = policy.ready_to_merge
    if not r2m.require_draft_to_ready:
        errors.append("ready_to_merge must set require_draft_to_ready=True")
    if r2m.stacked_merge_method not in _VALID_STACKED_MERGE_METHODS:
        errors.append(
            f"ready_to_merge stacked_merge_method {r2m.stacked_merge_method!r} "
            "must be 'merge' or 'rebase'"
        )
    if r2m.standalone_merge_method not in _VALID_STANDALONE_MERGE_METHODS:
        errors.append(
            f"ready_to_merge standalone_merge_method {r2m.standalone_merge_method!r} "
            "must be 'merge', 'squash', or 'rebase'"
        )
    errors.extend(
        _validate_stage_quorums("ready_to_merge", r2m.quorums, policy, review_groups, principals)
    )
    if not _has_unconditional_human_quorum(r2m.quorums, review_groups):
        errors.append(
            "ready_to_merge must include at least one unconditional human_sovereign quorum"
        )
    return errors


def _eligible_approvers_for_group(
    group: ReviewGroupSpec,
    snapshot: PrReviewSnapshot,
    approvals: Mapping[str, PrincipalReview],
) -> tuple[str, ...]:
    accepted_heads = snapshot.same_change_heads | {snapshot.head_id}
    eligible = [
        member
        for member in frozenset(group.members)
        if member != snapshot.author
        and (rev := approvals.get(member)) is not None
        and rev.head_id in accepted_heads
    ]
    return tuple(sorted(eligible))


def _try_augment(
    left_idx: int,
    slot_adj: Sequence[tuple[str, ...]],
    match_right: dict[str, int],
    visited: set[str],
) -> bool:
    for candidate in slot_adj[left_idx]:
        if candidate in visited:
            continue
        visited.add(candidate)
        prev_left = match_right.get(candidate)
        if prev_left is None or _try_augment(prev_left, slot_adj, match_right, visited):
            match_right[candidate] = left_idx
            return True
    return False


def _solve_disjoint_matching(
    disjoint_candidates: Sequence[tuple[int, _SlotCandidate]],
) -> dict[int, tuple[str, ...]]:
    """Run deterministic Kuhn's maximum bipartite matching across disjoint slots."""
    slot_owner: list[int] = []
    slot_adj: list[tuple[str, ...]] = []
    for cand_idx, cand in disjoint_candidates:
        for _ in range(cand.quorum.min_approvals):
            slot_owner.append(cand_idx)
            slot_adj.append(cand.eligible_approvers)

    match_right: dict[str, int] = {}
    for left_idx in range(len(slot_adj)):
        _try_augment(left_idx, slot_adj, match_right, set())

    assigned_lists: dict[int, list[str]] = {cand_idx: [] for cand_idx, _ in disjoint_candidates}
    for approver, left_idx in match_right.items():
        assigned_lists[slot_owner[left_idx]].append(approver)
    return {cand_idx: tuple(sorted(members)) for cand_idx, members in assigned_lists.items()}


def _build_slot_result(
    cand: _SlotCandidate,
    assigned: tuple[str, ...],
) -> QuorumSlotResult:
    q = cand.quorum
    if not cand.active:
        return QuorumSlotResult(
            stage=cand.stage,
            group=q.group,
            min_approvals=q.min_approvals,
            active=False,
            allow_overlap=q.allow_overlap,
            eligible_approvers=(),
            assigned_approvers=(),
            satisfied=True,
            reason="inactive (no changed files matched path_globs)",
        )
    satisfied = len(assigned) == q.min_approvals
    if satisfied:
        reason = f"satisfied ({len(assigned)}/{q.min_approvals})"
    elif len(cand.eligible_approvers) < q.min_approvals:
        reason = (
            f"requires {q.min_approvals} approval(s) from {q.group}, "
            f"found {len(cand.eligible_approvers)} eligible"
        )
    else:
        reason = (
            f"disjoint quorum conflict for {q.group}: "
            f"assigned {len(assigned)}/{q.min_approvals} "
            f"(eligible={len(cand.eligible_approvers)})"
        )
    return QuorumSlotResult(
        stage=cand.stage,
        group=q.group,
        min_approvals=q.min_approvals,
        active=True,
        allow_overlap=q.allow_overlap,
        eligible_approvers=cand.eligible_approvers,
        assigned_approvers=assigned,
        satisfied=satisfied,
        reason=reason,
    )


def _evaluate_slot_candidates(
    candidates: Sequence[_SlotCandidate],
) -> tuple[tuple[QuorumSlotResult, ...], list[str]]:
    disjoint_indexed = [
        (idx, cand)
        for idx, cand in enumerate(candidates)
        if cand.active and not cand.quorum.allow_overlap
    ]
    disjoint_assignments = _solve_disjoint_matching(disjoint_indexed)

    results: list[QuorumSlotResult] = []
    errors: list[str] = []
    for idx, cand in enumerate(candidates):
        if not cand.active:
            assigned: tuple[str, ...] = ()
        elif cand.quorum.allow_overlap:
            assigned = cand.eligible_approvers[: cand.quorum.min_approvals]
        else:
            assigned = disjoint_assignments[idx]
        slot_result = _build_slot_result(cand, assigned)
        results.append(slot_result)
        if not slot_result.satisfied:
            errors.append(slot_result.reason)
    return tuple(results), errors


def _build_candidates(
    stage: PolicyTransition,
    quorums: Sequence[QuorumRequirementSpec],
    review_groups: Mapping[str, ReviewGroupSpec],
    snapshot: PrReviewSnapshot,
    approvals: Mapping[str, PrincipalReview],
) -> list[_SlotCandidate]:
    candidates: list[_SlotCandidate] = []
    for quorum in quorums:
        active = _is_quorum_active(quorum, snapshot.changed_files)
        eligible = (
            _eligible_approvers_for_group(review_groups[quorum.group], snapshot, approvals)
            if active
            else ()
        )
        candidates.append(
            _SlotCandidate(
                stage=stage,
                quorum=quorum,
                active=active,
                eligible_approvers=eligible,
            )
        )
    return candidates


def _check_structural_gates(
    policy: ReviewPolicySpec,
    snapshot: PrReviewSnapshot,
    active_rc: tuple[str, ...],
) -> list[str]:
    errors: list[str] = []
    if not snapshot.ci_green:
        errors.append("CI must be green on current head")
    if snapshot.open_threads > 0:
        errors.append(f"{snapshot.open_threads} unresolved review thread(s)")
    if (
        policy.draft_to_ready.require_zero_unresolved_decisions
        and snapshot.unresolved_decisions > 0
    ):
        errors.append(f"{snapshot.unresolved_decisions} unresolved decision(s)")
    if active_rc:
        errors.append(f"active CHANGES_REQUESTED from: {', '.join(active_rc)}")
    return errors


def _check_merge_method(
    ready_to_merge: ReadyToMergePolicySpec,
    snapshot: PrReviewSnapshot,
) -> list[str]:
    if snapshot.merge_method is None:
        return []
    expected: MergeMethod = (
        ready_to_merge.stacked_merge_method
        if snapshot.stacked
        else ready_to_merge.standalone_merge_method
    )
    if snapshot.merge_method != expected:
        kind = "stacked" if snapshot.stacked else "standalone"
        return [
            f"merge_method {snapshot.merge_method!r} rejected for {kind} PR (expected {expected!r})"
        ]
    return []


def evaluate_draft_to_ready(
    policy: ReviewPolicySpec,
    review_groups: Mapping[str, ReviewGroupSpec],
    snapshot: PrReviewSnapshot,
    *,
    principals: Mapping[str, PrincipalSpec] | None = None,
) -> PolicyEvaluation:
    """Evaluate whether a PR snapshot satisfies the Draft-to-Ready policy."""
    validation_errors = _validate_snapshot(snapshot) + _validate_draft_policy(
        policy, review_groups, principals
    )
    if validation_errors:
        return PolicyEvaluation(
            transition="draft_to_ready",
            passed=False,
            slots=(),
            errors=tuple(validation_errors),
        )

    errors: list[str] = []
    if snapshot.status not in ("draft", "ready"):
        errors.append(f"PR status {snapshot.status!r} cannot satisfy draft_to_ready")

    approvals, active_rc = _summarize_reviews(snapshot)
    errors.extend(_check_structural_gates(policy, snapshot, active_rc))

    candidates = _build_candidates(
        "draft_to_ready", policy.draft_to_ready.quorums, review_groups, snapshot, approvals
    )
    slots, slot_errors = _evaluate_slot_candidates(candidates)
    errors.extend(slot_errors)
    return PolicyEvaluation(
        transition="draft_to_ready",
        passed=not errors,
        slots=slots,
        errors=tuple(errors),
    )


def evaluate_ready_to_merge(
    policy: ReviewPolicySpec,
    review_groups: Mapping[str, ReviewGroupSpec],
    snapshot: PrReviewSnapshot,
    *,
    principals: Mapping[str, PrincipalSpec] | None = None,
) -> PolicyEvaluation:
    """Evaluate whether a PR snapshot satisfies the Ready-to-Merge policy."""
    validation_errors = _validate_snapshot(snapshot) + _validate_merge_policy(
        policy, review_groups, principals
    )
    if validation_errors:
        return PolicyEvaluation(
            transition="ready_to_merge",
            passed=False,
            slots=(),
            errors=tuple(validation_errors),
        )

    errors: list[str] = []
    if snapshot.status != "ready":
        errors.append(f"PR status {snapshot.status!r} must be 'ready' before merge")

    approvals, active_rc = _summarize_reviews(snapshot)
    errors.extend(_check_structural_gates(policy, snapshot, active_rc))
    errors.extend(_check_merge_method(policy.ready_to_merge, snapshot))

    candidates = _build_candidates(
        "draft_to_ready", policy.draft_to_ready.quorums, review_groups, snapshot, approvals
    ) + _build_candidates(
        "ready_to_merge", policy.ready_to_merge.quorums, review_groups, snapshot, approvals
    )
    slots, slot_errors = _evaluate_slot_candidates(candidates)
    errors.extend(slot_errors)
    return PolicyEvaluation(
        transition="ready_to_merge",
        passed=not errors,
        slots=slots,
        errors=tuple(errors),
    )


def _format_slot_line(slot: QuorumSlotResult) -> str:
    if not slot.active:
        return f"- [SKIP] `{slot.stage}` / `{slot.group}`: inactive"
    badge = "PASS" if slot.satisfied else "FAIL"
    principals_str = (
        ", ".join(f"`{p}`" for p in slot.assigned_approvers) if slot.assigned_approvers else "none"
    )
    base = (
        f"- [{badge}] `{slot.stage}` / `{slot.group}`: "
        f"{len(slot.assigned_approvers)}/{slot.min_approvals} ({principals_str})"
    )
    if slot.satisfied:
        return base
    return f"{base} — {slot.reason}"


def render_policy_summary(evaluation: PolicyEvaluation) -> str:
    """Render a deterministic Markdown summary for Check Runs and CLI diagnostics."""
    verdict = "PASS" if evaluation.passed else "FAIL"
    lines: list[str] = [f"### Review Policy: `{evaluation.transition}` — {verdict}"]
    if evaluation.slots:
        lines.append("")
        lines.extend(_format_slot_line(slot) for slot in evaluation.slots)
    if evaluation.errors:
        lines.append("")
        lines.append("**Blocking errors:**")
        lines.extend(f"- {err}" for err in evaluation.errors)
    return "\n".join(lines)
