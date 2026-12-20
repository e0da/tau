"""Pure domain model for PR provenance snapshots and flow bottleneck analysis (Model 0020)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from statistics import median
from typing import Any, Literal, cast

ReviewKind = Literal["REQUEST_CHANGES", "APPROVE", "COMMENTED"]
VALID_REVIEW_KINDS: frozenset[str] = frozenset({"REQUEST_CHANGES", "APPROVE", "COMMENTED"})

COMPUTE_MODALITIES: frozenset[str] = frozenset(
    {
        "deterministic",
        "formal",
        "stochastic",
        "perceptual_s1",
        "generative_s2",
        "specialized_api",
        "human",
    }
)

FLOW_STAGE_NAMES: tuple[str, ...] = (
    "open -> first_green",
    "first_green -> first_review",
    "first_review -> approval",
    "approval -> merge",
)


class PrProvenanceError(ValueError):
    """Raised when a PR provenance invariant from Model 0020 is violated."""


@dataclass(frozen=True, slots=True)
class PrCheckRun:
    """Single CI check outcome observed on a PR head."""

    head: str
    name: str
    passed: bool
    completed_at: str | None = None


@dataclass(frozen=True, slots=True)
class PrReviewRecord:
    """Ordered review record anchored to a PR head."""

    head: str
    kind: ReviewKind
    seq: int
    submitted_at: str | None = None
    author: str = ""


@dataclass(frozen=True, slots=True)
class PrFixClaim:
    """Claim that a later head addresses an issue on an earlier target head."""

    target_head: str
    claim_head: str
    created_at: str | None = None


@dataclass(frozen=True, slots=True)
class PrTimelineEvent:
    """Chronological event in a PR provenance timeline."""

    event_type: str
    head: str
    timestamp: str | None = None
    detail: str = ""


@dataclass(frozen=True, slots=True)
class PrSnapshot:
    """Immutable off-repo provenance snapshot of a pull request."""

    repo: str
    pr_number: int
    heads: tuple[str, ...]
    checks: tuple[PrCheckRun, ...]
    reviews: tuple[PrReviewRecord, ...]
    fix_claims: tuple[PrFixClaim, ...]
    retained_heads: frozenset[str]
    reviewed_heads: frozenset[str]
    failed_check_names: frozenset[str]
    merged: bool
    captured_at: str
    timeline: tuple[PrTimelineEvent, ...] = ()
    opened_at: str | None = None
    merged_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize snapshot to a JSON-compatible dictionary."""
        return {
            "repo": self.repo,
            "pr_number": self.pr_number,
            "heads": list(self.heads),
            "checks": [
                {
                    "head": c.head,
                    "name": c.name,
                    "passed": c.passed,
                    "completed_at": c.completed_at,
                }
                for c in self.checks
            ],
            "reviews": [
                {
                    "head": r.head,
                    "kind": r.kind,
                    "seq": r.seq,
                    "submitted_at": r.submitted_at,
                    "author": r.author,
                }
                for r in self.reviews
            ],
            "fix_claims": [
                {
                    "target_head": fc.target_head,
                    "claim_head": fc.claim_head,
                    "created_at": fc.created_at,
                }
                for fc in self.fix_claims
            ],
            "retained_heads": sorted(self.retained_heads),
            "reviewed_heads": sorted(self.reviewed_heads),
            "failed_check_names": sorted(self.failed_check_names),
            "merged": self.merged,
            "captured_at": self.captured_at,
            "opened_at": self.opened_at,
            "merged_at": self.merged_at,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> PrSnapshot:
        """Deserialize and validate a snapshot from a JSON dictionary."""
        try:
            checks = tuple(
                PrCheckRun(
                    head=str(item["head"]),
                    name=str(item["name"]),
                    passed=bool(item["passed"]),
                    completed_at=item.get("completed_at"),
                )
                for item in raw.get("checks", ())
            )
            reviews = tuple(
                PrReviewRecord(
                    head=str(item["head"]),
                    kind=item["kind"],
                    seq=int(item["seq"]),
                    submitted_at=item.get("submitted_at"),
                    author=str(item.get("author", "")),
                )
                for item in raw.get("reviews", ())
            )
            fix_claims = tuple(
                PrFixClaim(
                    target_head=str(item["target_head"]),
                    claim_head=str(item["claim_head"]),
                    created_at=item.get("created_at"),
                )
                for item in raw.get("fix_claims", ())
            )
            repo = str(raw["repo"])
            pr_number = int(raw["pr_number"])
            heads = [str(h) for h in raw["heads"]]
            retained_heads = [str(h) for h in raw.get("retained_heads", ())]
            merged = bool(raw["merged"])
            captured_at = str(raw["captured_at"])
            opened_at = raw.get("opened_at")
            merged_at = raw.get("merged_at")
        except (KeyError, TypeError, AttributeError, ValueError) as err:
            raise PrProvenanceError(f"Malformed PR snapshot payload: {err}") from err
        return build_pr_snapshot(
            repo=repo,
            pr_number=pr_number,
            heads=heads,
            checks=checks,
            reviews=reviews,
            fix_claims=fix_claims,
            retained_heads=retained_heads,
            merged=merged,
            captured_at=captured_at,
            opened_at=opened_at,
            merged_at=merged_at,
        )


@dataclass(frozen=True, slots=True)
class PrFlowStageMetrics:
    """Aggregated wait-time metrics for a single PR flow stage."""

    stage: str
    sample_count: int
    median_seconds: float
    mean_seconds: float


@dataclass(frozen=True, slots=True)
class FlowReport:
    """Decomposed lead-time, Goldratt bottleneck, and rework summary across PRs."""

    snapshot_count: int
    stages: tuple[PrFlowStageMetrics, ...]
    bottleneck_stage: str | None
    total_rework_rounds: int
    rework_rate: float


def validate_modality_shift(
    kind: str,
    failed_modality: str | None,
    target_modality: str | None,
) -> tuple[str, str] | None:
    """Validate optional modality-shift flags for `miss` issues against `#ComputeModality`."""
    if failed_modality is None and target_modality is None:
        return None
    if kind != "miss":
        raise ValueError(
            "Modality shift flags (--failed-modality, --target-modality) "
            f"are only valid for --kind miss, got --kind {kind!r}."
        )
    if failed_modality is None or target_modality is None:
        raise ValueError("Both --failed-modality and --target-modality must be provided together.")
    for label, value in (
        ("--failed-modality", failed_modality),
        ("--target-modality", target_modality),
    ):
        if value not in COMPUTE_MODALITIES:
            allowed = ", ".join(sorted(COMPUTE_MODALITIES))
            raise ValueError(f"Invalid {label} {value!r}; expected one of: {allowed}.")
    return (failed_modality, target_modality)


def _index_heads(heads: Sequence[str]) -> dict[str, int]:
    if not heads:
        raise PrProvenanceError("PR snapshot requires at least one head")
    head_order: dict[str, int] = {}
    for idx, head in enumerate(heads):
        if head in head_order:
            raise PrProvenanceError(f"Duplicate head in provenance history: {head!r}")
        head_order[head] = idx
    return head_order


def _validate_review_entry(
    review: PrReviewRecord,
    head_order: Mapping[str, int],
    seen_seqs: set[int],
) -> None:
    if review.kind not in VALID_REVIEW_KINDS:
        raise PrProvenanceError(
            f"Invalid review kind {review.kind!r}; expected one of {sorted(VALID_REVIEW_KINDS)}"
        )
    if review.seq <= 0:
        raise PrProvenanceError(f"Review seq must be > 0, got {review.seq}")
    if review.seq in seen_seqs:
        raise PrProvenanceError(f"Duplicate review seq={review.seq}")
    seen_seqs.add(review.seq)
    if review.head not in head_order:
        raise PrProvenanceError(f"Review seq={review.seq} references unknown head {review.head!r}")


def _validate_reviews(
    head_order: Mapping[str, int],
    reviews: Sequence[PrReviewRecord],
) -> None:
    seen_seqs: set[int] = set()
    for review in reviews:
        _validate_review_entry(review, head_order, seen_seqs)

    approves = [r for r in reviews if r.kind == "APPROVE"]
    request_changes = [r for r in reviews if r.kind == "REQUEST_CHANGES"]
    for app in approves:
        for rc in request_changes:
            if app.seq > rc.seq and head_order[app.head] <= head_order[rc.head]:
                raise PrProvenanceError(
                    "inv_approve_after_request_changes violated: "
                    f"APPROVE seq={app.seq} on head {app.head!r} is not strictly after "
                    f"REQUEST_CHANGES seq={rc.seq} on head {rc.head!r}"
                )


def _validate_fix_claims(
    head_order: Mapping[str, int],
    fix_claims: Sequence[PrFixClaim],
) -> None:
    for claim in fix_claims:
        if claim.target_head not in head_order or claim.claim_head not in head_order:
            raise PrProvenanceError(
                f"Fix claim ({claim.target_head!r} -> {claim.claim_head!r}) references unknown head"
            )
        if head_order[claim.claim_head] <= head_order[claim.target_head]:
            raise PrProvenanceError(
                "inv_fix_claim_cites_later_head violated: "
                f"claim_head {claim.claim_head!r} is not strictly after "
                f"target_head {claim.target_head!r}"
            )


def _validate_merge_invariants(
    *,
    reviewed_heads: frozenset[str],
    failed_check_names: frozenset[str],
    retained_heads: frozenset[str],
    snapshot_taken: bool,
    snapshot_heads: frozenset[str],
    snapshot_failed_checks: frozenset[str],
) -> None:
    if not reviewed_heads.issubset(retained_heads):
        missing = sorted(reviewed_heads - retained_heads)
        raise PrProvenanceError(
            f"inv_reviewed_heads_retained violated: unretained reviewed heads {missing}"
        )
    if (
        not snapshot_taken
        or not reviewed_heads.issubset(snapshot_heads)
        or not failed_check_names.issubset(snapshot_failed_checks)
    ):
        raise PrProvenanceError(
            "inv_snapshot_complete_at_merge violated: snapshot is missing or incomplete"
        )


def validate_provenance_invariants(  # noqa: PLR0913
    *,
    heads: Sequence[str],
    checks: Sequence[PrCheckRun],
    reviews: Sequence[PrReviewRecord],
    fix_claims: Sequence[PrFixClaim],
    retained_heads: Iterable[str],
    merged: bool,
    snapshot_taken: bool,
    snapshot_heads: Iterable[str],
    snapshot_failed_checks: Iterable[str],
) -> tuple[frozenset[str], frozenset[str]]:
    """Validate all four Model 0020 invariants and return (reviewed_heads, failed_checks)."""
    head_order = _index_heads(heads)
    for check in checks:
        if check.head not in head_order:
            raise PrProvenanceError(f"Check {check.name!r} references unknown head {check.head!r}")
    _validate_reviews(head_order, reviews)
    _validate_fix_claims(head_order, fix_claims)

    reviewed_heads = frozenset(r.head for r in reviews)
    failed_check_names = frozenset(c.name for c in checks if not c.passed)
    if merged:
        _validate_merge_invariants(
            reviewed_heads=reviewed_heads,
            failed_check_names=failed_check_names,
            retained_heads=frozenset(retained_heads),
            snapshot_taken=snapshot_taken,
            snapshot_heads=frozenset(snapshot_heads),
            snapshot_failed_checks=frozenset(snapshot_failed_checks),
        )

    return reviewed_heads, failed_check_names


def _build_timeline(
    heads: Sequence[str],
    checks: Sequence[PrCheckRun],
    reviews: Sequence[PrReviewRecord],
    fix_claims: Sequence[PrFixClaim],
) -> tuple[PrTimelineEvent, ...]:
    events: list[PrTimelineEvent] = [
        PrTimelineEvent(event_type="head_pushed", head=h, detail=f"head #{i + 1}")
        for i, h in enumerate(heads)
    ]
    for c in checks:
        status = "passed" if c.passed else "failed"
        events.append(
            PrTimelineEvent(
                event_type="check_run",
                head=c.head,
                timestamp=c.completed_at,
                detail=f"{c.name}: {status}",
            )
        )
    for r in sorted(reviews, key=lambda rec: rec.seq):
        who = f" by {r.author}" if r.author else ""
        events.append(
            PrTimelineEvent(
                event_type="review",
                head=r.head,
                timestamp=r.submitted_at,
                detail=f"{r.kind} (seq={r.seq}){who}",
            )
        )
    for fc in fix_claims:
        events.append(
            PrTimelineEvent(
                event_type="fix_claim",
                head=fc.claim_head,
                timestamp=fc.created_at,
                detail=f"fixes {fc.target_head}",
            )
        )
    return tuple(events)


def build_pr_snapshot(  # noqa: PLR0913, PLR0917
    repo: str,
    pr_number: int,
    heads: Sequence[str],
    checks: Sequence[PrCheckRun],
    reviews: Sequence[PrReviewRecord],
    fix_claims: Sequence[PrFixClaim],
    retained_heads: Iterable[str],
    *,
    merged: bool,
    captured_at: str,
    opened_at: str | None = None,
    merged_at: str | None = None,
) -> PrSnapshot:
    """Validate Model 0020 invariants and build an immutable PR provenance snapshot."""
    reviewed_heads = frozenset(r.head for r in reviews)
    failed_check_names = frozenset(c.name for c in checks if not c.passed)
    snapshot_taken = bool(captured_at)

    validated_reviewed, validated_failed = validate_provenance_invariants(
        heads=heads,
        checks=checks,
        reviews=reviews,
        fix_claims=fix_claims,
        retained_heads=retained_heads,
        merged=merged,
        snapshot_taken=snapshot_taken,
        snapshot_heads=reviewed_heads if snapshot_taken else (),
        snapshot_failed_checks=failed_check_names if snapshot_taken else (),
    )

    heads_tuple = tuple(heads)
    checks_tuple = tuple(checks)
    reviews_tuple = tuple(reviews)
    claims_tuple = tuple(fix_claims)

    return PrSnapshot(
        repo=repo,
        pr_number=pr_number,
        heads=heads_tuple,
        checks=checks_tuple,
        reviews=reviews_tuple,
        fix_claims=claims_tuple,
        retained_heads=frozenset(retained_heads),
        reviewed_heads=validated_reviewed,
        failed_check_names=validated_failed,
        merged=merged,
        captured_at=captured_at,
        timeline=_build_timeline(heads_tuple, checks_tuple, reviews_tuple, claims_tuple),
        opened_at=opened_at,
        merged_at=merged_at,
    )


_GITHUB_REVIEW_STATE_MAP: dict[str, ReviewKind] = {
    "CHANGES_REQUESTED": "REQUEST_CHANGES",
    "APPROVED": "APPROVE",
    "COMMENTED": "COMMENTED",
}
_FIX_KEYWORD_RE = re.compile(r"\b(?:fix|fixed|fixes|fixup|addressed)\b", re.IGNORECASE)
_HEX_SHA_RE = re.compile(r"\b[0-9a-f]{7,40}\b", re.IGNORECASE)


def _extract_github_reviews(
    reviews: Sequence[Mapping[str, Any]],
) -> tuple[PrReviewRecord, ...]:
    mapped: list[tuple[bool, str, int, str, ReviewKind, str | None, str]] = []
    for idx, item in enumerate(reviews):
        state = str(item.get("state") or "").upper()
        kind = _GITHUB_REVIEW_STATE_MAP.get(state)
        commit_id = str(item.get("commit_id") or "")
        if kind is None or not commit_id:
            continue
        submitted_raw = item.get("submitted_at")
        submitted_at = str(submitted_raw) if submitted_raw else None
        user = item.get("user")
        author = (
            str(cast(Mapping[str, Any], user).get("login") or "")
            if isinstance(user, Mapping)
            else ""
        )
        mapped.append(
            (submitted_at is None, submitted_at or "", idx, commit_id, kind, submitted_at, author)
        )
    mapped.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
    return tuple(
        PrReviewRecord(
            head=commit_id,
            kind=kind,
            seq=seq,
            submitted_at=submitted_at,
            author=author,
        )
        for seq, (
            _missing_ts,
            _sort_ts,
            _idx,
            commit_id,
            kind,
            submitted_at,
            author,
        ) in enumerate(mapped, start=1)
    )


def _extract_github_heads(
    pr: Mapping[str, Any],
    commits: Sequence[Mapping[str, Any]],
    reviews: Sequence[PrReviewRecord],
) -> tuple[tuple[str, ...], frozenset[str]]:
    current_heads: list[str] = []
    seen_current: set[str] = set()
    for commit in commits:
        sha = str(commit.get("sha") or "")
        if sha and sha not in seen_current:
            seen_current.add(sha)
            current_heads.append(sha)
    head_obj = pr.get("head")
    head_sha = (
        str(cast(Mapping[str, Any], head_obj).get("sha") or "")
        if isinstance(head_obj, Mapping)
        else ""
    )
    if head_sha and head_sha not in seen_current:
        current_heads.append(head_sha)
        seen_current.add(head_sha)

    unretained_reviewed: list[str] = []
    seen_unretained: set[str] = set()
    for review in reviews:
        if review.head not in seen_current and review.head not in seen_unretained:
            seen_unretained.add(review.head)
            unretained_reviewed.append(review.head)

    ordered_heads = tuple([*unretained_reviewed, *current_heads])
    return ordered_heads, frozenset(current_heads)


def _extract_github_check_runs(
    check_runs: Sequence[Mapping[str, Any]],
    known_heads: frozenset[str],
) -> tuple[PrCheckRun, ...]:
    extracted: list[PrCheckRun] = []
    non_outcome = frozenset({"skipped", "neutral", "stale"})
    for run in check_runs:
        conclusion = run.get("conclusion")
        if not conclusion:
            continue
        conclusion_norm = str(conclusion).lower()
        if conclusion_norm in non_outcome:
            continue
        head = str(run.get("head_sha") or "")
        name = str(run.get("name") or "")
        if not head or head not in known_heads or not name:
            continue
        completed_raw = run.get("completed_at")
        completed_at = str(completed_raw) if completed_raw else None
        extracted.append(
            PrCheckRun(
                head=head,
                name=name,
                passed=conclusion_norm == "success",
                completed_at=completed_at,
            )
        )
    return tuple(extracted)


def _resolve_sha_in_heads(token: str, heads: Sequence[str]) -> str | None:
    lowered = token.lower()
    matches = [h for h in heads if h.lower() == lowered or h.lower().startswith(lowered)]
    return matches[0] if len(matches) == 1 else None


_MIN_HEADS_FOR_FIX_CLAIM = 2


def _fix_claim_pair_from_comment(
    body: str,
    heads: Sequence[str],
    head_order: Mapping[str, int],
    reviewed_heads: Sequence[str],
) -> tuple[str, str] | None:
    if not body or not _FIX_KEYWORD_RE.search(body):
        return None
    matched: list[str] = []
    for token in _HEX_SHA_RE.findall(body):
        resolved = _resolve_sha_in_heads(token, heads)
        if resolved is not None and resolved not in matched:
            matched.append(resolved)
    if not matched:
        return None
    if len(matched) >= _MIN_HEADS_FOR_FIX_CLAIM:
        ordered = sorted(matched, key=lambda h: head_order[h])
        return (ordered[0], ordered[-1])
    claim_head = matched[0]
    earlier_reviewed = [h for h in reviewed_heads if head_order[h] < head_order[claim_head]]
    return (earlier_reviewed[-1], claim_head) if earlier_reviewed else None


def _extract_github_fix_claims(
    comments: Sequence[Mapping[str, Any]],
    heads: Sequence[str],
    reviews: Sequence[PrReviewRecord],
) -> tuple[PrFixClaim, ...]:
    if len(heads) < _MIN_HEADS_FOR_FIX_CLAIM or not comments:
        return ()
    head_order = {h: i for i, h in enumerate(heads)}
    reviewed_heads = [r.head for r in reviews]
    claims: list[PrFixClaim] = []
    seen_pairs: set[tuple[str, str]] = set()
    for comment in comments:
        pair = _fix_claim_pair_from_comment(
            str(comment.get("body") or ""), heads, head_order, reviewed_heads
        )
        if pair is None or pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        created_raw = comment.get("created_at")
        created_at = str(created_raw) if created_raw else None
        claims.append(PrFixClaim(target_head=pair[0], claim_head=pair[1], created_at=created_at))
    return tuple(claims)


def snapshot_from_github_payload(  # noqa: PLR0913
    *,
    repo: str,
    pr: Mapping[str, Any],
    reviews: Sequence[Mapping[str, Any]],
    check_runs: Sequence[Mapping[str, Any]],
    commits: Sequence[Mapping[str, Any]] = (),
    comments: Sequence[Mapping[str, Any]] = (),
    captured_at: str | None = None,
) -> PrSnapshot:
    """Normalize raw GitHub REST API payloads into a validated PrSnapshot (pure, deterministic)."""
    try:
        pr_number = int(pr["number"])
        merged = bool(pr.get("merged") or pr.get("merged_at"))
        opened_raw = pr.get("created_at")
        opened_at = str(opened_raw) if opened_raw else None
        merged_raw = pr.get("merged_at")
        merged_at = str(merged_raw) if merged_raw else None
        effective_captured_at = (
            str(captured_at)
            if captured_at is not None
            else str(pr.get("updated_at") or pr.get("merged_at") or pr.get("created_at") or "")
        )
        normalized_reviews = _extract_github_reviews(reviews)
        heads, retained_heads = _extract_github_heads(pr, commits, normalized_reviews)
        normalized_checks = _extract_github_check_runs(check_runs, frozenset(heads))
        fix_claims = _extract_github_fix_claims(comments, heads, normalized_reviews)
    except (KeyError, TypeError, AttributeError, ValueError) as err:
        raise PrProvenanceError(f"Malformed GitHub PR payload: {err}") from err

    return build_pr_snapshot(
        repo=repo,
        pr_number=pr_number,
        heads=heads,
        checks=normalized_checks,
        reviews=normalized_reviews,
        fix_claims=fix_claims,
        retained_heads=retained_heads,
        merged=merged,
        captured_at=effective_captured_at,
        opened_at=opened_at,
        merged_at=merged_at,
    )


def _collect_data_gaps(snapshot: PrSnapshot) -> list[str]:
    gaps: list[str] = []
    if not snapshot.captured_at:
        gaps.append("Missing snapshot `captured_at` timestamp.")
    if snapshot.opened_at is None:
        gaps.append("Missing PR `opened_at` timestamp.")
    if snapshot.merged and snapshot.merged_at is None:
        gaps.append("Merged PR is missing `merged_at` timestamp.")
    if not snapshot.checks:
        gaps.append("No CI check runs recorded.")
    elif any(c.completed_at is None for c in snapshot.checks):
        gaps.append("One or more check runs are missing `completed_at` timestamps.")
    if snapshot.reviews and any(r.submitted_at is None for r in snapshot.reviews):
        gaps.append("One or more reviews are missing `submitted_at` timestamps.")
    unretained = sorted(snapshot.reviewed_heads - snapshot.retained_heads)
    if unretained:
        gaps.append(
            f"Unretained reviewed heads at GC risk: {', '.join(f'`{h}`' for h in unretained)}."
        )
    return gaps


def _render_per_head_checks(snapshot: PrSnapshot) -> list[str]:
    if not snapshot.checks:
        return []
    lines = ["", "### Per-Head Checks", ""]
    checks_by_head: dict[str, list[PrCheckRun]] = {}
    for check in snapshot.checks:
        checks_by_head.setdefault(check.head, []).append(check)
    for head in snapshot.heads:
        head_checks = checks_by_head.get(head, [])
        if not head_checks:
            lines.append(f"- `{head}`: none")
            continue
        parts = [f"{c.name} ({'passed' if c.passed else 'failed'})" for c in head_checks]
        lines.append(f"- `{head}`: {', '.join(parts)}")
    return lines


def _format_review_line(review: PrReviewRecord, *, tip_head: str, last_rc_seq: int) -> str:
    author_part = f" ({review.author})" if review.author else ""
    is_stale = review.head != tip_head or (
        review.kind != "REQUEST_CHANGES" and review.seq < last_rc_seq
    )
    stale_tag = " [stale/superseded]" if is_stale else ""
    return f"  - `#{review.seq}` **{review.kind}** on `{review.head}`{author_part}{stale_tag}"


def _render_review_rounds(snapshot: PrSnapshot) -> list[str]:
    sorted_reviews = sorted(snapshot.reviews, key=lambda r: r.seq)
    if not sorted_reviews:
        return []
    tip_head = snapshot.heads[-1]
    rc_seqs = [r.seq for r in sorted_reviews if r.kind == "REQUEST_CHANGES"]
    last_rc_seq = max(rc_seqs) if rc_seqs else 0
    reviews_by_head: dict[str, list[PrReviewRecord]] = {}
    for review in sorted_reviews:
        reviews_by_head.setdefault(review.head, []).append(review)
    claims_by_target: dict[str, list[PrFixClaim]] = {}
    for claim in snapshot.fix_claims:
        claims_by_target.setdefault(claim.target_head, []).append(claim)

    lines = ["", "### Review Rounds", ""]
    for idx, head in enumerate(snapshot.heads, start=1):
        head_reviews = reviews_by_head.get(head, [])
        head_claims = claims_by_target.get(head, [])
        if not head_reviews and not head_claims:
            continue
        lines.append(f"- **Round {idx} (`{head}`):**")
        lines.extend(
            _format_review_line(r, tip_head=tip_head, last_rc_seq=last_rc_seq) for r in head_reviews
        )
        lines.extend(
            f"  - Fix claim: `{c.claim_head}` addresses `{c.target_head}`" for c in head_claims
        )

    tip_verdicts = [
        r for r in reviews_by_head.get(tip_head, []) if r.kind in ("APPROVE", "REQUEST_CHANGES")
    ]
    if not tip_verdicts:
        lines.append(
            f"- **Unreviewed latest head:** `{tip_head}` has no APPROVE or REQUEST_CHANGES review."
        )
    return lines


def render_pr_history_markdown(snapshot: PrSnapshot) -> str:
    """Render a concise, human-readable Markdown provenance summary for a PR snapshot."""
    status = "merged" if snapshot.merged else "open"
    failed_text = ", ".join(sorted(snapshot.failed_check_names)) or "none"
    reviewed_text = ", ".join(sorted(snapshot.reviewed_heads)) or "none"
    retained_text = ", ".join(sorted(snapshot.retained_heads)) or "none"

    lines = [
        f"## PR Provenance: {snapshot.repo}#{snapshot.pr_number}",
        "",
        f"- **Status:** {status}",
        f"- **Captured at:** {snapshot.captured_at or 'none'}",
        f"- **Heads ({len(snapshot.heads)}):** {', '.join(snapshot.heads)}",
        f"- **Reviewed heads:** {reviewed_text}",
        f"- **Retained heads:** {retained_text}",
        f"- **Failed checks observed:** {failed_text}",
    ]
    lines.extend(_render_per_head_checks(snapshot))
    lines.extend(_render_review_rounds(snapshot))

    if snapshot.fix_claims:
        lines.extend(["", "### Fix Claims", ""])
        for claim in snapshot.fix_claims:
            lines.append(f"- `{claim.claim_head}` addresses `{claim.target_head}`")

    gaps = _collect_data_gaps(snapshot)
    lines.extend(["", "### Data Gaps / Retention Warnings", ""])
    lines.extend([f"- {gap}" for gap in gaps] if gaps else ["- None detected."])

    return "\n".join(lines) + "\n"


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _latest_checks_by_name(head_checks: Sequence[PrCheckRun]) -> dict[str, PrCheckRun]:
    latest: dict[str, PrCheckRun] = {}
    for check in head_checks:
        prev = latest.get(check.name)
        if prev is None:
            latest[check.name] = check
            continue
        prev_ts = _parse_iso(prev.completed_at)
        curr_ts = _parse_iso(check.completed_at)
        if prev_ts is None or curr_ts is None or curr_ts >= prev_ts:
            latest[check.name] = check
    return latest


def _first_green_at(snapshot: PrSnapshot) -> datetime | None:
    checks_by_head: dict[str, list[PrCheckRun]] = {}
    for check in snapshot.checks:
        checks_by_head.setdefault(check.head, []).append(check)

    for head in snapshot.heads:
        head_checks = checks_by_head.get(head, [])
        if not head_checks:
            continue
        latest_by_name = _latest_checks_by_name(head_checks)
        if not all(c.passed for c in latest_by_name.values()):
            continue
        parsed = [_parse_iso(c.completed_at) for c in latest_by_name.values()]
        if all(t is not None for t in parsed):
            return max(t for t in parsed if t is not None)
    return None


def _stage_delta(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    delta = (end - start).total_seconds()
    return delta if delta >= 0.0 else None


def compute_flow_report(snapshots: Sequence[PrSnapshot]) -> FlowReport:
    """Decompose stage lead times, identify the Goldratt bottleneck, and summarize rework."""
    stage_samples: dict[str, list[float]] = {name: [] for name in FLOW_STAGE_NAMES}
    total_rework_rounds = 0
    prs_with_rework = 0

    for snap in snapshots:
        sorted_reviews = sorted(snap.reviews, key=lambda rec: rec.seq)
        rc_seqs = [r.seq for r in sorted_reviews if r.kind == "REQUEST_CHANGES"]
        rc_count = len(rc_seqs)
        total_rework_rounds += rc_count
        if rc_count > 0:
            prs_with_rework += 1

        opened = _parse_iso(snap.opened_at)
        first_green = _first_green_at(snap)
        review_times = [t for r in sorted_reviews if (t := _parse_iso(r.submitted_at)) is not None]
        first_review = review_times[0] if review_times else None
        last_rc_seq = max(rc_seqs) if rc_seqs else 0
        approval_times = [
            t
            for r in sorted_reviews
            if r.kind == "APPROVE"
            and r.seq > last_rc_seq
            and (t := _parse_iso(r.submitted_at)) is not None
        ]
        approval = approval_times[-1] if approval_times else None
        merged = _parse_iso(snap.merged_at)

        pairs = (
            ("open -> first_green", opened, first_green),
            ("first_green -> first_review", first_green, first_review),
            ("first_review -> approval", first_review, approval),
            ("approval -> merge", approval, merged),
        )
        for stage_name, start, end in pairs:
            delta = _stage_delta(start, end)
            if delta is not None:
                stage_samples[stage_name].append(delta)

    stages: list[PrFlowStageMetrics] = []
    bottleneck_stage: str | None = None
    bottleneck_median = -1.0

    for stage_name in FLOW_STAGE_NAMES:
        samples = stage_samples[stage_name]
        if samples:
            med = float(median(samples))
            mean = sum(samples) / len(samples)
            if med > bottleneck_median:
                bottleneck_median = med
                bottleneck_stage = stage_name
        else:
            med = 0.0
            mean = 0.0
        stages.append(
            PrFlowStageMetrics(
                stage=stage_name,
                sample_count=len(samples),
                median_seconds=med,
                mean_seconds=mean,
            )
        )

    rework_rate = (prs_with_rework / len(snapshots)) if snapshots else 0.0
    return FlowReport(
        snapshot_count=len(snapshots),
        stages=tuple(stages),
        bottleneck_stage=bottleneck_stage,
        total_rework_rounds=total_rework_rounds,
        rework_rate=rework_rate,
    )


def render_flow_report_markdown(report: FlowReport) -> str:
    """Render a FlowReport as a concise Markdown bottleneck table."""
    lines = [
        "## PR Flow Bottleneck Report",
        "",
        f"- **Snapshots analyzed:** {report.snapshot_count}",
        f"- **Binding bottleneck stage:** {report.bottleneck_stage or 'none'}",
        f"- **Total rework rounds:** {report.total_rework_rounds}",
        f"- **Rework rate:** {report.rework_rate:.1%}",
        "",
        "| Stage | Samples | Median (s) | Mean (s) |",
        "| --- | ---: | ---: | ---: |",
    ]
    for stage in report.stages:
        lines.append(
            f"| `{stage.stage}` | {stage.sample_count} | "
            f"{stage.median_seconds:.1f} | {stage.mean_seconds:.1f} |"
        )
    return "\n".join(lines) + "\n"
