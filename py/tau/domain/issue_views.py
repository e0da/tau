"""Outcome-driven issue-backed views with baseline diff, completeness, and stable replay.

Pure zero-I/O domain module implementing:
- IssueRecord, BaselineSnapshot, ProposalAliasPolicy (#735), and BaselineDeltaView (#739)
- Per-project proposal kind/prefix aliasing mapped to one canonical ``proposal`` kind
- Explicit ``stale`` / ``incomplete`` vs ``complete`` + empty (never silently empty)
- Fail-closed access-scope enforcement (``allowed_repos``) and ``--fresh`` enforcement
- Deterministic sorting, bounded ``limit`` with truncation signaling, and stable replay
- Markdown card and deterministic JSON renderers
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, cast

from tau.domain.issue import (
    DEFAULT_PROPOSAL_PREFIX,
    ISSUE_KINDS,
    PROPOSAL_KIND,
    proposal_title_prefixes,
    validate_proposal_prefix,
)

Completeness = Literal["complete", "incomplete", "stale"]


class IssueViewError(ValueError):
    """Base error for outcome-driven issue view evaluation."""


class AccessScopeError(IssueViewError):
    """Raised fail-closed when a requested or observed repository is outside allowed_repos."""


class FreshnessError(IssueViewError):
    """Raised fail-closed when --fresh is required but input is stale or recorded."""


@dataclass(frozen=True, slots=True)
class IssueRecord:
    """Canonical issue-backed record with stable source link and revision metadata."""

    repo: str
    kind: str
    number: int
    title: str
    state: str
    canonical_url: str
    updated_at: str
    labels: tuple[str, ...] = ()
    revision: str = ""
    display_name: str = ""

    def effective_revision(self) -> str:
        return self.revision or self.updated_at

    def sort_key(self) -> tuple[str, int, str, str]:
        return (self.repo, self.number, self.updated_at, self.canonical_url)

    def to_dict(self) -> dict[str, object]:
        return {
            "canonical_url": self.canonical_url,
            "display_name": self.display_name,
            "kind": self.kind,
            "labels": list(self.labels),
            "number": self.number,
            "repo": self.repo,
            "revision": self.effective_revision(),
            "state": self.state,
            "title": self.title,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True, slots=True)
class BaselineSnapshot:
    """Frozen baseline snapshot against which current issue records are diffed."""

    baseline_id: str
    as_of: str
    records: tuple[IssueRecord, ...]


@dataclass(frozen=True, slots=True)
class ProposalAliasPolicy:
    """Per-project proposal naming/prefix policy mapped to one canonical issue kind (#735)."""

    repo: str = "*"
    canonical_kind: str = "proposal"
    proposal_labels: tuple[str, ...] = (PROPOSAL_KIND,)
    transitional_labels: tuple[str, ...] = ("enhancement",)
    title_prefixes: tuple[str, ...] = proposal_title_prefixes(DEFAULT_PROPOSAL_PREFIX)
    display_prefix: str = DEFAULT_PROPOSAL_PREFIX

    def __post_init__(self) -> None:
        object.__setattr__(self, "display_prefix", validate_proposal_prefix(self.display_prefix))


@dataclass(frozen=True, slots=True)
class BaselineDeltaView:
    """Bounded, deterministic delta view comparing current records against a baseline."""

    baseline_id: str
    as_of: str
    completeness: Completeness
    completeness_reason: str
    fresh: bool
    added: tuple[IssueRecord, ...]
    updated: tuple[IssueRecord, ...]
    closed: tuple[IssueRecord, ...]
    total_matched: int
    truncated: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "added": [item.to_dict() for item in self.added],
            "as_of": self.as_of,
            "baseline_id": self.baseline_id,
            "closed": [item.to_dict() for item in self.closed],
            "completeness": self.completeness,
            "completeness_reason": self.completeness_reason,
            "fresh": self.fresh,
            "total_matched": self.total_matched,
            "truncated": self.truncated,
            "updated": [item.to_dict() for item in self.updated],
        }


@dataclass(frozen=True, slots=True)
class DeltaViewOptions:
    """Query, freshness, and completeness options for a baseline delta view."""

    allowed_repos: Collection[str]
    requested_repos: Collection[str] = ()
    policies: Sequence[ProposalAliasPolicy] = ()
    kind_filter: str | None = None
    limit: int | None = None
    fresh: bool = True
    require_fresh: bool = False
    stale: bool = False
    stale_reason: str = ""
    source_truncated: bool = False
    incomplete_reason: str = ""


DEFAULT_PROPOSAL_POLICY = ProposalAliasPolicy()


