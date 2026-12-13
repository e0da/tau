"""Exercise typed filing and additive issue label reconciliation."""

import json
import subprocess
from pathlib import Path

import pytest

from tau.adapters.gh_pr import SubprocessGh
from tau.adapters.issue_label import declarations
from tau.app.issue import create, sync
from tau.app.repo.issue_label import sync as sweep
from tau.contracts.forge import Forge, IssueLabel, IssueLabelError, IssueLabelUpdate, IssueSnapshot
from tau.domain.issue import ISSUE_KINDS
from tau.entrypoints.cli import main


class _IssueForge(Forge):
    def __init__(
        self, catalog: tuple[str, ...], body: str = "", labels: tuple[str, ...] = ()
    ) -> None:
        self.catalog = tuple(IssueLabel(name, "ffffff", name) for name in catalog)
        self.issue = IssueSnapshot(42, "https://github.com/example/repo/issues/42", body, labels)
        self.created = 0
        self.added: list[str] = []

    def list_issue_labels(self, repository: str) -> tuple[IssueLabel, ...]:
        assert repository == "example/repo"
        return self.catalog

    def create_issue(self, repository: str, title: str, body: str, label: str) -> IssueSnapshot:
        assert repository == "example/repo"
        assert title == "Decide the deployment boundary"
        self.created += 1
        self.issue = IssueSnapshot(self.issue.number, self.issue.url, body, (label,))
        return self.issue

    def list_open_issues(self, repository: str) -> tuple[IssueSnapshot, ...]:
        raise AssertionError("Only the sweep may list repository issues.")

    def view_issue(self, repository: str, number: int) -> IssueSnapshot:
        assert (repository, number) == ("example/repo", 42)
        return self.issue

    def add_issue_label(self, repository: str, number: int, label: str) -> tuple[str, ...]:
        assert (repository, number) == ("example/repo", 42)
        self.added.append(label)
        self.issue = IssueSnapshot(
            number, self.issue.url, self.issue.body, (*self.issue.labels, label)
        )
        return self.issue.labels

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
    assert filed.body == "<!-- tau:issue-kind=adr -->\n\nDecision."
    assert filed.labels == ("adr",)


def test_filing_without_catalog_entry_leaves_no_issue() -> None:
    forge = _IssueForge(())
    with pytest.raises(IssueLabelError, match="catalog"):
        create("example/repo", "adr", "Decide the deployment boundary", "Decision.", forge=forge)
    assert forge.created == 0


def test_repair_preserves_workflow_labels_and_is_idempotent() -> None:
    forge = _IssueForge(("tep", "nit"), "<!-- tau:issue-kind=tep -->\n\nProposal.", ("nit",))

    preview = sync("example/repo", 42, check=True, forge=forge)
    assert preview.status == "missing"
    assert forge.issue.labels == ("nit",)
    repaired = sync("example/repo", 42, forge=forge)
    assert repaired.status == "repaired"
    assert forge.issue.labels == ("nit", "tep")
    assert sync("example/repo", 42, forge=forge).status == "classified"
    assert forge.added == ["tep"]


@pytest.mark.parametrize(
    ("catalog", "body", "labels", "status"),
    [
        ((), "<!-- tau:issue-kind=tep -->", ("nit",), "catalog_drift"),
        (("tep", "adr"), "<!-- tau:issue-kind=tep -->", ("adr",), "triage"),
        (("tep",), "TEP: a legacy title", (), "triage"),
        (("tep",), "```md\n<!-- tau:issue-kind=tep -->\n```", (), "triage"),
        (("tep",), "<!-- tau:issue-kind=unknown -->", (), "triage"),
        (("tep",), "<!-- tau:issue-kind=tep -->\n<!-- tau:issue-kind=tep -->", (), "triage"),
    ],
)
def test_refuses_ambiguous_or_unprovisioned_repairs(
    catalog: tuple[str, ...], body: str, labels: tuple[str, ...], status: str
) -> None:
    forge = _IssueForge(catalog, body, labels)
    assert sync("example/repo", 42, forge=forge).status == status
    assert forge.issue.labels == labels
    assert forge.added == []


def test_all_filing_kinds_have_declared_catalog_labels() -> None:
    assert {label.name for label in declarations()} >= ISSUE_KINDS


