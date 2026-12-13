"""Test the read-only GitHub issue label plan."""

from __future__ import annotations

import json
import subprocess
from dataclasses import asdict
from pathlib import Path

import pytest

from tau.adapters.gh_pr import SubprocessGh
from tau.app.repo.issue_label import apply, plan
from tau.contracts.forge import Forge, IssueLabel, IssueLabelError, IssueLabelUpdate, IssueSnapshot
from tau.entrypoints.cli import main

_FIXTURE = (
    Path(__file__).resolve().parents[2] / "schemas/conformance/issue-labels/apply-catalog.json"
)


class _Forge(Forge):
    def __init__(self, labels: tuple[IssueLabel, ...]) -> None:
        self.labels = labels

    def list_issue_labels(self, repository: str) -> tuple[IssueLabel, ...]:
        assert repository == "example/project"
        return self.labels

    def create_issue_label(self, repository: str, label: IssueLabel) -> None:
        assert repository == "example/project"
        assert label.name not in {entry.name for entry in self.labels}
        self.labels += (label,)

    def update_issue_label(self, repository: str, change: IssueLabelUpdate) -> None:
        assert repository == "example/project"
        assert change.before in self.labels
        self.labels = tuple(
            change.after if label == change.before else label for label in self.labels
        )

    def create_issue(self, repository: str, title: str, body: str, label: str) -> IssueSnapshot:
        raise AssertionError("Catalog planning must never create issues.")

    def list_open_issues(self, repository: str) -> tuple[IssueSnapshot, ...]:
        raise AssertionError("Only the sweep may list repository issues.")

    def view_issue(self, repository: str, number: int) -> IssueSnapshot:
        raise AssertionError("Catalog planning must never read issues.")

    def add_issue_label(self, repository: str, number: int, label: str) -> tuple[str, ...]:
        raise AssertionError("Catalog provisioning must never change issue labels.")


def test_plan_matches_the_catalog_witness() -> None:
    fixture = json.loads(_FIXTURE.read_text())
    observed = tuple(IssueLabel(**item) for item in fixture["observed"])
    expected = tuple(IssueLabel(**item) for item in fixture["expected"])
    declarations = tuple(label for label in expected if label.name != "nit")

    result = plan("example/project", declarations, forge=_Forge(observed))

    assert result.repository == "example/project"
    assert result.create == (IssueLabel("miss", "b60205", "Recorded workflow failure"),)
    assert len(result.update) == 1
    assert result.update[0].before == IssueLabel("tep", "ffffff", "Proposal")
    assert result.update[0].after == IssueLabel("tep", "5319e7", "Tau Enhancement Proposal")
    assert result.unmanaged == (IssueLabel("nit", "c5def5", "Review follow-up"),)

    converged = plan("example/project", declarations, forge=_Forge(expected))
    assert converged.create == ()
    assert converged.update == ()
    assert converged.unchanged == declarations


def test_forge_reads_existing_labels_without_write() -> None:
    def run(args: list[str], **_options: object) -> subprocess.CompletedProcess[str]:
        assert args == [
            "gh",
            "api",
            "--paginate",
            "repos/example/project/labels",
            "--jq",
            ".[] | tojson",
        ]
        return subprocess.CompletedProcess(
            args, 0, '{"name":"help wanted","color":"008672","description":null}\n', ""
        )

    result = SubprocessGh(run=run).list_issue_labels("example/project")
    assert result == (IssueLabel("help wanted", "008672", ""),)


def test_duplicate_names_make_the_plan_ambiguous() -> None:
    declared = (IssueLabel("tep", "5319e7", "Proposal"), IssueLabel("TEP", "5319e7", "Proposal"))
    with pytest.raises(IssueLabelError, match="Duplicate issue label name"):
        plan("example/project", declared, forge=_Forge(()))