def _select_policy(
    repo: str,
    policies: Sequence[ProposalAliasPolicy],
) -> ProposalAliasPolicy:
    target = repo.strip().casefold()
    fallback: ProposalAliasPolicy | None = None
    for policy in policies:
        policy_repo = policy.repo.strip().casefold()
        if policy_repo == target:
            return policy
        if policy_repo == "*" and fallback is None:
            fallback = policy
    return fallback if fallback is not None else DEFAULT_PROPOSAL_POLICY


def _matches_title_prefix(title: str, prefixes: Sequence[str]) -> bool:
    normalized = title.strip().casefold()
    return any(normalized.startswith(prefix.casefold()) for prefix in prefixes if prefix)


def normalize_issue_record(
    record: IssueRecord,
    policies: Sequence[ProposalAliasPolicy] = (),
) -> IssueRecord:
    """Normalize labels, state, and per-project proposal kind/display aliasing (#735)."""
    policy = _select_policy(record.repo, policies)
    normalized_labels = tuple(sorted({label.strip() for label in record.labels if label.strip()}))
    label_set = {label.casefold() for label in normalized_labels}
    proposal_labels = {label.casefold() for label in policy.proposal_labels}
    transitional_labels = {label.casefold() for label in policy.transitional_labels}

    is_proposal = bool(label_set & proposal_labels) or (
        bool(label_set & transitional_labels)
        and _matches_title_prefix(record.title, policy.title_prefixes)
    )

    if is_proposal:
        kind = policy.canonical_kind
        display_name = (
            f"{policy.display_prefix} #{record.number}"
            if policy.display_prefix
            else f"{record.repo}#{record.number}"
        )
    else:
        inferred = record.kind.strip().lower()
        if not inferred:
            matched_kinds = sorted(label for label in label_set if label in ISSUE_KINDS)
            inferred = matched_kinds[0] if matched_kinds else "issue"
        kind = inferred
        display_name = record.display_name or f"{record.repo}#{record.number}"

    return IssueRecord(
        repo=record.repo.strip(),
        kind=kind,
        number=record.number,
        title=record.title.strip(),
        state=record.state.strip().lower(),
        canonical_url=record.canonical_url.strip(),
        updated_at=record.updated_at.strip(),
        labels=normalized_labels,
        revision=record.effective_revision().strip(),
        display_name=display_name,
    )


def enforce_access_scope(
    allowed_repos: Collection[str],
    requested_repos: Collection[str],
    records: Sequence[IssueRecord],
) -> None:
    """Enforce fail-closed repository access boundaries (case-insensitive)."""
    allowed = {repo.strip().casefold() for repo in allowed_repos if repo.strip()}
    if not allowed:
        raise AccessScopeError("Access scope denied: allowed_repos is empty.")

    unauthorized_requested = sorted(
        {repo.strip() for repo in requested_repos if repo.strip().casefold() not in allowed}
    )
    if unauthorized_requested:
        raise AccessScopeError(
            f"Access scope denied for requested repo(s): {', '.join(unauthorized_requested)}"
        )

    unauthorized_records = sorted(
        {r.repo.strip() for r in records if r.repo.strip().casefold() not in allowed}
    )
    if unauthorized_records:
        raise AccessScopeError(
            f"Access scope denied for record repo(s): {', '.join(unauthorized_records)}"
        )


def _record_changed(before: IssueRecord, after: IssueRecord) -> bool:
    return (
        before.title != after.title
        or before.state != after.state
        or before.kind != after.kind
        or before.updated_at != after.updated_at
        or before.labels != after.labels
        or before.canonical_url != after.canonical_url
        or before.effective_revision() != after.effective_revision()
    )


def _apply_limit(
    added: list[IssueRecord],
    updated: list[IssueRecord],
    closed: list[IssueRecord],
    limit: int | None,
) -> tuple[tuple[IssueRecord, ...], tuple[IssueRecord, ...], tuple[IssueRecord, ...], bool]:
    if limit is None:
        return (tuple(added), tuple(updated), tuple(closed), False)
    if limit < 0:
        raise IssueViewError(f"limit must be non-negative, got {limit}")

    total = len(added) + len(updated) + len(closed)
    if total <= limit:
        return (tuple(added), tuple(updated), tuple(closed), False)

    remaining = limit
    b_added = tuple(added[:remaining])
    remaining -= len(b_added)
    b_updated = tuple(updated[:remaining])
    remaining -= len(b_updated)
    b_closed = tuple(closed[:remaining])
    return (b_added, b_updated, b_closed, True)


