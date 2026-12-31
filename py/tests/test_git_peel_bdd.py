"""BDD acceptance tests for `tau git peel {new,fix,sync,status}`."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from pytest_bdd import given, parsers, scenarios, then, when

from tau.adapters.peel_git.cli import CliGitPeel
from tau.adapters.process.subprocess import SubprocessProcess
from tau.app.git import peel as peel_app
from tau.contracts.peel_git import PeelStatus

scenarios("features/git_peel.feature")


def _clean_git_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args],
        cwd=repo,
        env=_clean_git_env(),
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def _port(repo: Path) -> CliGitPeel:
    return CliGitPeel(SubprocessProcess(_clean_git_env), repo)


@given(
    'a git repository with a spike trunk changing "a.txt" and "b.txt"',
    target_fixture="repo",
)
def git_repo_with_spike(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "base.txt").write_text("base\n")
    _git(repo, "add", "base.txt")
    _git(repo, "commit", "-m", "chore: initial")
    _git(repo, "switch", "-c", "spike")
    (repo / "a.txt").write_text("a-v1\n")
    (repo / "b.txt").write_text("b-v1\n")
    _git(repo, "add", "a.txt", "b.txt")
    _git(repo, "commit", "-m", "wip: spike")
    return repo


@given(
    parsers.parse(
        'I peel "{branch}" from "{trunk}" onto "{base}" for paths "{path}" with message "{msg}"'
    )
)
@when(
    parsers.parse(
        'I peel "{branch}" from "{trunk}" onto "{base}" for paths "{path}" with message "{msg}"'
    )
)
def do_peel_new(repo: Path, branch: str, trunk: str, base: str, path: str, msg: str) -> None:
    peel_app.new(
        peel_git=_port(repo),
        branch=branch,
        paths=(path,),
        message=msg,
        trunk=trunk,
        base=base,
    )


@given(parsers.parse('I edit "{path}" to "{content}" on "{branch}"'))
def edit_file_on_branch(repo: Path, path: str, content: str, branch: str) -> None:
    _git(repo, "switch", branch)
    (repo / path).write_text(f"{content}\n")
    _git(repo, "add", path)
    _git(repo, "commit", "-m", f"fix: update {path}")


@when(parsers.parse('I fix "{branch}" from "{trunk}" for paths "{path}"'))
def do_peel_fix(repo: Path, branch: str, trunk: str, path: str) -> None:
    peel_app.fix(peel_git=_port(repo), branch=branch, paths=(path,), trunk=trunk)


@given(parsers.parse('I record the current tip of "{branch}"'), target_fixture="prior_tip")
def record_prior_tip(repo: Path, branch: str) -> str:
    return _git(repo, "rev-parse", branch)


@then(parsers.parse('the recorded tip is the parent of "{branch}"'))
def prior_tip_is_parent(repo: Path, branch: str, prior_tip: str) -> None:
    assert _git(repo, "rev-parse", f"{branch}^") == prior_tip


@given(parsers.parse('"{branch}" is squash-merged into "{base}"'))
def squash_merge(repo: Path, branch: str, base: str) -> None:
    _git(repo, "switch", base)
    _git(repo, "merge", "--squash", branch)
    _git(repo, "commit", "-m", f"feat: squash {branch}")


@when(parsers.parse('I sync "{trunk}" onto "{base}" after "{top_merged}"'))
def do_peel_sync(repo: Path, trunk: str, base: str, top_merged: str) -> None:
    peel_app.sync(peel_git=_port(repo), top_merged_peel=top_merged, trunk=trunk, base=base)


@when(
    parsers.parse('I inspect peel status for "{trunk}" against "{base}"'),
    target_fixture="status_result",
)
def do_peel_status(repo: Path, trunk: str, base: str) -> PeelStatus:
    return peel_app.status(peel_git=_port(repo), trunk=trunk, base=base)


@then(parsers.parse('branch "{branch}" contains "{present}" from the spike and not "{absent}"'))
def check_branch_files(repo: Path, branch: str, present: str, absent: str) -> None:
    files = set(_git(repo, "ls-tree", "-r", "--name-only", branch).splitlines())
    assert present in files
    assert absent not in files


@then(parsers.parse('branch "{branch}" contains "{first}" and "{second}" from the spike'))
def check_branch_both_files(repo: Path, branch: str, first: str, second: str) -> None:
    files = set(_git(repo, "ls-tree", "-r", "--name-only", branch).splitlines())
    assert first in files
    assert second in files


@then(parsers.parse('branch "{branch}" still has the full spike tree for "{first}" and "{second}"'))
def check_full_tree(repo: Path, branch: str, first: str, second: str) -> None:
    assert _git(repo, "show", f"{branch}:{first}") == "a-v1"
    assert _git(repo, "show", f"{branch}:{second}") == "b-v1"


@then(parsers.parse('"{ancestor}" is an ancestor of "{descendant}"'))
def check_ancestor(repo: Path, ancestor: str, descendant: str) -> None:
    done = subprocess.run(
        ["git", "merge-base", "--is-ancestor", ancestor, descendant],
        cwd=repo,
        env=_clean_git_env(),
        check=False,
    )
    assert done.returncode == 0


@then(parsers.parse('branch "{branch}" has "{path}" equal to "{expected}"'))
def check_file_content(repo: Path, branch: str, path: str, expected: str) -> None:
    assert _git(repo, "show", f"{branch}:{path}") == expected


@then(parsers.parse('the status reports "{peel}" in the peel chain and "{path}" as remaining'))
def check_status(status_result: PeelStatus, peel: str, path: str) -> None:
    assert peel in status_result.peels
    assert path in status_result.remaining_paths