def test_bundled_declarations_match_the_closed_schema() -> None:
    root = _FIXTURE.parents[3]
    result = subprocess.run(
        [
            "cue",
            "vet",
            "schemas/issue-labels.cue",
            "py/tau/templates/issue-labels.json",
            "-d",
            "#IssueLabelDeclarations",
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_saved_plan_refuses_catalog_drift() -> None:
    label = IssueLabel("tep", "5319e7", "Proposal")
    forge = _Forge(())
    saved = json.loads(json.dumps(asdict(plan("example/project", (label,), forge=forge))))
    forge.labels = (IssueLabel("nit", "c5def5", "Concurrent change"),)

    with pytest.raises(IssueLabelError, match="generate a fresh plan"):
        apply(saved, (label,), forge=forge)

    assert forge.labels == (IssueLabel("nit", "c5def5", "Concurrent change"),)


def test_apply_saved_plan_converges_to_the_catalog_witness() -> None:
    fixture = json.loads(_FIXTURE.read_text())
    observed = tuple(IssueLabel(**item) for item in fixture["observed"])
    expected = tuple(IssueLabel(**item) for item in fixture["expected"])
    declarations = tuple(label for label in expected if label.name != "nit")
    forge = _Forge(observed)
    original = plan("example/project", declarations, forge=forge)
    saved = json.loads(json.dumps(asdict(original)))

    assert apply(saved, declarations, forge=forge) == original
    assert set(forge.labels) == set(expected)

    fresh = plan("example/project", declarations, forge=forge)
    assert fresh.create == ()
    assert fresh.update == ()
    assert apply(json.loads(json.dumps(asdict(fresh))), declarations, forge=forge) == fresh
    with pytest.raises(IssueLabelError, match="generate a fresh plan"):
        apply(saved, declarations, forge=forge)
    assert set(forge.labels) == set(expected)


def test_failed_write_leaves_a_recoverable_plan() -> None:
    class FailingForge(_Forge):
        def update_issue_label(self, repository: str, change: IssueLabelUpdate) -> None:
            raise IssueLabelError("GitHub rejected the update.")

    existing = IssueLabel("tep", "ffffff", "Proposal")
    declarations = (
        IssueLabel("adr", "1d76db", "Decision"),
        IssueLabel("tep", "5319e7", "Proposal"),
    )
    forge = FailingForge((existing,))
    saved = json.loads(json.dumps(asdict(plan("example/project", declarations, forge=forge))))

    with pytest.raises(
        IssueLabelError, match="Earlier changes may have landed; generate a fresh plan"
    ):
        apply(saved, declarations, forge=forge)

    remaining = plan("example/project", declarations, forge=forge)
    assert remaining.create == ()
    assert remaining.update == (IssueLabelUpdate(existing, declarations[1]),)
    assert remaining.unchanged == (declarations[0],)


def test_forge_encodes_update_path_and_metadata() -> None:
    def run(args: list[str], **_options: object) -> subprocess.CompletedProcess[str]:
        assert args == [
            "gh",
            "api",
            "--method",
            "PATCH",
            "repos/example/project/labels/help%20wanted",
            "-f",
            "new_name=Help wanted",
            "-f",
            "color=008672",
            "-f",
            "description=Review requested",
        ]
        return subprocess.CompletedProcess(args, 0, "", "")

    before = IssueLabel("help wanted", "ffffff", "")
    after = IssueLabel("Help wanted", "008672", "Review requested")
    SubprocessGh(run=run).update_issue_label("example/project", IssueLabelUpdate(before, after))


def test_cli_applies_its_saved_plan(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    label = IssueLabel("tep", "5319e7", "Proposal")
    forge = _Forge(())
    monkeypatch.setattr("tau.composition.forge", lambda: forge)
    monkeypatch.setattr("tau.entrypoints.cli.issue_label_declarations", lambda: (label,))

    with pytest.raises(SystemExit) as plan_exit:
        main(["repo", "issue-label", "plan", "example/project"])
    assert plan_exit.value.code == 0
    saved = tmp_path / "label-plan.json"
    saved.write_text(capsys.readouterr().out, encoding="utf-8")

    with pytest.raises(SystemExit) as apply_exit:
        main(["repo", "issue-label", "apply", str(saved)])
    assert apply_exit.value.code == 0
    assert forge.labels == (label,)
    assert json.loads(capsys.readouterr().out)["create"] == [asdict(label)]


def test_cli_reconciles_definitions_and_repeats_without_writes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    old = IssueLabel("tep", "ffffff", "Proposal")
    tep = IssueLabel("tep", "5319e7", "Tau Enhancement Proposal")
    adr = IssueLabel("adr", "1d76db", "Decision")
    unmanaged = IssueLabel("other", "123456", "Repository-specific")
    forge = _Forge((old, unmanaged))
    monkeypatch.setattr("tau.composition.forge", lambda: forge)
    monkeypatch.setattr("tau.entrypoints.cli.issue_label_declarations", lambda: (tep, adr))

    with pytest.raises(SystemExit) as checked:
        main(["repo", "issue-label", "sync", "example/project", "--check"])
    assert checked.value.code == 1
    assert json.loads(capsys.readouterr().out)["create"] == [asdict(adr)]
    assert forge.labels == (old, unmanaged)

    for expected_create, expected_update in (([asdict(adr)], 1), ([], 0)):
        with pytest.raises(SystemExit) as result:
            main(["repo", "issue-label", "sync", "example/project"])
        assert result.value.code == 0
        report = json.loads(capsys.readouterr().out)
        assert report["create"] == expected_create
        assert len(report["update"]) == expected_update
        assert set(forge.labels) == {tep, adr, unmanaged}