def _diff_records(
    baseline_records: Sequence[IssueRecord],
    current_records: Sequence[IssueRecord],
    *,
    as_of: str,
    source_truncated: bool,
) -> tuple[list[IssueRecord], list[IssueRecord], list[IssueRecord]]:
    baseline_by_key = {(r.repo, r.number): r for r in baseline_records}
    current_by_key = {(r.repo, r.number): r for r in current_records}

    added: list[IssueRecord] = []
    updated: list[IssueRecord] = []
    closed: list[IssueRecord] = []

    for key, current in current_by_key.items():
        prior = baseline_by_key.get(key)
        if prior is None:
            added.append(current)
        elif prior.state != "closed" and current.state == "closed":
            closed.append(current)
        elif _record_changed(prior, current):
            updated.append(current)

    if not source_truncated:
        for key, prior in baseline_by_key.items():
            if key not in current_by_key and prior.state != "closed":
                closed.append(
                    IssueRecord(
                        repo=prior.repo,
                        kind=prior.kind,
                        number=prior.number,
                        title=prior.title,
                        state="closed",
                        canonical_url=prior.canonical_url,
                        updated_at=as_of,
                        labels=prior.labels,
                        revision=as_of,
                        display_name=prior.display_name,
                    )
                )

    added.sort(key=lambda r: r.sort_key())
    updated.sort(key=lambda r: r.sort_key())
    closed.sort(key=lambda r: r.sort_key())
    return (added, updated, closed)


def _resolve_completeness(
    options: DeltaViewOptions,
    *,
    limit_truncated: bool,
) -> tuple[Completeness, str]:
    if options.stale:
        return ("stale", options.stale_reason or "cache_stale")
    if options.source_truncated or options.incomplete_reason:
        return ("incomplete", options.incomplete_reason or "source_truncated")
    if limit_truncated:
        return ("incomplete", f"bounded_limit:{options.limit}")
    return ("complete", "ok")


def build_baseline_delta_view(
    *,
    baseline: BaselineSnapshot,
    records: Sequence[IssueRecord],
    as_of: str,
    options: DeltaViewOptions,
) -> BaselineDeltaView:
    """Compute a bounded, deterministic baseline delta view with explicit completeness."""
    if not as_of.strip():
        raise IssueViewError("as_of must be a non-empty timestamp or cursor.")

    if options.require_fresh and (not options.fresh or options.stale):
        reason = options.stale_reason or "recorded_or_stale_input_forbidden"
        raise FreshnessError(f"Fresh input required (--fresh): {reason}")

    normalized_baseline = [normalize_issue_record(r, options.policies) for r in baseline.records]
    normalized_current = [normalize_issue_record(r, options.policies) for r in records]

    enforce_access_scope(
        allowed_repos=options.allowed_repos,
        requested_repos=options.requested_repos,
        records=[*normalized_baseline, *normalized_current],
    )

    if options.kind_filter is not None:
        target_kind = options.kind_filter.strip().lower()
        normalized_baseline = [r for r in normalized_baseline if r.kind == target_kind]
        normalized_current = [r for r in normalized_current if r.kind == target_kind]

    added, updated, closed = _diff_records(
        normalized_baseline,
        normalized_current,
        as_of=as_of,
        source_truncated=options.source_truncated,
    )

    total_matched = len(added) + len(updated) + len(closed)
    b_added, b_updated, b_closed, limit_truncated = _apply_limit(
        added, updated, closed, options.limit
    )
    completeness, completeness_reason = _resolve_completeness(
        options, limit_truncated=limit_truncated
    )

    return BaselineDeltaView(
        baseline_id=baseline.baseline_id,
        as_of=as_of.strip(),
        completeness=completeness,
        completeness_reason=completeness_reason,
        fresh=options.fresh and not options.stale,
        added=b_added,
        updated=b_updated,
        closed=b_closed,
        total_matched=total_matched,
        truncated=options.source_truncated or limit_truncated,
    )


def render_json(view: BaselineDeltaView) -> str:
    """Render a deterministic JSON representation of a BaselineDeltaView."""
    return json.dumps(view.to_dict(), indent=2, sort_keys=True)


def _render_section(heading: str, items: Sequence[IssueRecord]) -> list[str]:
    if not items:
        return []
    lines = [f"### {heading} ({len(items)})", ""]
    for item in items:
        label = item.display_name or f"{item.repo}#{item.number}"
        lines.append(
            f"- [{label}]({item.canonical_url}) — {item.title} "
            f"(`{item.kind}`, `{item.state}`, updated `{item.updated_at}`)"
        )
    lines.append("")
    return lines


