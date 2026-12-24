"""Unit and CLI tests for per-project enhancement proposal prefix aliasing (#735)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tau.app.issue import create as create_issue
from tau.app.issue import list as list_issues
from tau.contracts.forge import (
    Forge,
    IssueLabel,
    IssueLabelUpdate,
    IssueListItem,
    IssueListPage,
    IssueSnapshot,
)
from tau.domain.issue import (
    DEFAULT_PROPOSAL_PREFIX,
    PROPOSAL_KIND,
    format_proposal_title,
    proposal_title_prefixes,
    validate_proposal_prefix,
)
from tau.domain.issue_views import (
    BaselineSnapshot,
    DeltaViewOptions,
    IssueViewError,
    ProposalAliasPolicy,
    parse_proposal_alias_policies,
)
from tau.entrypoints.cli import main


class _RecordingProposalForge(Forge):
    def __init__(self, repository: str = "example/project") -> None:
        self.repository = repository
        self.catalog = (
            IssueLabel(PROPOSAL_KIND, "5319e7", "Enhancement proposal"),
            IssueLabel("bug", "d73a4a", "Bug report"),
        )
        self.created_calls: list[tuple[str, str, str, str]] = []
        self.items: list[IssueListItem] = []

    def list_issue_labels(self, repository: str) -> tuple[IssueLabel, ...]:
        assert repository == self.repository
        return self.catalog

    def create_issue(self, repository: str, title: str, body: str, label: str) -> IssueSnapshot:
        assert repository == self.repository
        self.created_calls.append((repository, title, body, label))
        number = 41 + len(self.created_calls)
        url = f"https://github.com/{repository}/issues/{number}"
        self.items.append(
            IssueListItem(
                repo=repository,
                number=number,
                title=title,
                state="open",
                canonical_url=url,
                updated_at="2026-04-03T12:00:00Z",
                labels=(label,),
            )
        )
        return IssueSnapshot(number, url, body, (label,))

    def list_issues(
        self, repository: str, *, state: str = "all", limit: int = 100
    ) -> IssueListPage:
        assert repository == self.repository
        return IssueListPage(
            items=tuple(self.items[:limit]),
            as_of="2026-04-03T12:00:00Z",
            truncated=False,
        )

    def create_issue_label(self, repository: str, label: IssueLabel) -> None:
        raise AssertionError("Unexpected catalog mutation.")

    def update_issue_label(self, repository: str, change: IssueLabelUpdate) -> None:
        raise AssertionError("Unexpected catalog mutation.")


def test_validate_proposal_prefix_accepts_ascii_alphanumeric_tokens() -> None:
    assert validate_proposal_prefix("TEP") == "TEP"
    assert validate_proposal_prefix("  XEP  ") == "XEP"
    assert validate_proposal_prefix("RFC2") == "RFC2"
    assert proposal_title_prefixes("XEP") == ("XEP:", "XEP ")


@pytest.mark.parametrize(
    "bad_prefix",
    ["", "   ", "XEP:", "X-EP", "XEP 1", "XEP/1", "ΔEP"],
)
def test_validate_proposal_prefix_rejects_invalid_tokens(bad_prefix: str) -> None:
    with pytest.raises(ValueError, match="ASCII alphanumeric"):
        validate_proposal_prefix(bad_prefix)


def test_format_proposal_title_normalizes_default_and_custom_prefixes() -> None:
    assert format_proposal_title("Add plugin hook") == f"{DEFAULT_PROPOSAL_PREFIX}: Add plugin hook"
    assert format_proposal_title("TEP: Add plugin hook") == "TEP: Add plugin hook"
    assert format_proposal_title("tep: Add plugin hook") == "TEP: Add plugin hook"
    assert format_proposal_title("TEP Add plugin hook") == "TEP: Add plugin hook"

    assert format_proposal_title("Add plugin hook", proposal_prefix="XEP") == "XEP: Add plugin hook"
    assert (
        format_proposal_title("xep: Add plugin hook", proposal_prefix="XEP")
        == "XEP: Add plugin hook"
    )
    assert (
        format_proposal_title("XEP Add plugin hook", proposal_prefix="XEP")
        == "XEP: Add plugin hook"
    )


def test_format_proposal_title_rejects_empty_title_or_missing_subject() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        format_proposal_title("   ")
    with pytest.raises(ValueError, match="subject"):
        format_proposal_title("XEP:", proposal_prefix="XEP")


def test_app_create_defaults_to_tep_and_keeps_canonical_label() -> None:
    forge = _RecordingProposalForge()
    filed = create_issue(
        "example/project",
        PROPOSAL_KIND,
        "Standardize export format",
        "Proposal body.",
        forge=forge,
    )
    assert filed.labels == (PROPOSAL_KIND,)
    assert forge.created_calls == [
        ("example/project", "TEP: Standardize export format", "Proposal body.", PROPOSAL_KIND)
    ]


def test_app_create_with_custom_prefix_and_round_trip_with_issue_list() -> None:
    forge = _RecordingProposalForge("example/xproj")
    filed = create_issue(
        "example/xproj",
        PROPOSAL_KIND,
        "Add federated search",
        "Proposal body.",
        proposal_prefix="XEP",
        forge=forge,
    )
    assert filed.number == 42
    assert filed.labels == (PROPOSAL_KIND,)
    assert forge.created_calls[0][1] == "XEP: Add federated search"

    policies = parse_proposal_alias_policies([{"repo": "example/xproj", "display_prefix": "XEP"}])
    assert policies[0].title_prefixes == ("XEP:", "XEP ")

    view = list_issues(
        "example/xproj",
        baseline=BaselineSnapshot(baseline_id="b0", as_of="2026-04-01T00:00:00Z", records=()),
        options=DeltaViewOptions(
            allowed_repos=("example/xproj",),
            policies=policies,
        ),
        forge=forge,
    )
    assert len(view.added) == 1
    record = view.added[0]
    assert record.kind == "proposal"
    assert record.display_name == "XEP #42"
    assert record.title == "XEP: Add federated search"
    assert PROPOSAL_KIND in record.labels


def test_app_create_rejects_proposal_prefix_for_non_proposal_kind() -> None:
    forge = _RecordingProposalForge()
    with pytest.raises(ValueError, match="--proposal-prefix"):
        create_issue(
            "example/project",
            "bug",
            "Crash on startup",
            "Bug body.",
            proposal_prefix="XEP",
            forge=forge,
        )
    assert forge.created_calls == []


def test_proposal_alias_policy_validates_display_prefix() -> None:
    with pytest.raises(ValueError, match="ASCII alphanumeric"):
        ProposalAliasPolicy(repo="example/xproj", display_prefix="X-EP")
    with pytest.raises(IssueViewError, match="ASCII alphanumeric"):
        parse_proposal_alias_policies([{"repo": "example/xproj", "display_prefix": "bad prefix"}])


def test_cli_issue_create_with_proposal_prefix_and_invalid_prefix_rejection(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    forge = _RecordingProposalForge("example/xproj")
    monkeypatch.setattr("tau.composition.forge", lambda: forge)
    body = tmp_path / "proposal.md"
    body.write_text("Proposal body.", encoding="utf-8")

    with pytest.raises(SystemExit) as ok:
        main(
            [
                "issue",
                "create",
                "example/xproj",
                "--kind",
                "tep",
                "--proposal-prefix",
                "XEP",
                "--title",
                "Add federated search",
                "--body-file",
                str(body),
            ]
        )
    assert ok.value.code == 0
    assert capsys.readouterr().out.strip() == "https://github.com/example/xproj/issues/42"
    assert forge.created_calls[0][1] == "XEP: Add federated search"
    assert forge.created_calls[0][3] == PROPOSAL_KIND

    with pytest.raises(SystemExit) as bad:
        main(
            [
                "issue",
                "create",
                "example/xproj",
                "--kind",
                "tep",
                "--proposal-prefix",
                "bad:prefix",
                "--title",
                "Add federated search",
                "--body-file",
                str(body),
            ]
        )
    assert bad.value.code == 1
    assert "ASCII alphanumeric" in capsys.readouterr().err

    baseline_file = tmp_path / "baseline.json"
    baseline_file.write_text(
        json.dumps({"baseline_id": "b0", "as_of": "2026-04-01T00:00:00Z", "records": []}),
        encoding="utf-8",
    )
    policies_file = tmp_path / "policies.json"
    policies_file.write_text(
        json.dumps([{"repo": "example/xproj", "display_prefix": "XEP"}]),
        encoding="utf-8",
    )
    with pytest.raises(SystemExit) as listed:
        main(
            [
                "issue",
                "list",
                "example/xproj",
                "--baseline",
                str(baseline_file),
                "--allowed-repo",
                "example/xproj",
                "--policy",
                str(policies_file),
                "--json",
            ]
        )
    assert listed.value.code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["added"][0]["kind"] == "proposal"
    assert payload["added"][0]["display_name"] == "XEP #42"
