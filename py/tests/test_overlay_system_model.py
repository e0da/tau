"""End-to-end tests for overlay checkouts without schemas/system_model.cue (#838)."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tau import composition
from tau.adapters import gh_app
from tau.adapters.system_model.repo_extractor import RepoSystemModelExtractor
from tau.contracts.pr import PullRequest, Review
from tau.contracts.system_model import SystemModelNotFoundError
from tau.domain.attack_lenses import FalsificationEvidence
from tau.domain.verdict_record import (
    VERDICT_RECORD_VERSION,
    Axis12Check,
    ModelEvidenceChecklist,
    VerdictRecord,
    pr_body_digest,
    render_verdict_record_block,
)
from tau.entrypoints.cli import main as cli_main
from tau.testing.fakes.git import FakeGit

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_REPO = "example-org/sample-overlay"
HEAD_SHA = "b" * 40
REVIEW_TOKEN = "ghs_overlay_review_token"  # noqa: S105

VALID_PR_BODY = (
    "As a **maintainer**, I can **run tau pr commands in overlay checkouts**, "
    "so that **overlay PRs do not crash on missing schemas/system_model.cue**.\n\n"
    "## Verification\n\n- **Passing checks (Green):** `mise run check`\n\n"
    "## Defenses\n\n- Defense: none added\n\n"
    "## Principles Cited\n\n- **Prove It Works:** verified end-to-end.\n"
)


def _make_overlay_repo(root: Path, *, origin_repo: str = SAMPLE_REPO) -> Path:
    """Create a real overlay git checkout with overlay CUE schemas and no system_model.cue."""
    overlay = root / "sample-overlay"
    overlay.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(overlay)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(overlay),
            "remote",
            "add",
            "origin",
            f"https://github.com/{origin_repo}.git",
        ],
        check=True,
    )
    schemas = overlay / "schemas"
    schemas.mkdir(parents=True)
    (schemas / "assurance.cue").write_text(
        "package schemas\n\noverlay_policy: #AssurancePolicy & {}\n",
        encoding="utf-8",
    )
    return overlay


def _make_broken_model_repo(root: Path) -> Path:
    """Create a checkout declaring a syntactically broken schemas/system_model.cue."""
    broken = root / "broken-model-repo"
    (broken / ".git").mkdir(parents=True)
    schemas = broken / "schemas"
    schemas.mkdir(parents=True)
    (schemas / "system_model.cue").write_text(
        "package schemas\nsystem_model: { broken_field: #UndefinedRef }\n",
        encoding="utf-8",
    )
    return broken


def _verdict_body(*, pr_number: int = 42, pr_body: str = VALID_PR_BODY) -> str:
    return "Reviewer: e0da-review[bot]\n\n" + render_verdict_record_block(
        VerdictRecord(
            schema_version=VERDICT_RECORD_VERSION,
            pr_number=pr_number,
            head_sha=HEAD_SHA,
            reviewer="e0da-review[bot]",
            reviewer_harness="cold-review",
            verdict="APPROVE",
            pr_body_sha256=pr_body_digest(pr_body),
            axis_1_2=Axis12Check(checked=True, summary="Checked."),
            model_evidence_checklist=ModelEvidenceChecklist(
                model_checked=True,
                tests_verified=True,
                negative_controls_verified=True,
            ),
            axis_3_falsification=FalsificationEvidence(verdict="pass"),
            unresolved_blockers=0,
        )
    )


def _make_draft_pr(pr_number: int = 42) -> PullRequest:
    verdict = _verdict_body(pr_number=pr_number)
    return PullRequest(
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=True,
        merge_state_status="DRAFT",
        mergeable="MERGEABLE",
        review_decision="APPROVED",
        unresolved_threads=0,
        reviews=(
            {
                "author": {"login": "e0da-review[bot]"},
                "state": "COMMENTED",
                "body": verdict,
                "commit": {"oid": HEAD_SHA},
                "submittedAt": "2026-12-10T01:00:00Z",
            },
        ),
        status_check_rollup=(
            {
                "__typename": "CheckRun",
                "name": "Repo Checks",
                "workflowName": "CI",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "startedAt": "2026-12-10T01:00:00Z",
            },
            {
                "__typename": "CheckRun",
                "name": "tau / review",
                "workflowName": "",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "startedAt": "2026-12-10T01:00:00Z",
                "headSha": HEAD_SHA,
                "output": {"summary": verdict},
            },
        ),
        body=VALID_PR_BODY,
        files=({"path": "docs/notes.md"},),
    )


class _RecordingForge:
    def __init__(self, pr: PullRequest) -> None:
        self._pr = pr
        self.marked_ready: list[int] = []
        self.merged: list[int] = []

    def view_pr(self, pr_number: int) -> PullRequest:
        return self._pr

    def stack_prs(self, pr_number: int) -> list[int]:
        return [pr_number]

    def reviews(self, pr_number: int) -> list[Review]:
        return []

    def approve(self, pr_number: int, *, head_sha: str, body: str) -> int:
        return 0

    def mark_ready(self, pr_number: int) -> int:
        self.marked_ready.append(pr_number)
        return 0

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        self.merged.append(pr_number)
        return 0


def _install_fake_gh(tmp_path: Path, *, repo: str = SAMPLE_REPO) -> tuple[Path, Path]:
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir(exist_ok=True)
    log_path = tmp_path / "gh_calls.jsonl"
    pr_json = json.dumps(
        {
            "body": VALID_PR_BODY,
            "user": {"login": "sample-author"},
            "head": {"sha": HEAD_SHA},
            "base": {"ref": "main"},
            "draft": True,
        }
    )
    files_ndjson = json.dumps({"filename": "docs/notes.md"}) + "\n"
    script = f"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

log_path = Path({str(log_path)!r})
argv = sys.argv[1:]
with log_path.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({{"argv": argv, "gh_token": os.environ.get("GH_TOKEN")}}) + "\\n")

if argv == ["api", "repos/{repo}/pulls/42"]:
    sys.stdout.write({pr_json!r})
    raise SystemExit(0)
if (
    len(argv) >= 3
    and argv[0] == "api"
    and argv[1] == "--paginate"
    and argv[2] == "repos/{repo}/pulls/42/files?per_page=100"
):
    sys.stdout.write({files_ndjson!r})
    raise SystemExit(0)
if argv[:4] == ["api", "-X", "POST", "repos/{repo}/pulls/42/reviews"]:
    sys.stdout.write(json.dumps({{"id": 8001}}))
    raise SystemExit(0)
if argv[:4] == ["api", "-X", "POST", "repos/{repo}/check-runs"]:
    sys.stdout.write(json.dumps({{"id": 9001}}))
    raise SystemExit(0)
sys.stderr.write(f"unexpected fake gh argv: {{argv!r}}\\n")
raise SystemExit(99)
"""
    gh_bin = bin_dir / "gh"
    gh_bin.write_text(script, encoding="utf-8")
    gh_bin.chmod(gh_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return bin_dir, log_path


def _read_gh_log(log_path: Path) -> list[dict[str, Any]]:
    if not log_path.exists():
        return []
    return [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]


def _fixed_review_token(_repo: str | None = None) -> str:
    return REVIEW_TOKEN


def _install_ready_stubs(
    monkeypatch: pytest.MonkeyPatch,
    *,
    forge: _RecordingForge,
    authority_mode: str,
) -> None:
    def _forge(**_: object) -> _RecordingForge:
        return forge

    monkeypatch.setattr(composition, "pr_authority_mode", lambda: authority_mode)
    monkeypatch.setattr(composition, "pr_body_profile", lambda: "software_pr")
    monkeypatch.setattr(composition, "pr_forge", _forge)
    monkeypatch.setattr(composition, "git", lambda: FakeGit(()))
    monkeypatch.setattr(composition, "pr_integrator_principal", lambda: None)


def test_cli_pr_ready_succeeds_from_overlay_checkout_without_system_model(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Positive: `tau pr ready` in three_principal mode succeeds from an overlay checkout."""
    overlay = _make_overlay_repo(tmp_path)
    forge = _RecordingForge(_make_draft_pr(42))
    monkeypatch.chdir(overlay)
    _install_ready_stubs(monkeypatch, forge=forge, authority_mode="three_principal")

    with pytest.raises(SystemExit) as exc:
        cli_main(["pr", "ready", "--repo", SAMPLE_REPO, "42"])
    assert exc.value.code == 0, capsys.readouterr().err
    assert forge.marked_ready == [42]


def test_negative_mismatched_repo_and_non_git_cwd_fail_closed_for_ready_and_review(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Pass 2 regression (#839): targeting e0da/tau from /tmp or overlay checkout fails closed."""
    non_git = tmp_path / "not-a-git-dir"
    non_git.mkdir()
    overlay = _make_overlay_repo(tmp_path, origin_repo=SAMPLE_REPO)
    bin_dir, log_path = _install_fake_gh(tmp_path, repo="e0da/tau")
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    monkeypatch.setattr(gh_app, "review_token", _fixed_review_token)

    for label, workdir in (("non_git", non_git), ("mismatched_overlay", overlay)):
        forge = _RecordingForge(_make_draft_pr(42))
        _install_ready_stubs(monkeypatch, forge=forge, authority_mode="three_principal")
        monkeypatch.chdir(workdir)

        with pytest.raises(SystemExit) as ready_exc:
            cli_main(["pr", "ready", "--repo", "e0da/tau", "42"])
        assert ready_exc.value.code == 1, f"expected fail-closed ready for {label}"
        assert forge.marked_ready == [], f"must not mark ready for {label}"
        err = capsys.readouterr().err
        assert "schemas/system_model.cue" in err, err
        assert "e0da/tau" in err, err

        before_calls = len(_read_gh_log(log_path))
        with pytest.raises(SystemExit) as review_exc:
            cli_main(
                [
                    "pr",
                    "review",
                    "create",
                    "--repo",
                    "e0da/tau",
                    "--pr",
                    "42",
                    "--commit-id",
                    HEAD_SHA,
                    "--event",
                    "APPROVE",
                    "--check-run",
                    "--body",
                    _verdict_body(pr_number=42),
                ]
            )
        assert review_exc.value.code == 1, f"expected fail-closed review for {label}"
        review_err = capsys.readouterr().err
        assert "schemas/system_model.cue" in review_err, review_err
        assert "e0da/tau" in review_err, review_err
        new_calls = _read_gh_log(log_path)[before_calls:]
        assert not any(c["argv"][:3] == ["api", "-X", "POST"] for c in new_calls), new_calls


def test_cli_pr_review_create_succeeds_from_overlay_checkout_without_system_model(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Positive: `tau pr review create` in three_principal mode succeeds in an overlay checkout."""
    overlay = _make_overlay_repo(tmp_path)
    bin_dir, log_path = _install_fake_gh(tmp_path)
    monkeypatch.chdir(overlay)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    monkeypatch.setattr(composition, "pr_authority_mode", lambda: "three_principal")
    monkeypatch.setattr(gh_app, "review_token", _fixed_review_token)

    with pytest.raises(SystemExit) as exc:
        cli_main(
            [
                "pr",
                "review",
                "create",
                "--repo",
                SAMPLE_REPO,
                "--pr",
                "42",
                "--commit-id",
                HEAD_SHA,
                "--event",
                "APPROVE",
                "--check-run",
                "--body",
                _verdict_body(pr_number=42),
            ]
        )
    assert exc.value.code == 0, capsys.readouterr().err
    calls = _read_gh_log(log_path)
    assert len(calls) == 4
    assert calls[2]["argv"][:4] == ["api", "-X", "POST", f"repos/{SAMPLE_REPO}/pulls/42/reviews"]
    assert "event=COMMENT" in calls[2]["argv"]
    assert calls[3]["argv"][:4] == ["api", "-X", "POST", f"repos/{SAMPLE_REPO}/check-runs"]


def test_negative_broken_system_model_cue_still_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Negative control (a): a repo with a broken schemas/system_model.cue fails closed loudly."""
    broken = _make_broken_model_repo(tmp_path)
    forge = _RecordingForge(_make_draft_pr(42))
    bin_dir, log_path = _install_fake_gh(tmp_path)
    monkeypatch.chdir(broken)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    _install_ready_stubs(monkeypatch, forge=forge, authority_mode="three_principal")
    monkeypatch.setattr(gh_app, "review_token", _fixed_review_token)

    extractor = RepoSystemModelExtractor(process=composition.process())
    with pytest.raises(RuntimeError, match="#UndefinedRef"):
        extractor.load_model()

    with pytest.raises(SystemExit) as ready_exc:
        cli_main(["pr", "ready", "42"])
    assert ready_exc.value.code == 1
    assert "#UndefinedRef" in capsys.readouterr().err
    assert forge.marked_ready == []

    with pytest.raises(SystemExit) as review_exc:
        cli_main(
            [
                "pr",
                "review",
                "create",
                "--repo",
                SAMPLE_REPO,
                "--pr",
                "42",
                "--commit-id",
                HEAD_SHA,
                "--event",
                "APPROVE",
                "--check-run",
                "--body",
                _verdict_body(pr_number=42),
            ]
        )
    assert review_exc.value.code == 1
    assert "#UndefinedRef" in capsys.readouterr().err
    assert len(_read_gh_log(log_path)) == 2


def test_negative_review_quorum_fails_closed_from_overlay_without_system_model(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Negative control (b): review_quorum fails closed when schemas/system_model.cue is absent."""
    overlay = _make_overlay_repo(tmp_path)
    forge = _RecordingForge(_make_draft_pr(42))
    bin_dir, log_path = _install_fake_gh(tmp_path)
    monkeypatch.chdir(overlay)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    _install_ready_stubs(monkeypatch, forge=forge, authority_mode="review_quorum")
    monkeypatch.setattr(gh_app, "review_token", _fixed_review_token)

    with pytest.raises(SystemExit) as exc:
        cli_main(["pr", "ready", "42"])
    assert exc.value.code == 1
    assert forge.marked_ready == []
    assert "schemas/system_model.cue" in capsys.readouterr().err

    with pytest.raises(SystemExit) as review_exc:
        cli_main(
            [
                "pr",
                "review",
                "create",
                "--repo",
                SAMPLE_REPO,
                "--pr",
                "42",
                "--commit-id",
                HEAD_SHA,
                "--event",
                "APPROVE",
                "--authority-mode",
                "review_quorum",
                "--body",
                _verdict_body(pr_number=42),
            ]
        )
    assert review_exc.value.code == 1
    assert "schemas/system_model.cue" in capsys.readouterr().err
    assert len(_read_gh_log(log_path)) == 2


def test_negative_model_commands_and_nested_overlay_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Negative control (c/d): missing model raises SystemModelNotFoundError at .git boundary."""
    parent_schemas = tmp_path / "schemas"
    parent_schemas.mkdir()
    (parent_schemas / "system_model.cue").write_text("package schemas\n", encoding="utf-8")
    nested_overlay = _make_overlay_repo(tmp_path)
    monkeypatch.chdir(nested_overlay)

    extractor = RepoSystemModelExtractor(process=composition.process())
    with pytest.raises(SystemModelNotFoundError, match=r"schemas/system_model\.cue"):
        extractor.load_model()

    with pytest.raises(SystemModelNotFoundError, match=r"schemas/system_model\.cue"):
        cli_main(["model", "status"])


def test_positive_repo_with_system_model_loads_normally() -> None:
    """Positive control (e): a repo declaring schemas/system_model.cue still loads normally."""
    extractor = RepoSystemModelExtractor(process=composition.process())
    model = extractor.load_model(repo_root=REPO_ROOT)
    assert "review_policy.default_managed" in model.review_policies


def _make_ready_clean_pr(pr_number: int = 42) -> PullRequest:
    base = _make_draft_pr(pr_number)
    return PullRequest(
        base_ref_name=base.base_ref_name,
        head_ref_oid=base.head_ref_oid,
        is_draft=False,
        merge_state_status="CLEAN",
        mergeable="MERGEABLE",
        review_decision="APPROVED",
        unresolved_threads=0,
        reviews=base.reviews,
        status_check_rollup=base.status_check_rollup,
        body=base.body,
        files=base.files,
    )


def _git(repo: Path, *args: str) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    subprocess.run(["git", "-C", str(repo), *args], check=True, env=env, capture_output=True)


def _make_tracked_model_repo(root: Path, name: str, *, origin_repo: str = "e0da/tau") -> Path:
    repo = root / name
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "remote", "add", "origin", f"https://github.com/{origin_repo}.git")
    schemas = repo / "schemas"
    schemas.mkdir()
    (schemas / "system_model.cue").write_text(
        "package schemas\nsystem_model: {}\n", encoding="utf-8"
    )
    _git(repo, "add", "schemas/system_model.cue")
    _git(repo, "commit", "-q", "-m", "chore: track system model")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    return repo


def test_pass3_positive_overlay_succeeds_across_all_four_pr_gates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Positive: legitimate matching overlay succeeds across ready, ready-guard, merge, review."""
    overlay = _make_overlay_repo(tmp_path, origin_repo=SAMPLE_REPO)
    monkeypatch.chdir(overlay)
    monkeypatch.delenv("GH_REPO", raising=False)
    monkeypatch.delenv("GIT_DIR", raising=False)

    # 1. ready
    ready_forge = _RecordingForge(_make_draft_pr(42))
    _install_ready_stubs(monkeypatch, forge=ready_forge, authority_mode="three_principal")
    with pytest.raises(SystemExit) as ready_exc:
        cli_main(["pr", "ready", "--repo", SAMPLE_REPO, "42"])
    assert ready_exc.value.code == 0, capsys.readouterr().err
    assert ready_forge.marked_ready == [42]

    # 2. check --ready-guard
    guard_forge = _RecordingForge(_make_ready_clean_pr(42))
    monkeypatch.setattr(composition, "pr_authority_mode", lambda: "three_principal")
    monkeypatch.setattr(composition, "pr_body_profile", lambda: "software_pr")
    from tau.app import pr as pr_app

    rc_guard = pr_app.check(
        42,
        ready_guard=True,
        repo=SAMPLE_REPO,
        gh=guard_forge,
        git=FakeGit(()),
        system_model=composition.system_model(),
    )
    assert rc_guard == 0, capsys.readouterr().err

    # 3. merge
    merge_forge = _RecordingForge(_make_ready_clean_pr(42))
    _install_ready_stubs(monkeypatch, forge=merge_forge, authority_mode="three_principal")
    with pytest.raises(SystemExit) as merge_exc:
        cli_main(["pr", "merge", "42"])
    assert merge_exc.value.code == 0, capsys.readouterr().err
    assert merge_forge.merged == [42]

    # 4. review create
    bin_dir, log_path = _install_fake_gh(tmp_path, repo=SAMPLE_REPO)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    monkeypatch.setattr(gh_app, "review_token", _fixed_review_token)
    with pytest.raises(SystemExit) as review_exc:
        cli_main(
            [
                "pr",
                "review",
                "create",
                "--repo",
                SAMPLE_REPO,
                "--pr",
                "42",
                "--commit-id",
                HEAD_SHA,
                "--event",
                "APPROVE",
                "--check-run",
                "--body",
                _verdict_body(pr_number=42),
            ]
        )
    assert review_exc.value.code == 0, capsys.readouterr().err
    assert len(_read_gh_log(log_path)) == 4


def test_pass3_negative_deleted_sparse_branch_removed_and_broken_symlink_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Pass 3 B1: tracked/deleted/sparse/branch-removed/broken-symlink system_model fails closed."""
    monkeypatch.delenv("GH_REPO", raising=False)
    monkeypatch.delenv("GIT_DIR", raising=False)

    # (a) Dirty deletion: rm schemas/system_model.cue
    dirty_del = _make_tracked_model_repo(tmp_path, "dirty-del")
    (dirty_del / "schemas" / "system_model.cue").unlink()

    # (b) Sparse checkout omitting schemas/system_model.cue
    sparse_src = _make_tracked_model_repo(tmp_path, "sparse-src")
    sparse_dst = tmp_path / "sparse-dst"
    subprocess.run(
        ["git", "clone", "-q", "--no-checkout", str(sparse_src), str(sparse_dst)],
        check=True,
    )
    _git(sparse_dst, "remote", "set-url", "origin", "https://github.com/e0da/tau.git")
    _git(sparse_dst, "sparse-checkout", "init", "--cone")
    _git(sparse_dst, "sparse-checkout", "set", "docs")
    _git(sparse_dst, "checkout", "-q", "main")
    assert not (sparse_dst / "schemas" / "system_model.cue").exists()

    # (c) Branch deletion: git rm + commit while origin/main still tracks it
    branch_del = _make_tracked_model_repo(tmp_path, "branch-del")
    _git(branch_del, "checkout", "-q", "-b", "drop-model")
    _git(branch_del, "rm", "-q", "schemas/system_model.cue")
    _git(branch_del, "commit", "-q", "-m", "chore: remove model on branch")

    # (d1) Broken symlink at schemas/system_model.cue
    broken_link = _make_overlay_repo(tmp_path / "link-wrap", origin_repo=SAMPLE_REPO)
    (broken_link / "schemas" / "system_model.cue").symlink_to(tmp_path / "does-not-exist.cue")

    # (d2) Directory at schemas/system_model.cue
    dir_entry = _make_overlay_repo(tmp_path / "dir-wrap", origin_repo=SAMPLE_REPO)
    (dir_entry / "schemas" / "system_model.cue").mkdir()

    for label, workdir, target_repo in (
        ("dirty_deletion", dirty_del, "e0da/tau"),
        ("sparse_checkout", sparse_dst, "e0da/tau"),
        ("branch_deletion", branch_del, "e0da/tau"),
        ("broken_symlink", broken_link, SAMPLE_REPO),
        ("directory_entry", dir_entry, SAMPLE_REPO),
    ):
        forge = _RecordingForge(_make_draft_pr(42))
        _install_ready_stubs(monkeypatch, forge=forge, authority_mode="three_principal")
        monkeypatch.chdir(workdir)
        with pytest.raises(SystemExit) as exc:
            cli_main(["pr", "ready", "--repo", target_repo, "42"])
        assert exc.value.code == 1, f"expected fail-closed ready for {label}"
        assert forge.marked_ready == [], f"must not mark ready for {label}"
        err = capsys.readouterr().err
        assert "schemas/system_model.cue" in err, (label, err)


def test_pass3_negative_ambient_gh_repo_fails_closed_across_all_four_gates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Pass 3 B2: ambient GH_REPO=e0da/tau with omitted --repo fails closed on all four gates."""
    overlay = _make_overlay_repo(tmp_path, origin_repo=SAMPLE_REPO)
    monkeypatch.chdir(overlay)
    monkeypatch.setenv("GH_REPO", "e0da/tau")
    monkeypatch.delenv("GIT_DIR", raising=False)

    # 1. ready (omitted --repo)
    ready_forge = _RecordingForge(_make_draft_pr(42))
    _install_ready_stubs(monkeypatch, forge=ready_forge, authority_mode="three_principal")
    with pytest.raises(SystemExit) as ready_exc:
        cli_main(["pr", "ready", "42"])
    assert ready_exc.value.code == 1
    assert ready_forge.marked_ready == []
    assert "e0da/tau" in capsys.readouterr().err

    # 2. check --ready-guard (omitted repo)
    from tau.app import pr as pr_app

    guard_forge = _RecordingForge(_make_ready_clean_pr(42))
    rc_guard = pr_app.check(
        42,
        ready_guard=True,
        gh=guard_forge,
        git=FakeGit(()),
        system_model=composition.system_model(),
    )
    assert rc_guard == 1
    assert "e0da/tau" in capsys.readouterr().err

    # 3. merge (omitted --repo)
    merge_forge = _RecordingForge(_make_ready_clean_pr(42))
    _install_ready_stubs(monkeypatch, forge=merge_forge, authority_mode="three_principal")
    with pytest.raises(SystemExit) as merge_exc:
        cli_main(["pr", "merge", "42"])
    assert merge_exc.value.code == 1
    assert merge_forge.merged == []
    assert "e0da/tau" in capsys.readouterr().err

    # 4. review.create (blank repo falling back to ambient GH_REPO)
    from tau.app.pr import review as pr_review

    class _NoopPoster:
        def create(self, *args: object, **kwargs: object) -> int:
            raise AssertionError("must not post review")

    rc_review = pr_review.create(
        repo="",
        pr_number=42,
        commit_id=HEAD_SHA,
        event="APPROVE",
        body=_verdict_body(pr_number=42),
        as_check_run=True,
        pr_author="sample-author",
        pr_body=VALID_PR_BODY,
        touched_paths=("docs/notes.md",),
        system_model=composition.system_model(),
        ports=pr_review.ReviewPorts(reviews=_NoopPoster(), token=lambda: REVIEW_TOKEN),
    )
    assert rc_review == 1
    assert "e0da/tau" in capsys.readouterr().err


def test_pass3_negative_git_dir_split_brain_from_non_git_cwd_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Pass 3 B3: GIT_DIR pointing to a repo while cwd is a non-git dir fails closed."""
    outside = tmp_path / "outside-non-git"
    outside.mkdir()
    overlay = _make_overlay_repo(tmp_path, origin_repo=SAMPLE_REPO)
    monkeypatch.chdir(outside)
    monkeypatch.delenv("GH_REPO", raising=False)
    monkeypatch.setenv("GIT_DIR", str(overlay / ".git"))

    forge = _RecordingForge(_make_draft_pr(42))
    _install_ready_stubs(monkeypatch, forge=forge, authority_mode="three_principal")
    with pytest.raises(SystemExit) as ready_exc:
        cli_main(["pr", "ready", "--repo", SAMPLE_REPO, "42"])
    assert ready_exc.value.code == 1
    assert forge.marked_ready == []
    assert "schemas/system_model.cue" in capsys.readouterr().err
