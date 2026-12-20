"""Tests for the diff-hunk-verified fix-claim guardrail (#652)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tau.app import pr as pr_app
from tau.domain.pr_gate import verify_fix_claim
from tau.entrypoints.cli import main
from tau.testing.fakes.git import Committed, FakeGit


def test_verify_fix_claim_passes_with_matching_sha_and_modified_files() -> None:
    claim = (
        "Fixed the race condition in `py/tau/domain/pr_gate.py:42` and "
        "added coverage in py/tests/test_pr_fix_claim.py (commit deadbee)."
    )
    errors = verify_fix_claim(
        claim,
        commit_sha="deadbeef1234567890abcdef1234567890abcdef",
        changed_files=("py/tau/domain/pr_gate.py", "py/tests/test_pr_fix_claim.py"),
    )
    assert errors == []


def test_verify_fix_claim_rejects_missing_or_mismatched_commit_sha() -> None:
    claim = "Fixed `py/tau/domain/pr_gate.py` in commit 1111111."
    errors = verify_fix_claim(
        claim,
        commit_sha="deadbeef1234567890abcdef1234567890abcdef",
        changed_files=("py/tau/domain/pr_gate.py",),
    )
    assert any("does not cite commit deadbeef1234" in err for err in errors)


def test_verify_fix_claim_rejects_claim_without_any_modified_file() -> None:
    claim = "Addressed all review blockers in deadbeef."
    errors = verify_fix_claim(
        claim,
        commit_sha="deadbeef1234567890abcdef1234567890abcdef",
        changed_files=("py/tau/domain/pr_gate.py",),
    )
    assert any("does not cite any file modified in commit" in err for err in errors)


def test_verify_fix_claim_flags_cited_file_not_modified_in_commit() -> None:
    claim = (
        "Fixed blockers in `py/tau/domain/pr_gate.py` and `py/tau/app/pr/__init__.py` "
        "(commit deadbeef)."
    )
    errors = verify_fix_claim(
        claim,
        commit_sha="deadbeef1234567890abcdef1234567890abcdef",
        changed_files=("py/tau/domain/pr_gate.py",),
    )
    assert len(errors) == 1
    assert "py/tau/app/pr/__init__.py" in errors[0]
    assert "was not modified in commit" in errors[0]


def test_verify_fix_claim_ignores_urls_and_normalizes_leading_dot_slash() -> None:
    claim = (
        "See https://github.com/e0da/tau/issues/652 — updated `./py/tau/domain/pr_gate.py#L10-L20` "
        "in deadbeef."
    )
    errors = verify_fix_claim(
        claim,
        commit_sha="deadbeef1234567890abcdef1234567890abcdef",
        changed_files=("py/tau/domain/pr_gate.py",),
    )
    assert errors == []


def test_pr_check_app_action_verifies_fix_claim_via_git_port(
    capsys: pytest.CaptureFixture[str],
) -> None:
    git = FakeGit((Committed("fix: gate", files={"py/tau/domain/pr_gate.py": "ok\n"}),))
    commit_sha = "0" * 40

    ok_rc = pr_app.check(
        fix_claim="Fixed `py/tau/domain/pr_gate.py` in 0000000.",
        commit=commit_sha,
        git=git,
    )
    assert ok_rc == 0

    bad_rc = pr_app.check(
        fix_claim="Fixed `py/tau/other.py` in 0000000.",
        commit=commit_sha,
        git=git,
    )
    assert bad_rc == 1
    assert "py/tau/other.py" in capsys.readouterr().err


def test_cli_pr_check_fix_claim_file_requires_commit_and_existing_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "missing.md"
    with pytest.raises(SystemExit) as exc_missing:
        main(["pr", "check", "--fix-claim-file", str(missing), "--commit", "deadbeef"])
    assert exc_missing.value.code == 2
    assert "--fix-claim-file not found" in capsys.readouterr().err

    claim_file = tmp_path / "claim.md"
    claim_file.write_text("Fixed `py/tau/domain/pr_gate.py` in deadbeef.\n", encoding="utf-8")
    with pytest.raises(SystemExit) as exc_commit:
        main(["pr", "check", "--fix-claim-file", str(claim_file)])
    assert exc_commit.value.code == 2
    assert "--commit is required" in capsys.readouterr().err
