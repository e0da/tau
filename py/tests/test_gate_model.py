"""Model 4: Real-code property & integration tests for tau gate."""

from __future__ import annotations

import io
import multiprocessing
import os
import subprocess
import time
from pathlib import Path

import pytest

from tau.adapters.gate_lock import acquire_gate_lock, git_tree_sha
from tau.app.gate import check_gate_for_push, run_gate_for_tree
from tau.contracts.mutation import MutationReport


def _git(repo: Path, *args: str) -> str:
    clean_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        env=clean_env,
    )
    return proc.stdout.strip()


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "app.py").write_text("VALUE = 'committed_v1'\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    return repo


def _ok_report() -> MutationReport:
    return MutationReport(
        total=1, killed=1, survived=0, no_coverage=0, cached=0, duration_ms=1.0, survivors=()
    )


def _fail_report() -> MutationReport:
    return MutationReport(
        total=1, killed=0, survived=1, no_coverage=0, cached=0, duration_ms=1.0, survivors=()
    )


def test_model4_gate_tests_exact_tree_not_dirty_working_disk(tmp_path: Path) -> None:
    """Finding 1: Uncommitted edits on disk are never tested as HEAD's tree verdict."""
    repo = _init_repo(tmp_path)
    gate_dir = tmp_path / "gate"
    tree1 = git_tree_sha(repo)

    # Dirty the working tree after commit
    (repo / "app.py").write_text("VALUE = 'dirty_uncommitted'\n", encoding="utf-8")

    seen_content: list[str] = []

    def stub_runner(exported_tree: Path, _repo_dir: Path) -> MutationReport:
        seen_content.append((exported_tree / "app.py").read_text(encoding="utf-8").strip())
        return _ok_report()

    verdict = run_gate_for_tree(repo, tree_sha=tree1, gate_dir=gate_dir, runner=stub_runner)
    assert verdict.status == "passed"
    assert seen_content == ["VALUE = 'committed_v1'"]

    # Invalid tree SHA is refused
    with pytest.raises(ValueError, match="Invalid git tree"):
        run_gate_for_tree(repo, tree_sha="deadbeef" * 5, gate_dir=gate_dir, runner=stub_runner)


def test_model4_pre_push_judges_pushed_ref_not_head(tmp_path: Path) -> None:
    """Finding 3: Pre-push stdin checks HEAD~1 when pushing HEAD~1:main, not HEAD."""
    repo = _init_repo(tmp_path)
    gate_dir = tmp_path / "gate"
    commit1 = _git(repo, "rev-parse", "HEAD")
    tree1 = git_tree_sha(repo, commit1)

    # Gate commit1 (passes)
    run_gate_for_tree(repo, tree_sha=tree1, gate_dir=gate_dir, runner=lambda _e, _r: _ok_report())

    # Make commit2 (ungated)
    (repo / "app.py").write_text("VALUE = 'committed_v2'\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "second")

    # Pushing HEAD fails (commit2 ungated)
    allowed_head, _ = check_gate_for_push(repo, gate_dir=gate_dir)
    assert allowed_head is False

    # Pushing commit1 via pre-push stdin succeeds!
    stdin_line = f"refs/heads/main {commit1} refs/heads/main {'0' * 40}\n"
    allowed_c1, verdict_c1 = check_gate_for_push(repo, gate_dir=gate_dir, stdin_text=stdin_line)
    assert allowed_c1 is True
    assert verdict_c1 is not None and verdict_c1.tree_sha == tree1


def test_model4_failed_verdict_is_not_cached_forever(tmp_path: Path) -> None:
    """Finding 8: Re-running after a failed verdict re-evaluates instead of returning stale fail."""
    repo = _init_repo(tmp_path)
    gate_dir = tmp_path / "gate"
    tree1 = git_tree_sha(repo)

    v1 = run_gate_for_tree(
        repo, tree_sha=tree1, gate_dir=gate_dir, runner=lambda _e, _r: _fail_report()
    )
    assert v1.status == "failed"

    v2 = run_gate_for_tree(
        repo, tree_sha=tree1, gate_dir=gate_dir, runner=lambda _e, _r: _ok_report()
    )
    assert v2.status == "passed"


def test_model4_reentrant_same_lock_fails_fast_private_lock_succeeds(tmp_path: Path) -> None:
    """Finding 5: Re-acquiring the same lock in one process fails fast; private lock succeeds."""
    lock_a = tmp_path / "gate.lock"
    lock_b = tmp_path / "private.lock"
    with acquire_gate_lock(lock_a, "tree_outer"):
        with (
            pytest.raises(RuntimeError, match="Re-entrant gate lock"),
            acquire_gate_lock(lock_a, "tree_inner"),
        ):
            pass
        with acquire_gate_lock(lock_b, "tree_private"):
            pass


def _hold_lock_child(lock_path_str: str, ready_q: multiprocessing.Queue[str]) -> None:
    with acquire_gate_lock(Path(lock_path_str), "tree_holder_1"):
        ready_q.put("locked")
        time.sleep(0.15)


def test_model4_second_gate_waits_and_names_holder(tmp_path: Path) -> None:
    """One gate per machine: second gate waits, names live holder, then acquires."""
    lock_path = tmp_path / "gate.lock"
    ctx = multiprocessing.get_context("fork")
    ready_q: multiprocessing.Queue[str] = ctx.Queue()
    proc = ctx.Process(target=_hold_lock_child, args=(str(lock_path), ready_q))
    proc.start()
    try:
        assert ready_q.get(timeout=2.0) == "locked"
        buf = io.StringIO()
        with acquire_gate_lock(lock_path, "tree_waiter_2", on_wait=buf):
            pass
        msg = buf.getvalue()
        assert "waiting on gate held by pid=" in msg
        assert "tree=tree_holder_" in msg
    finally:
        proc.join(timeout=2.0)


def test_model4_zero_mutants_fails_gate_and_mismatched_verdict_tree_rejected(
    tmp_path: Path,
) -> None:
    """0 mutants cannot pass a gate; a verdict file with mismatched tree_sha is rejected."""
    from tau.adapters.gate_lock import now_utc_iso, repo_cache_dir, save_verdict
    from tau.domain.gate import build_verdict

    repo = _init_repo(tmp_path)
    gate_dir = tmp_path / "gate"
    tree1 = git_tree_sha(repo)

    uncovered_report = MutationReport(
        total=1, killed=0, survived=0, no_coverage=1, cached=0, duration_ms=0.0, survivors=()
    )
    v_uncovered = run_gate_for_tree(
        repo, tree_sha=tree1, gate_dir=gate_dir, runner=lambda _e, _r: uncovered_report
    )
    assert v_uncovered.status == "failed"

    docs_only_report = MutationReport(
        total=0, killed=0, survived=0, no_coverage=0, cached=0, duration_ms=0.0, survivors=()
    )
    v_docs = run_gate_for_tree(
        repo, tree_sha=tree1, gate_dir=gate_dir, force=True, runner=lambda _e, _r: docs_only_report
    )
    assert v_docs.status == "passed"

    # Write a verdict file named <tree1>.json whose payload tree_sha shares the 7-char prefix
    prefix_collision = tree1[:7] + ("0" * (len(tree1) - 7))
    if prefix_collision == tree1:
        prefix_collision = tree1[:7] + ("1" * (len(tree1) - 7))
    store_dir = repo_cache_dir(gate_dir, repo) / "verdicts"
    wrong = build_verdict(
        tree_sha=prefix_collision,
        status="passed",
        engine_version="v1",
        run_id="run_wrong",
        at_utc=now_utc_iso(),
        counts=(5, 0),
    )
    saved = save_verdict(store_dir, wrong)
    saved.rename(store_dir / f"{tree1}.json")
    allowed, _ = check_gate_for_push(repo, gate_dir=gate_dir, tree_sha=tree1)
    assert allowed is False


def test_model4_baseline_failure_in_exported_tree_fails_gate(tmp_path: Path) -> None:
    """A tree whose baseline test suite has `assert False` must fail the gate."""
    from tau.adapters.gate_lock import run_mut_in_exported_tree

    repo = _init_repo(tmp_path)
    (repo / "py" / "tests").mkdir(parents=True)
    (repo / "py" / "tests" / "test_fail.py").write_text(
        "def test_boom() -> None:\n    assert False\n", encoding="utf-8"
    )
    ok, total, killed, survived, surv_names = run_mut_in_exported_tree(repo, tmp_path / "cache")
    assert ok is False
    assert (total, killed, survived, surv_names) == (0, 0, 0, ())


def test_model4_real_runner_detects_known_survivor(tmp_path: Path) -> None:
    """Real gate runner must fail and report exact survivor count on a tree with a survivor."""
    repo = _init_repo(tmp_path)
    (repo / "py" / "tau" / "domain").mkdir(parents=True)
    (repo / "py" / "tau" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "py" / "tau" / "domain" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "py" / "tau" / "domain" / "calc.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8"
    )
    (repo / "py" / "tests").mkdir(parents=True)
    (repo / "py" / "tests" / "test_calc.py").write_text(
        "from tau.domain.calc import add\n\ndef test_add_no_assert() -> None:\n    add(2, 3)\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "add calc"], check=True, capture_output=True
    )
    verdict = run_gate_for_tree(repo, gate_dir=tmp_path / "gate", force=True)
    assert verdict.status == "failed"
    assert verdict.survived >= 1
    assert verdict.killed == 0


def test_model4_two_commit_push_catches_first_commit_survivor(tmp_path: Path) -> None:
    """A 2-commit branch where commit 1 adds a survivor and commit 2 only edits README must fail."""
    from tau.adapters.gate_lock import resolve_diff_base
    from tau.domain.gate import parse_pre_push_ranges

    ranges = parse_pre_push_ranges(
        "refs/heads/feat aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
        "refs/heads/feat bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\n"
        "refs/heads/new  cccccccccccccccccccccccccccccccccccccccc "
        "refs/heads/new  0000000000000000000000000000000000000000\n"
    )
    assert ranges == [("a" * 40, "b" * 40), ("c" * 40, None)]

    repo = _init_repo(tmp_path)
    subprocess.run(["git", "-C", str(repo), "branch", "-M", "main"], check=True)
    main_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "main"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    subprocess.run(["git", "-C", str(repo), "checkout", "-b", "feat/two-commits"], check=True)

    # Commit 1 on branch: adds a function with a survivor
    (repo / "py" / "tau" / "domain").mkdir(parents=True)
    (repo / "py" / "tau" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "py" / "tau" / "domain" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "py" / "tau" / "domain" / "calc.py").write_text(
        "def sub(a: int, b: int) -> int:\n    return a - b\n", encoding="utf-8"
    )
    (repo / "py" / "tests").mkdir(parents=True)
    (repo / "py" / "tests" / "test_calc.py").write_text(
        "from tau.domain.calc import sub\n\ndef test_sub_no_assert() -> None:\n    sub(5, 2)\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "add sub"], check=True)

    # Commit 2 on branch: touches only README.md (HEAD~1 diff has 0 Python changes!)
    (repo / "README.md").write_text("docs only\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "docs"], check=True)

    assert resolve_diff_base(repo) == main_sha
    verdict = run_gate_for_tree(repo, gate_dir=tmp_path / "gate", force=True)
    assert verdict.status == "failed"


def test_model4_round11_remote_sha_and_head_eq_base(tmp_path: Path) -> None:
    """(1) remote_sha holding old survivor + new docs commit passes; (2) HEAD==base passes."""
    repo = _init_repo(tmp_path)
    main_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "main"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    from tau.adapters.gate_lock import resolve_diff_base

    # HEAD == remote_sha (or origin/main): resolve_diff_base returns main_sha -> passes immediately
    assert resolve_diff_base(repo, remote_sha=main_sha) == main_sha
    verdict_same = run_gate_for_tree(
        repo, gate_dir=tmp_path / "gate_same", force=True, remote_sha=main_sha
    )
    assert verdict_same.status == "passed"

    subprocess.run(["git", "-C", str(repo), "checkout", "-b", "feat/remote-docs"], check=True)
    (repo / "py" / "tau" / "domain").mkdir(parents=True)
    (repo / "py" / "tau" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "py" / "tau" / "domain" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "py" / "tau" / "domain" / "calc.py").write_text(
        "def sub(a: int, b: int) -> int:\n    return a - b\n", encoding="utf-8"
    )
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "old survivor"], check=True)
    remote_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    (repo / "README.md").write_text("docs only\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "docs"], check=True)
    local_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    ref = "refs/heads/feat/remote-docs"
    stdin_line = f"{ref} {local_sha} {ref} {remote_sha}\n"
    allowed, verdict = check_gate_for_push(
        repo, gate_dir=tmp_path / "gate_push", stdin_text=stdin_line
    )
    assert allowed is True
    assert verdict is not None and verdict.status == "passed"


def test_model4_round11_changed_function_only_and_names_untested(tmp_path: Path) -> None:
    """Adding an untested function to a file with old survivors fails naming ONLY the new fn."""
    import sys

    from tau.adapters.gate_lock import resolve_diff_base
    from tau.app.mutation import run_mutation_suite
    from tau.contracts.mutation import MutationOptions

    repo = _init_repo(tmp_path)
    (repo / "calc_mod.py").write_text(
        "def old_survivor(a: int, b: int) -> int:\n    return a - b\n", encoding="utf-8"
    )
    (repo / "test_calc_mod.py").write_text(
        "from calc_mod import old_survivor\n\ndef test_old() -> None:\n    old_survivor(5, 2)\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "base with old survivor"], check=True)

    subprocess.run(["git", "-C", str(repo), "checkout", "-b", "feat/add-untested"], check=True)
    (repo / "calc_mod.py").write_text(
        "def old_survivor(a: int, b: int) -> int:\n    return a - b\n\n"
        "def zz_untested_add(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "add zz_untested_add"], check=True)

    diff_base = resolve_diff_base(repo)
    assert diff_base is not None
    sys.path.insert(0, str(repo))
    try:
        report = run_mutation_suite(
            test_path=repo / "test_calc_mod.py",
            target_dir=repo,
            module_prefix="calc_mod",
            options=MutationOptions(diff_base=diff_base, repo_root=repo),
        )
    finally:
        sys.path.remove(str(repo))
        sys.modules.pop("calc_mod", None)
        sys.modules.pop("test_calc_mod", None)

    assert report.no_coverage >= 1
    assert report.uncovered
    assert all(u.spec.qualname == "zz_untested_add" for u in report.uncovered)
    assert all(s.spec.qualname != "old_survivor" for s in report.survivors)
