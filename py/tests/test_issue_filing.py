"""Exercise typed GitHub issue filing."""

import json
import subprocess
from pathlib import Path

import pytest

from tau.adapters.gh_pr import SubprocessGh
from tau.adapters.issue_label import declarations
from tau.app.issue import create
from tau.contracts.forge import (
    Forge,
    IssueLabel,
    IssueLabelError,
    IssueLabelUpdate,
    IssueListPage,
    IssueSnapshot,
)
from tau.domain.issue import ISSUE_KINDS
from tau.entrypoints.cli import main


class _IssueForge(Forge):
    def list_issues(
        self, repository: str, *, state: str = "all", limit: int = 100
    ) -> IssueListPage:
        raise NotImplementedError

    def __init__(
        self, catalog: tuple[str, ...], body: str = "", labels: tuple[str, ...] = ()
    ) -> None:
        self.catalog = tuple(IssueLabel(name, "ffffff", name) for name in catalog)
        self.issue = IssueSnapshot(42, "https://github.com/example/repo/issues/42", body, labels)
        self.created = 0

    def list_issue_labels(self, repository: str) -> tuple[IssueLabel, ...]:
        assert repository == "example/repo"
        return self.catalog

    def create_issue(self, repository: str, title: str, body: str, label: str) -> IssueSnapshot:
        assert repository == "example/repo"
        assert title == "Decide the deployment boundary"
        self.created += 1
        self.issue = IssueSnapshot(self.issue.number, self.issue.url, body, (label,))
        return self.issue

    def create_issue_label(self, repository: str, label: IssueLabel) -> None:
        raise AssertionError("Issue operations must never provision catalog entries.")

    def update_issue_label(self, repository: str, change: IssueLabelUpdate) -> None:
        raise AssertionError("Issue operations must never update catalog entries.")


def test_filing_creates_one_canonical_adr_with_its_label() -> None:
    forge = _IssueForge(("adr",))
    filed = create(
        "example/repo", "adr", "Decide the deployment boundary", "Decision.", forge=forge
    )
    assert forge.created == 1
    assert filed.number == 42
    assert filed.body == "Decision."
    assert filed.labels == ("adr",)


def test_filing_without_catalog_entry_leaves_no_issue() -> None:
    forge = _IssueForge(())
    with pytest.raises(IssueLabelError, match="catalog"):
        create("example/repo", "adr", "Decide the deployment boundary", "Decision.", forge=forge)
    assert forge.created == 0


def test_all_filing_kinds_have_declared_catalog_labels() -> None:
    assert {label.name for label in declarations()} >= ISSUE_KINDS


def test_cli_filing_uses_the_owning_repo(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    forge = _IssueForge(("adr",))
    monkeypatch.setattr("tau.composition.forge", lambda: forge)
    body = tmp_path / "body.md"
    body.write_text("Decision.", encoding="utf-8")

    with pytest.raises(SystemExit) as filed:
        main(
            [
                "issue",
                "create",
                "example/repo",
                "--kind",
                "adr",
                "--title",
                "Decide the deployment boundary",
                "--body-file",
                str(body),
            ]
        )
    assert filed.value.code == 0
    assert capsys.readouterr().out.strip() == forge.issue.url
    assert forge.created == 1
    assert forge.issue.labels == ("adr",)


def test_filing_reports_a_created_issue_when_github_drops_its_label() -> None:
    class LimitedForge(_IssueForge):
        def create_issue(self, repository: str, title: str, body: str, label: str) -> IssueSnapshot:
            filed = super().create_issue(repository, title, body, label)
            self.issue = IssueSnapshot(filed.number, filed.url, body, ())
            return self.issue

    forge = LimitedForge(("adr",))
    with pytest.raises(
        IssueLabelError, match=r"created at https://github.com/example/repo/issues/42"
    ):
        create("example/repo", "adr", "Decide the deployment boundary", "Decision.", forge=forge)
    assert forge.created == 1
    assert forge.issue.labels == ()


def test_forge_files_the_body_and_kind_label_in_one_request() -> None:
    body = "Decision."

    def run(args: list[str], *, input: str, **_options: object) -> subprocess.CompletedProcess[str]:
        assert args == [
            "gh",
            "api",
            "repos/example/repo/issues",
            "--method",
            "POST",
            "--input",
            "-",
        ]
        assert json.loads(input) == {"title": "Decision", "body": body, "labels": ["adr"]}
        payload = {
            "number": 42,
            "html_url": "https://github.com/example/repo/issues/42",
            "body": body,
            "labels": [{"name": "adr", "color": "1d76db"}],
        }
        return subprocess.CompletedProcess(args, 0, json.dumps(payload), "")

    filed = SubprocessGh(run=run).create_issue("example/repo", "Decision", body, "adr")
    assert filed == IssueSnapshot(42, "https://github.com/example/repo/issues/42", body, ("adr",))
