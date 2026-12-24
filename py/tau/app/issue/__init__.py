"""File GitHub issues and build outcome-driven issue-backed delta views."""

import sys
from collections.abc import Sequence

from tau.contracts.forge import Forge, IssueLabelError, IssueSnapshot
from tau.domain.issue import (
    DEFAULT_PROPOSAL_PREFIX,
    ISSUE_KINDS,
    PROPOSAL_KIND,
    format_proposal_title,
    issue_body_errors,
)
from tau.domain.issue_views import (
    BaselineDeltaView,
    BaselineSnapshot,
    DeltaViewOptions,
    FreshnessError,
    IssueRecord,
    build_baseline_delta_view,
    enforce_access_scope,
)
from tau.domain.spine_gate import evaluate_gate_c


def _provisioned(repository: str, kind: str, forge: Forge) -> bool:
    return any(label.name == kind for label in forge.list_issue_labels(repository))


def create(
    repository: str,
    kind: str,
    title: str,
    body: str,
    *,
    proposal_prefix: str | None = None,
    forge: Forge,
) -> IssueSnapshot:
    if kind not in ISSUE_KINDS:
        raise IssueLabelError(f"Unknown issue kind: {kind!r}.")
    if proposal_prefix is not None and kind != PROPOSAL_KIND:
        raise ValueError(
            f"--proposal-prefix is only supported for issue kind {PROPOSAL_KIND!r}, got {kind!r}."
        )
    effective_title = (
        format_proposal_title(
            title,
            proposal_prefix=(
                proposal_prefix if proposal_prefix is not None else DEFAULT_PROPOSAL_PREFIX
            ),
        )
        if kind == PROPOSAL_KIND
        else title
    )
    body_errors = issue_body_errors(body)
    if body_errors:
        raise ValueError("\n".join(body_errors))
    if not _provisioned(repository, kind, forge):
        raise IssueLabelError(
            f"The label catalog for {repository} lacks {kind!r}; reconcile the catalog first."
        )
    gate_c = evaluate_gate_c(body)
    if gate_c.warning is not None:
        print(f"WARNING: {gate_c.warning}", file=sys.stderr)
    result = forge.create_issue(repository, effective_title, body, kind)
    if kind not in result.labels:
        raise IssueLabelError(
            f"Issue created at {result.url} without {kind!r}; add the label on GitHub."
        )
    return result


def list(
    repository: str,
    *,
    baseline: BaselineSnapshot,
    options: DeltaViewOptions,
    as_of: str | None = None,
    recorded_records: Sequence[IssueRecord] | None = None,
    forge: Forge,
) -> BaselineDeltaView:
    """Compute a bounded, deterministic delta view against a baseline snapshot (#739)."""
    enforce_access_scope(options.allowed_repos, (repository,), baseline.records)
    if options.require_fresh and (options.stale or recorded_records is not None):
        reason = options.stale_reason or "recorded_or_stale_input_forbidden"
        raise FreshnessError(f"Fresh input required (--fresh): {reason}")

    if recorded_records is not None:
        records: Sequence[IssueRecord] = recorded_records
        effective_as_of = as_of or baseline.as_of
        effective_options = DeltaViewOptions(
            allowed_repos=options.allowed_repos,
            requested_repos=(repository,),
            policies=options.policies,
            kind_filter=options.kind_filter,
            limit=options.limit,
            fresh=False,
            require_fresh=options.require_fresh,
            stale=options.stale,
            stale_reason=options.stale_reason,
            source_truncated=options.source_truncated,
            incomplete_reason=options.incomplete_reason,
        )
    else:
        fetch_limit = max(options.limit, 100) if options.limit is not None else 100
        page = forge.list_issues(repository, state="all", limit=fetch_limit)
        records = tuple(
            IssueRecord(
                repo=item.repo,
                kind="",
                number=item.number,
                title=item.title,
                state=item.state,
                canonical_url=item.canonical_url,
                updated_at=item.updated_at,
                labels=item.labels,
            )
            for item in page.items
        )
        effective_as_of = as_of or page.as_of
        effective_options = DeltaViewOptions(
            allowed_repos=options.allowed_repos,
            requested_repos=(repository,),
            policies=options.policies,
            kind_filter=options.kind_filter,
            limit=options.limit,
            fresh=True,
            require_fresh=options.require_fresh,
            stale=options.stale,
            stale_reason=options.stale_reason,
            source_truncated=options.source_truncated or page.truncated,
            incomplete_reason=options.incomplete_reason or page.incomplete_reason,
        )

    return build_baseline_delta_view(
        baseline=baseline,
        records=records,
        as_of=effective_as_of,
        options=effective_options,
    )
