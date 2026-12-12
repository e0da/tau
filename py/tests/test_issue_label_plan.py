"""Test the read-only GitHub issue label plan."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tau.adapters.gh_pr import SubprocessGh
from tau.app.repo.issue_label import plan
from tau.contracts.forge import IssueLabel, IssueLabelError

_FIXTURE = (
    Path(__file__).resolve().parents[2] / "schemas/conformance/issue-labels/apply-catalog.json"
)


class _Forge:
    def __init__(self, labels: tuple[IssueLabel, ...]) -> None:
        self.labels = labels

    def list_issue_labels(self, repository: str) -> tuple[IssueLabel, ...]:
        assert repository == "example/project"
        return self.labels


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
