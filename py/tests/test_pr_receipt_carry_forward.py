"""S-106: a PASS receipt carries forward across a rebase only when the PR's diff is byte-identical.

Real temp git repos drive the real ready gate; only GitHub is faked.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest
from test_pr_gate_model import FakeGh, FakePR, review_receipt

from tau.adapters.gh_pr import SubprocessGh
from tau.adapters.git_review import SubprocessChangeDiffs
from tau.app.pr import merge_stack_guarded, ready_pr_guarded


def _git(repo: Path, env: dict[str, str], *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(repo: Path, env: dict[str, str], name: str, text: str, message: str) -> str:
    (repo / name).write_text(text, encoding="utf-8")
    _git(repo, env, "add", name)
    _git(repo, env, "commit", "-q", "-m", message)
    return _git(repo, env, "rev-parse", "HEAD")


@dataclass
class Rebased:
    repo: Path
    reviewed: str
    base: str
    env: dict[str, str]


@pytest.fixture
def rebased(tmp_path: Path, git_env: dict[str, str]) -> Rebased:
    """A two-commit PR reviewed at `reviewed`, then cleanly rebased onto a moved main."""
    env = {
        **git_env,
        "GIT_AUTHOR_NAME": "Author",
        "GIT_AUTHOR_EMAIL": "author@example.com",
        "GIT_COMMITTER_NAME": "Author",
        "GIT_COMMITTER_EMAIL": "author@example.com",
    }
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, env, "init", "-q", "-b", "main")
    _commit(repo, env, "a.txt", "one\n", "base")
    _git(repo, env, "switch", "-q", "-c", "feat")
    _commit(repo, env, "a.txt", "one\ntwo\n", "feat 1")
    reviewed = _commit(repo, env, "b.txt", "bee\n", "feat 2")
    _git(repo, env, "switch", "-q", "main")
    base = _commit(repo, env, "c.txt", "sea\n", "main moves")
    _git(repo, env, "rebase", "-q", "main", "feat")
    return Rebased(repo=repo, reviewed=reviewed, base=base, env=env)


def _ready(state: Rebased, reviewed_field: str | None = None) -> int:
    head = _git(state.repo, state.env, "rev-parse", "feat")
    receipt = review_receipt(reviewed_field or state.reviewed)
    pr = FakePR(
        number=40,
        head_sha=head,
        base_sha=state.base,
        comments=[{"createdAt": "2026-12-10T01:00:00Z", "body": receipt}],
    )
    return ready_pr_guarded(
        40, gh=FakeGh({40: pr}), git=SubprocessChangeDiffs(state.repo, env=state.env)
    )


def _amend_feat_tip(state: Rebased, name: str, text: str) -> None:
    (state.repo / name).write_text(text, encoding="utf-8")
    _git(state.repo, state.env, "commit", "-q", "-a", "--amend", "--no-edit")


def test_clean_rebase_keeps_receipt_valid(rebased: Rebased) -> None:
    assert _git(rebased.repo, rebased.env, "rev-parse", "feat") != rebased.reviewed
    assert _ready(rebased) == 0


def test_one_char_change_after_rebase_needs_new_review(
    rebased: Rebased, capsys: pytest.CaptureFixture[str]
) -> None:
    _amend_feat_tip(rebased, "b.txt", "bea\n")
    assert _ready(rebased) == 1
    assert "needs a new review" in capsys.readouterr().err


def test_whitespace_only_change_after_rebase_needs_new_review(
    rebased: Rebased, capsys: pytest.CaptureFixture[str]
) -> None:
    _amend_feat_tip(rebased, "b.txt", "bee \n")
    assert _ready(rebased) == 1
    assert "needs a new review" in capsys.readouterr().err


def test_author_only_rewrite_keeps_receipt_valid(rebased: Rebased) -> None:
    other = {**rebased.env, "GIT_AUTHOR_NAME": "Other", "GIT_AUTHOR_EMAIL": "other@example.com"}
    _git(rebased.repo, other, "commit", "-q", "--amend", "--no-edit", "--reset-author")
    assert _ready(rebased) == 0


def test_reviewed_commit_missing_locally_is_fetched_by_full_sha(
    rebased: Rebased, tmp_path: Path
) -> None:
    _git(rebased.repo, rebased.env, "config", "uploadpack.allowAnySHA1InWant", "true")
    _git(rebased.repo, rebased.env, "tag", "reviewed", rebased.reviewed)
    clone = tmp_path / "clone"
    _git(tmp_path, rebased.env, "clone", "-q", "--no-tags", f"file://{rebased.repo}", str(clone))
    missing = subprocess.run(
        ["git", "cat-file", "-e", f"{rebased.reviewed}^{{commit}}"],
        cwd=clone,
        env=rebased.env,
        check=False,
    )
    assert missing.returncode != 0
    assert _ready(Rebased(clone, rebased.reviewed, rebased.base, rebased.env)) == 0


def test_newer_fail_receipt_at_old_head_is_not_carried_forward(rebased: Rebased) -> None:
    head = _git(rebased.repo, rebased.env, "rev-parse", "feat")
    pr = FakePR(
        number=41,
        head_sha=head,
        base_sha=rebased.base,
        is_draft=False,
        comments=[
            {"createdAt": "2026-12-10T01:00:00Z", "body": review_receipt(rebased.reviewed)},
            {
                "createdAt": "2026-12-10T02:00:00Z",
                "body": review_receipt(rebased.reviewed, verdict="FAIL"),
            },
        ],
    )
    gh = FakeGh({41: pr})
    assert (
        merge_stack_guarded(41, gh=gh, git=SubprocessChangeDiffs(rebased.repo, env=rebased.env))
        == 1
    )
    assert pr.merged_sha is None


def test_short_sha_receipt_is_not_carried_forward(rebased: Rebased) -> None:
    assert _ready(rebased, reviewed_field=rebased.reviewed[:7]) == 1


def test_subprocess_gh_view_pr_requests_base_ref_oid() -> None:
    seen: list[list[str]] = []

    def fake_run(argv: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout="{}", stderr="")

    SubprocessGh(run=fake_run).view_pr(40)
    assert "baseRefOid" in seen[0][seen[0].index("--json") + 1].split(",")


def test_dropping_a_leading_commit_needs_new_review(
    rebased: Rebased, capsys: pytest.CaptureFixture[str]
) -> None:
    _git(rebased.repo, rebased.env, "rebase", "-q", "--onto", "main", "feat~1", "feat")
    assert _ready(rebased) == 1
    assert "needs a new review" in capsys.readouterr().err


def _stacked(tmp_path: Path, env: dict[str, str]) -> tuple[Path, str, str]:
    """main <- lower (2 commits) <- feat (2 commits); returns repo, reviewed feat, lower head."""
    repo = tmp_path / "stack"
    repo.mkdir()
    _git(repo, env, "init", "-q", "-b", "main")
    _commit(repo, env, "a.txt", "one\n", "base")
    _git(repo, env, "switch", "-q", "-c", "lower")
    _commit(repo, env, "l.txt", "l1\n", "lower 1")
    lower = _commit(repo, env, "l.txt", "l1\nl2\n", "lower 2")
    _git(repo, env, "switch", "-q", "-c", "feat")
    _commit(repo, env, "f.txt", "f1\n", "feat 1")
    reviewed = _commit(repo, env, "f.txt", "f1\nf2\n", "feat 2")
    return repo, reviewed, lower


def _ready_at(repo: Path, env: dict[str, str], reviewed: str, base: str) -> int:
    head = _git(repo, env, "rev-parse", "feat")
    pr = FakePR(
        number=42,
        head_sha=head,
        base_sha=base,
        comments=[{"createdAt": "2026-12-10T01:00:00Z", "body": review_receipt(reviewed)}],
    )
    return ready_pr_guarded(42, gh=FakeGh({42: pr}), git=SubprocessChangeDiffs(repo, env=env))


def test_lower_layer_rebased_unchanged_keeps_receipt_valid(
    rebased: Rebased, tmp_path: Path
) -> None:
    repo, reviewed, lower = _stacked(tmp_path, rebased.env)
    _git(repo, rebased.env, "switch", "-q", "main")
    _commit(repo, rebased.env, "c.txt", "sea\n", "main moves")
    _git(repo, rebased.env, "rebase", "-q", "main", "lower")
    new_lower = _git(repo, rebased.env, "rev-parse", "lower")
    _git(repo, rebased.env, "rebase", "-q", "--onto", new_lower, lower, "feat")
    assert _ready_at(repo, rebased.env, reviewed, new_lower) == 0


def test_squash_merged_lower_layer_keeps_receipt_valid(rebased: Rebased, tmp_path: Path) -> None:
    repo, reviewed, lower = _stacked(tmp_path, rebased.env)
    _git(repo, rebased.env, "switch", "-q", "main")
    _git(repo, rebased.env, "merge", "-q", "--squash", "lower")
    _git(repo, rebased.env, "commit", "-q", "-m", "lower (#1)")
    main = _git(repo, rebased.env, "rev-parse", "main")
    _git(repo, rebased.env, "rebase", "-q", "--onto", "main", lower, "feat")
    assert _ready_at(repo, rebased.env, reviewed, main) == 0