def test_cli_filing_and_check_use_the_owning_repo(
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
    with pytest.raises(SystemExit) as checked:
        main(["issue", "sync", "example/repo", "42", "--check"])
    assert checked.value.code == 0
    assert json.loads(capsys.readouterr().out)["status"] == "classified"
    assert forge.added == []


def test_forge_appends_a_label_without_replacing_others() -> None:
    def run(args: list[str], *, input: str, **_options: object) -> subprocess.CompletedProcess[str]:
        assert args == [
            "gh",
            "api",
            "repos/example/repo/issues/42/labels",
            "--method",
            "POST",
            "--input",
            "-",
        ]
        assert json.loads(input) == {"labels": ["tep"]}
        return subprocess.CompletedProcess(
            args, 0, '[{"name":"nit","color":"c5def5"},{"name":"tep","color":"5319e7"}]', ""
        )

    assert SubprocessGh(run=run).add_issue_label("example/repo", 42, "tep") == ("nit", "tep")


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


def test_forge_files_the_marker_and_kind_label_in_one_request() -> None:
    body = "<!-- tau:issue-kind=adr -->\n\nDecision."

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


def test_filing_and_repair_preserve_a_marker_quoted_in_the_issue_text() -> None:
    forge = _IssueForge(("adr", "tep"))
    body = "See this example:\n\n```md\n<!-- tau:issue-kind=tep -->\n```"
    filed = create("example/repo", "adr", "Decide the deployment boundary", body, forge=forge)
    assert filed.body == f"<!-- tau:issue-kind=adr -->\n\n{body}"
    forge.issue = IssueSnapshot(filed.number, filed.url, filed.body, ())
    assert sync("example/repo", 42, forge=forge).status == "repaired"
    assert forge.issue.labels == ("adr",)


def test_sweep_recovers_missed_events_and_continues_after_a_failure() -> None:
    marked = "<!-- tau:issue-kind=tep -->"
    issue = IssueSnapshot(42, "https://github.com/example/repo/issues/42", marked, ("nit",))
    unavailable = IssueSnapshot(40, "https://github.com/example/repo/issues/40", marked, ())
    untyped = IssueSnapshot(41, "https://github.com/example/repo/issues/41", "Legacy issue.", ())

    class SweepForge(_IssueForge):
        def list_open_issues(self, repository: str) -> tuple[IssueSnapshot, ...]:
            assert repository == "example/repo"
            return issue, unavailable, untyped, issue

        def view_issue(self, repository: str, number: int) -> IssueSnapshot:
            if number == 40:
                raise IssueLabelError("Issue was transferred.")
            return super().view_issue(repository, number)

    forge = SweepForge(("tep", "nit"), marked, ("nit",))
    result = sweep("example/repo", forge=forge)

    assert [(item.number, item.status) for item in result.results] == [(42, "repaired")]
    assert [(item.number, item.error) for item in result.failures] == [
        (40, "Issue was transferred.")
    ]
    assert forge.issue.labels == ("nit", "tep")
    assert forge.added == ["tep"]
    assert sweep("example/repo", forge=forge).results[0].status == "classified"
    assert forge.added == ["tep"]


def test_sweep_cli_previews_a_missing_label_without_repair(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class SweepForge(_IssueForge):
        def list_open_issues(self, repository: str) -> tuple[IssueSnapshot, ...]:
            assert repository == "example/repo"
            return (self.issue,)

    forge = SweepForge(("tep", "nit"), "<!-- tau:issue-kind=tep -->", ("nit",))
    monkeypatch.setattr("tau.composition.forge", lambda: forge)

    with pytest.raises(SystemExit) as checked:
        main(["repo", "issue-label", "sync", "example/repo", "--check"])

    assert checked.value.code == 1
    report = json.loads(capsys.readouterr().out)
    assert report["results"][0]["status"] == "missing"
    assert report["failures"] == []
    assert forge.issue.labels == ("nit",)


def test_forge_lists_all_pages_of_open_issues_but_excludes_pull_requests() -> None:
    def run(args: list[str], **_options: object) -> subprocess.CompletedProcess[str]:
        assert args == [
            "gh",
            "api",
            "--paginate",
            "repos/example/repo/issues?state=open&per_page=100",
            "--jq",
            ".[] | tojson",
        ]
        issue: dict[str, object] = {
            "number": 42,
            "html_url": "https://github.com/example/repo/issues/42",
            "body": "<!-- tau:issue-kind=tep -->",
            "labels": [],
        }
        pull: dict[str, object] = {**issue, "number": 43, "pull_request": {}}
        return subprocess.CompletedProcess(
            args, 0, f"{json.dumps(issue)}\n{json.dumps(pull)}\n", ""
        )

    assert SubprocessGh(run=run).list_open_issues("example/repo") == (
        IssueSnapshot(
            42, "https://github.com/example/repo/issues/42", "<!-- tau:issue-kind=tep -->", ()
        ),
    )