def render_markdown(view: BaselineDeltaView) -> str:
    """Render a clean Markdown card for a BaselineDeltaView."""
    lines = [
        f"## Issue Delta View (`{view.baseline_id}`)",
        "",
        f"- **As of:** `{view.as_of}`",
        f"- **Completeness:** `{view.completeness}` (`{view.completeness_reason}`)",
        f"- **Fresh:** `{str(view.fresh).lower()}`",
        f"- **Matched:** `{view.total_matched}` (truncated: `{str(view.truncated).lower()}`)",
        "",
    ]

    if view.completeness != "complete":
        lines.append(
            f"> **Warning:** View is `{view.completeness}` ({view.completeness_reason}); "
            "results may be missing or out of date."
        )
        lines.append("")

    if not (view.added or view.updated or view.closed):
        if view.completeness == "complete":
            lines.append("No changes since baseline.")
        else:
            lines.append("No items returned; see completeness warning above.")
        return "\n".join(lines).rstrip() + "\n"

    lines.extend(_render_section("Added", view.added))
    lines.extend(_render_section("Updated", view.updated))
    lines.extend(_render_section("Closed", view.closed))
    return "\n".join(lines).rstrip() + "\n"


def _as_str_tuple(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, list | tuple):
        return ()
    items = cast(Sequence[object], raw)
    return tuple(str(item) for item in items if str(item).strip())


def parse_issue_record(raw: Mapping[str, object]) -> IssueRecord:
    """Parse a JSON mapping into an IssueRecord."""
    number_raw = raw.get("number")
    if not isinstance(number_raw, int) or isinstance(number_raw, bool):
        raise IssueViewError(f"Issue record missing integer number: {raw!r}")
    return IssueRecord(
        repo=str(raw.get("repo") or ""),
        kind=str(raw.get("kind") or ""),
        number=number_raw,
        title=str(raw.get("title") or ""),
        state=str(raw.get("state") or "open"),
        canonical_url=str(raw.get("canonical_url") or raw.get("url") or ""),
        updated_at=str(raw.get("updated_at") or ""),
        labels=_as_str_tuple(raw.get("labels")),
        revision=str(raw.get("revision") or ""),
        display_name=str(raw.get("display_name") or ""),
    )


def parse_issue_records(raw: Sequence[Mapping[str, object]]) -> tuple[IssueRecord, ...]:
    """Parse a sequence of JSON mappings into IssueRecords."""
    return tuple(parse_issue_record(item) for item in raw)


def parse_baseline_snapshot(raw: Mapping[str, object]) -> BaselineSnapshot:
    """Parse a JSON mapping into a BaselineSnapshot."""
    baseline_id = str(raw.get("baseline_id") or "").strip()
    as_of = str(raw.get("as_of") or "").strip()
    if not baseline_id:
        raise IssueViewError("Baseline snapshot missing baseline_id.")
    if not as_of:
        raise IssueViewError("Baseline snapshot missing as_of.")
    records_raw = raw.get("records")
    if not isinstance(records_raw, list):
        raise IssueViewError("Baseline snapshot missing records list.")
    records: list[IssueRecord] = []
    for item in cast(list[object], records_raw):
        if not isinstance(item, Mapping):
            raise IssueViewError("Baseline record entry must be a JSON object.")
        records.append(parse_issue_record(cast(Mapping[str, object], item)))
    return BaselineSnapshot(baseline_id=baseline_id, as_of=as_of, records=tuple(records))


def parse_proposal_alias_policies(
    raw: Sequence[Mapping[str, object]],
) -> tuple[ProposalAliasPolicy, ...]:
    """Parse a sequence of JSON mappings into ProposalAliasPolicy objects."""
    policies: list[ProposalAliasPolicy] = []
    for item in raw:
        raw_display = item.get("display_prefix")
        try:
            display_prefix = (
                validate_proposal_prefix(str(raw_display))
                if raw_display is not None
                else DEFAULT_PROPOSAL_PREFIX
            )
        except ValueError as err:
            raise IssueViewError(str(err)) from err
        title_prefixes = _as_str_tuple(item.get("title_prefixes")) or proposal_title_prefixes(
            display_prefix
        )
        policies.append(
            ProposalAliasPolicy(
                repo=str(item.get("repo") or "*"),
                canonical_kind=str(item.get("canonical_kind") or "proposal"),
                proposal_labels=_as_str_tuple(item.get("proposal_labels")) or (PROPOSAL_KIND,),
                transitional_labels=_as_str_tuple(item.get("transitional_labels"))
                or ("enhancement",),
                title_prefixes=title_prefixes,
                display_prefix=display_prefix,
            )
        )
    return tuple(policies)
