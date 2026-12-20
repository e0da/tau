"""Pure domain model for PR provenance snapshots and flow bottleneck analysis (Model 0020)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from statistics import median
from typing import Any, Literal

ReviewKind = Literal["REQUEST_CHANGES", "APPROVE", "COMMENTED"]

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
        return build_pr_snapshot(
            repo=str(raw["repo"]),
            pr_number=int(raw["pr_number"]),
            heads=[str(h) for h in raw["heads"]],
            checks=checks,
            reviews=reviews,
            fix_claims=fix_claims,
            retained_heads=[str(h) for h in raw.get("retained_heads", ())],
            merged=bool(raw["merged"]),
            captured_at=str(raw["captured_at"]),
            opened_at=raw.get("opened_at"),
            merged_at=raw.get("merged_at"),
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


def _index_heads(heads: Sequence[str]) -> dict[str, int]:
    if not heads:
        raise PrProvenanceError("PR snapshot requires at least one head")
    head_order: dict[str, int] = {}
    for idx, head in enumerate(heads):
        if head in head_order:
            raise PrProvenanceError(f"Duplicate head in provenance history: {head!r}")
        head_order[head] = idx
    return head_order


def _validate_reviews(
    head_order: Mapping[str, int],
    reviews: Sequence[PrReviewRecord],
) -> None:
    for review in reviews:
        if review.head not in head_order:
            raise PrProvenanceError(
                f"Review seq={review.seq} references unknown head {review.head!r}"
            )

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
        f"- **Captured at:** {snapshot.captured_at}",
        f"- **Heads ({len(snapshot.heads)}):** {', '.join(snapshot.heads)}",
        f"- **Reviewed heads:** {reviewed_text}",
        f"- **Retained heads:** {retained_text}",
        f"- **Failed checks observed:** {failed_text}",
    ]

    if snapshot.reviews:
        lines.extend(["", "### Reviews", ""])
        for review in sorted(snapshot.reviews, key=lambda r: r.seq):
            author_part = f" ({review.author})" if review.author else ""
            lines.append(f"- `#{review.seq}` **{review.kind}** on `{review.head}`{author_part}")

    if snapshot.fix_claims:
        lines.extend(["", "### Fix Claims", ""])
        for claim in snapshot.fix_claims:
            lines.append(f"- `{claim.claim_head}` addresses `{claim.target_head}`")

    return "\n".join(lines) + "\n"


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _first_green_at(snapshot: PrSnapshot) -> datetime | None:
    checks_by_head: dict[str, list[PrCheckRun]] = {}
    for check in snapshot.checks:
        checks_by_head.setdefault(check.head, []).append(check)

    for head in snapshot.heads:
        head_checks = checks_by_head.get(head, [])
        if not head_checks or not all(c.passed for c in head_checks):
            continue
        parsed = [t for c in head_checks if (t := _parse_iso(c.completed_at)) is not None]
        if parsed:
            return max(parsed)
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
        rc_count = sum(1 for r in snap.reviews if r.kind == "REQUEST_CHANGES")
        total_rework_rounds += rc_count
        if rc_count > 0:
            prs_with_rework += 1

        opened = _parse_iso(snap.opened_at)
        first_green = _first_green_at(snap)
        review_times = [
            t
            for r in sorted(snap.reviews, key=lambda rec: rec.seq)
            if (t := _parse_iso(r.submitted_at)) is not None
        ]
        first_review = review_times[0] if review_times else None
        approval_times = [
            t
            for r in sorted(snap.reviews, key=lambda rec: rec.seq)
            if r.kind == "APPROVE" and (t := _parse_iso(r.submitted_at)) is not None
        ]
        approval = approval_times[0] if approval_times else None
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
