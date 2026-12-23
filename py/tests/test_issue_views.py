"""Tests for outcome-driven issue-backed delta views (#739) and proposal aliasing (#735)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tau.app.issue import list as list_issues_delta
from tau.contracts.forge import (
    Forge,
    IssueLabel,
    IssueLabelUpdate,
    IssueListItem,
    IssueListPage,
    IssueSnapshot,
)
from tau.domain.issue_views import (
    AccessScopeError,
    BaselineSnapshot,
    DeltaViewOptions,
    FreshnessError,
    IssueRecord,
    IssueViewError,
    ProposalAliasPolicy,
    build_baseline_delta_view,
    normalize_issue_record,
    parse_baseline_snapshot,
    parse_issue_records,
    parse_proposal_alias_policies,
    render_json,
    render_markdown,
)
from tau.entrypoints.cli import main


def _rec(
    number: int,
    *,
    repo: str = "example/delta",
    title: str = "Issue title",
    state: str = "open",
    updated_at: str = "2026-04-01T00:00:00Z",
    labels: tuple[str, ...] = ("tep",),
) -> IssueRecord:
    return IssueRecord(
        repo=repo,
        kind="",
        number=number,
        title=title,
        state=state,
        canonical_url=f"https://github.com/{repo}/issues/{number}",
        updated_at=updated_at,
        labels=labels,
    )


class _FakeForge(Forge):
    def __init__(self, page: IssueListPage) -> None:
        self._page = page
        self.calls: list[tuple[str, str, int]] = []

    def list_issue_labels(self, repository: str) -> tuple[IssueLabel, ...]:
        raise NotImplementedError

    def create_issue_label(self, repository: str, label: IssueLabel) -> None:
        raise NotImplementedError

    def update_issue_label(self, repository: str, change: IssueLabelUpdate) -> None:
        raise NotImplementedError

    def create_issue(self, repository: str, title: str, body: str, label: str) -> IssueSnapshot:
        raise NotImplementedError

    def list_issues(
        self,
        repository: str,
        *,
        state: str = "all",
        limit: int = 100,
    ) -> IssueListPage:
        self.calls.append((repository, state, limit))
        return self._page


def test_proposal_alias_policy_maps_tep_and_transitional_enhancement() -> None:
    policies = (
        ProposalAliasPolicy(
            repo="example/delta",
            canonical_kind="proposal",
            proposal_labels=("tep",),
            transitional_labels=("enhancement",),
            title_prefixes=("DeltaEP:", "DeltaEP "),
            display_prefix="DeltaEP",
        ),
    )

    direct = normalize_issue_record(
        _rec(42, title="DeltaEP: Add deterministic views", labels=("tep",)),
        policies,
    )
    assert direct.kind == "proposal"
    assert direct.display_name == "DeltaEP #42"
    assert direct.canonical_url == "https://github.com/example/delta/issues/42"

    transitional = normalize_issue_record(
        _rec(43, title="DeltaEP: Transitional proposal", labels=("enhancement",)),
        policies,
    )
    assert transitional.kind == "proposal"
    assert transitional.display_name == "DeltaEP #43"

    non_proposal = normalize_issue_record(
        _rec(44, title="Regular enhancement", labels=("enhancement",)),
        policies,
    )
    assert non_proposal.kind == "enhancement"
    assert non_proposal.display_name == "example/delta#44"


def test_baseline_delta_added_updated_closed_and_deterministic_order() -> None:
    baseline = BaselineSnapshot(
        baseline_id="ballot-2026-04-01",
        as_of="2026-04-01T00:00:00Z",
        records=(
            _rec(10, title="TEP: Unchanged", updated_at="2026-03-30T00:00:00Z"),
            _rec(11, title="TEP: Will update", updated_at="2026-03-30T00:00:00Z"),
            _rec(12, title="TEP: Will close", updated_at="2026-03-30T00:00:00Z"),
            _rec(13, title="TEP: Disappeared", updated_at="2026-03-30T00:00:00Z"),
        ),
    )
    current = (
        _rec(20, title="TEP: New proposal B", updated_at="2026-04-02T00:00:00Z"),
        _rec(15, title="TEP: New proposal A", updated_at="2026-04-02T00:00:00Z"),
        _rec(10, title="TEP: Unchanged", updated_at="2026-03-30T00:00:00Z"),
        _rec(11, title="TEP: Updated title", updated_at="2026-04-02T01:00:00Z"),
        _rec(12, title="TEP: Will close", state="closed", updated_at="2026-04-02T02:00:00Z"),
    )

    view = build_baseline_delta_view(
        baseline=baseline,
        records=current,
        as_of="2026-04-02T03:00:00Z",
        options=DeltaViewOptions(
            allowed_repos=("example/delta",),
            requested_repos=("example/delta",),
            kind_filter="proposal",
        ),
    )

    assert view.completeness == "complete"
    assert view.completeness_reason == "ok"
    assert view.fresh is True
    assert view.truncated is False
    assert view.total_matched == 5
    assert [r.number for r in view.added] == [15, 20]
    assert [r.number for r in view.updated] == [11]
    assert [r.number for r in view.closed] == [12, 13]

    md = render_markdown(view)
    assert "## Issue Delta View (`ballot-2026-04-01`)" in md
    assert "https://github.com/example/delta/issues/15" in md
    assert "### Added (2)" in md
    assert "### Updated (1)" in md
    assert "### Closed (2)" in md


def test_complete_empty_vs_stale_and_incomplete() -> None:
    rec = _rec(1, title="TEP: Stable")
    baseline = BaselineSnapshot(baseline_id="b1", as_of="2026-04-01T00:00:00Z", records=(rec,))

    complete_empty = build_baseline_delta_view(
        baseline=baseline,
        records=(rec,),
        as_of="2026-04-02T00:00:00Z",
        options=DeltaViewOptions(allowed_repos=("example/delta",)),
    )
    assert complete_empty.completeness == "complete"
    assert complete_empty.total_matched == 0
    assert "No changes since baseline." in render_markdown(complete_empty)

    stale_view = build_baseline_delta_view(
        baseline=baseline,
        records=(rec,),
        as_of="2026-04-02T00:00:00Z",
        options=DeltaViewOptions(
            allowed_repos=("example/delta",),
            fresh=False,
            stale=True,
            stale_reason="cache_ttl_expired",
        ),
    )
    assert stale_view.completeness == "stale"
    assert stale_view.completeness_reason == "cache_ttl_expired"
    assert stale_view.fresh is False
    assert "Warning:" in render_markdown(stale_view)

    truncated_view = build_baseline_delta_view(
        baseline=baseline,
        records=(),
        as_of="2026-04-02T00:00:00Z",
        options=DeltaViewOptions(
            allowed_repos=("example/delta",),
            source_truncated=True,
            incomplete_reason="rate_limited",
        ),
    )
    assert truncated_view.completeness == "incomplete"
    assert truncated_view.completeness_reason == "rate_limited"
    assert truncated_view.truncated is True
    assert truncated_view.closed == ()


def test_bounded_limit_sets_truncated_and_incomplete() -> None:
    baseline = BaselineSnapshot(baseline_id="b1", as_of="2026-04-01T00:00:00Z", records=())
    current = tuple(_rec(n, title=f"TEP: Proposal {n}") for n in (3, 1, 2))

    view = build_baseline_delta_view(
        baseline=baseline,
        records=current,
        as_of="2026-04-02T00:00:00Z",
        options=DeltaViewOptions(allowed_repos=("example/delta",), limit=2),
    )
    assert view.total_matched == 3
    assert len(view.added) == 2
    assert [r.number for r in view.added] == [1, 2]
    assert view.truncated is True
    assert view.completeness == "incomplete"
    assert view.completeness_reason == "bounded_limit:2"


def test_stable_replay_and_fresh_enforcement() -> None:
    baseline = BaselineSnapshot(baseline_id="b1", as_of="2026-04-01T00:00:00Z", records=())
    current = (_rec(2, title="TEP: Two"), _rec(1, title="TEP: One"))

    first = build_baseline_delta_view(
        baseline=baseline,
        records=current,
        as_of="2026-04-02T00:00:00Z",
        options=DeltaViewOptions(allowed_repos=("example/delta",), fresh=False),
    )
    second = build_baseline_delta_view(
        baseline=baseline,
        records=tuple(reversed(current)),
        as_of="2026-04-02T00:00:00Z",
        options=DeltaViewOptions(allowed_repos=("example/delta",), fresh=False),
    )
    assert render_json(first) == render_json(second)
    assert render_markdown(first) == render_markdown(second)

    with pytest.raises(FreshnessError):
        build_baseline_delta_view(
            baseline=baseline,
            records=current,
            as_of="2026-04-02T00:00:00Z",
            options=DeltaViewOptions(
                allowed_repos=("example/delta",),
                fresh=False,
                require_fresh=True,
            ),
        )


def test_access_scope_fail_closed() -> None:
    baseline = BaselineSnapshot(baseline_id="b1", as_of="2026-04-01T00:00:00Z", records=())
    with pytest.raises(AccessScopeError):
        build_baseline_delta_view(
            baseline=baseline,
            records=(),
            as_of="2026-04-02T00:00:00Z",
            options=DeltaViewOptions(allowed_repos=()),
        )
    with pytest.raises(AccessScopeError):
        build_baseline_delta_view(
            baseline=baseline,
            records=(),
            as_of="2026-04-02T00:00:00Z",
            options=DeltaViewOptions(
                allowed_repos=("example/alpha",),
                requested_repos=("example/beta",),
            ),
        )
    with pytest.raises(AccessScopeError):
        build_baseline_delta_view(
            baseline=baseline,
            records=(_rec(1, repo="example/beta"),),
            as_of="2026-04-02T00:00:00Z",
            options=DeltaViewOptions(allowed_repos=("example/alpha",)),
        )


def test_parsers_and_validation() -> None:
    baseline = parse_baseline_snapshot(
        {
            "baseline_id": "b-001",
            "as_of": "2026-04-01T00:00:00Z",
            "records": [
                {
                    "repo": "example/delta",
                    "number": 7,
                    "title": "TEP: Seven",
                    "state": "open",
                    "canonical_url": "https://github.com/example/delta/issues/7",
                    "updated_at": "2026-04-01T00:00:00Z",
                    "labels": ["tep"],
                }
            ],
        }
    )
    assert baseline.baseline_id == "b-001"
    assert len(baseline.records) == 1

    records = parse_issue_records(
        [
            {
                "repo": "example/delta",
                "number": 8,
                "title": "DeltaEP: Eight",
                "state": "open",
                "url": "https://github.com/example/delta/issues/8",
                "updated_at": "2026-04-02T00:00:00Z",
                "labels": ["enhancement"],
            }
        ]
    )
    assert records[0].canonical_url == "https://github.com/example/delta/issues/8"

    policies = parse_proposal_alias_policies(
        [{"repo": "example/delta", "title_prefixes": ["DeltaEP:"], "display_prefix": "DeltaEP"}]
    )
    assert policies[0].display_prefix == "DeltaEP"

    with pytest.raises(IssueViewError):
        parse_baseline_snapshot({"as_of": "2026-04-01T00:00:00Z", "records": []})


def test_app_list_delta_uses_forge() -> None:
    source = _FakeForge(
        IssueListPage(
            items=(
                IssueListItem(
                    repo="example/delta",
                    number=99,
                    title="DeltaEP: Live item",
                    state="open",
                    canonical_url="https://github.com/example/delta/issues/99",
                    updated_at="2026-04-03T00:00:00Z",
                    labels=("enhancement",),
                ),
            ),
            as_of="2026-04-03T00:00:00Z",
        )
    )
    baseline = BaselineSnapshot(baseline_id="b-live", as_of="2026-04-01T00:00:00Z", records=())
    policies = (
        ProposalAliasPolicy(
            repo="example/delta",
            title_prefixes=("DeltaEP:",),
            display_prefix="DeltaEP",
        ),
    )

    view = list_issues_delta(
        "example/delta",
        baseline=baseline,
        options=DeltaViewOptions(
            allowed_repos=("example/delta",),
            policies=policies,
            kind_filter="proposal",
            require_fresh=True,
        ),
        forge=source,
    )
    assert view.completeness == "complete"
    assert view.fresh is True
    assert [r.display_name for r in view.added] == ["DeltaEP #99"]
    assert source.calls == [("example/delta", "all", 100)]


def test_cli_issue_list_replay_json_and_fresh_rejection(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    baseline_file = tmp_path / "baseline.json"
    records_file = tmp_path / "records.json"
    policy_file = tmp_path / "policy.json"

    baseline_file.write_text(
        json.dumps(
            {
                "baseline_id": "ballot-1",
                "as_of": "2026-04-01T00:00:00Z",
                "records": [],
            }
        ),
        encoding="utf-8",
    )
    records_file.write_text(
        json.dumps(
            [
                {
                    "repo": "example/delta",
                    "number": 42,
                    "title": "DeltaEP: Replayable view",
                    "state": "open",
                    "canonical_url": "https://github.com/example/delta/issues/42",
                    "updated_at": "2026-04-02T00:00:00Z",
                    "labels": ["enhancement"],
                }
            ]
        ),
        encoding="utf-8",
    )
    policy_file.write_text(
        json.dumps(
            [
                {
                    "repo": "example/delta",
                    "title_prefixes": ["DeltaEP:"],
                    "display_prefix": "DeltaEP",
                }
            ]
        ),
        encoding="utf-8",
    )

    with pytest.raises(SystemExit) as exc:
        main(
            [
                "issue",
                "list",
                "example/delta",
                "--baseline",
                str(baseline_file),
                "--records",
                str(records_file),
                "--policy",
                str(policy_file),
                "--kind",
                "proposal",
                "--as-of",
                "2026-04-02T00:00:00Z",
                "--json",
            ]
        )
    assert exc.value.code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["completeness"] == "complete"
    assert payload["fresh"] is False
    assert payload["added"][0]["display_name"] == "DeltaEP #42"
    assert payload["added"][0]["kind"] == "proposal"

    with pytest.raises(SystemExit) as exc_fresh:
        main(
            [
                "issue",
                "list",
                "example/delta",
                "--baseline",
                str(baseline_file),
                "--records",
                str(records_file),
                "--fresh",
            ]
        )
    assert exc_fresh.value.code == 1
    assert "Fresh input required" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc_scope:
        main(
            [
                "issue",
                "list",
                "example/delta",
                "--baseline",
                str(baseline_file),
                "--records",
                str(records_file),
                "--allowed-repo",
                "example/other",
            ]
        )
    assert exc_scope.value.code == 1
    assert "Access scope denied" in capsys.readouterr().err


def test_cli_issue_list_live_markdown(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    baseline_file = tmp_path / "baseline.json"
    baseline_file.write_text(
        json.dumps({"baseline_id": "b-md", "as_of": "2026-04-01T00:00:00Z", "records": []}),
        encoding="utf-8",
    )
    fake = _FakeForge(
        IssueListPage(
            items=(
                IssueListItem(
                    repo="example/tau",
                    number=739,
                    title="TEP: Outcome views",
                    state="open",
                    canonical_url="https://github.com/example/tau/issues/739",
                    updated_at="2026-04-02T00:00:00Z",
                    labels=("tep",),
                ),
            ),
            as_of="2026-04-02T00:00:00Z",
        )
    )
    monkeypatch.setattr("tau.composition.forge", lambda: fake)
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "issue",
                "list",
                "example/tau",
                "--baseline",
                str(baseline_file),
                "--fresh",
            ]
        )
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "## Issue Delta View (`b-md`)" in out
    assert "[TEP #739](https://github.com/example/tau/issues/739)" in out


def test_app_list_enforces_scope_and_freshness_before_forge_call() -> None:
    source = _FakeForge(IssueListPage(items=(), as_of="2026-04-03T00:00:00Z"))
    baseline = BaselineSnapshot(baseline_id="b-guard", as_of="2026-04-01T00:00:00Z", records=())

    with pytest.raises(AccessScopeError):
        list_issues_delta(
            "example/unauthorized",
            baseline=baseline,
            options=DeltaViewOptions(allowed_repos=("example/delta",)),
            forge=source,
        )
    assert source.calls == []

    bad_baseline = BaselineSnapshot(
        baseline_id="b-bad",
        as_of="2026-04-01T00:00:00Z",
        records=(_rec(1, repo="example/foreign"),),
    )
    with pytest.raises(AccessScopeError):
        list_issues_delta(
            "example/delta",
            baseline=bad_baseline,
            options=DeltaViewOptions(allowed_repos=("example/delta",)),
            forge=source,
        )
    assert source.calls == []

    with pytest.raises(FreshnessError):
        list_issues_delta(
            "example/delta",
            baseline=baseline,
            options=DeltaViewOptions(
                allowed_repos=("example/delta",),
                require_fresh=True,
                stale=True,
            ),
            forge=source,
        )
    assert source.calls == []


def test_case_insensitive_repo_scope_and_policy_matching() -> None:
    baseline = BaselineSnapshot(baseline_id="b-case", as_of="2026-04-01T00:00:00Z", records=())
    policies = (
        ProposalAliasPolicy(
            repo="Example/Delta",
            title_prefixes=("DeltaEP:",),
            display_prefix="DeltaEP",
        ),
    )
    view = build_baseline_delta_view(
        baseline=baseline,
        records=(
            _rec(55, repo="EXAMPLE/DELTA", title="DeltaEP: Case match", labels=("enhancement",)),
        ),
        as_of="2026-04-02T00:00:00Z",
        options=DeltaViewOptions(
            allowed_repos=("example/delta",),
            requested_repos=("Example/Delta",),
            policies=policies,
            kind_filter="proposal",
        ),
    )
    assert view.completeness == "complete"
    assert [r.display_name for r in view.added] == ["DeltaEP #55"]
