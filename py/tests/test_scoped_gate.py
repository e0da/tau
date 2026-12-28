"""Tests for affected-scope content-addressed pre-commit/pre-push gate (#791)."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from tau.adapters.config import subprocess_env
from tau.adapters.gate_runner.local import LocalGateRunner, scrub_git_env
from tau.adapters.process.subprocess import SubprocessProcess
from tau.app.gate import run as gate_run
from tau.domain.gate import (
    compute_check_key,
    diff_blobs,
    plan_scoped_gate,
)
from tau.entrypoints.cli import main

_SAMPLE_BLOBS: dict[str, str] = {
    "mise.toml": "b001",
    "lefthook.yml": "b002",
    "lefthook-tau.yml": "b003",
    ".gitleaks.toml": "b004",
    ".markdownlint.json": "b005",
    "LICENSE": "b006",
    "README.md": "b007",
    "AGENTS.md": "b008",
    "GLOSSARY.md": "b009",
    ".editorconfig": "b010",
    ".gitignore": "b011",
    "CLAUDE.md": "b012",
    ".github/workflows/ci.yml": "b013",
    "docs/INDEX.md": "b014",
    "docs/guide.md": "b015",
    "schemas/vocabulary.cue": "b016",
    "schemas/design_tokens.cue": "b017",
    "models/bus.qnt": "b018",
    "py/pyproject.toml": "b019",
    "py/uv.lock": "b020",
    "py/tau/domain/bus.py": "b021",
    "py/tau/domain/gate.py": "b022",
    "py/tau_dev/repo_tasks.py": "b023",
    "py/tau_dev/design_tokens.py": "b024",
    "py/tests/test_bus.py": "b025",
    "py/tests/test_bus_model.py": "b026",
    "py/tests/test_test_hygiene_policy.py": "b027",
    "ex/mix.exs": "b028",
    "ex/lib/tau.ex": "b029",
    "ex/priv/static/tokens.css": "b030",
    "ex/test/tau_test.exs": "b031",
}


class _FakeGateRunner:
    def __init__(
        self,
        *,
        worktree: dict[str, str],
        head: dict[str, str],
        failing_targets: set[str] | None = None,
    ) -> None:
        self._worktree = dict(worktree)
        self.head = dict(head)
        self._failing = failing_targets or set()
        self.passed_keys: set[str] = set()
        self.executed: list[tuple[tuple[str, ...], str]] = []

    def worktree_blobs(self) -> dict[str, str]:
        return dict(self._worktree)

    def head_blobs(self) -> dict[str, str]:
        return dict(self.head)

    def cache_has_passed(self, key: str) -> bool:
        return key in self.passed_keys

    def cache_mark_passed(self, key: str) -> None:
        self.passed_keys.add(key)

    def run_check(self, argv: Sequence[str], *, cwd_rel: str = ".") -> int:
        self.executed.append((tuple(argv), cwd_rel))
        joined = " ".join(argv)
        for target in self._failing:
            if target in joined:
                return 1
        return 0


def test_py_only_change_runs_python_and_skips_elixir_models_schemas() -> None:
    plan = plan_scoped_gate(_SAMPLE_BLOBS, ["py/tau/domain/bus.py"], hook="pre-commit")
    names = {c.name for c in plan.checks}
    assert names == {"py:format", "py:lint", "py:typecheck", "py:boundaries", "py:test"}
    skipped = {name for name, _ in plan.skipped}
    assert {
        "ex:compile",
        "ex:format",
        "ex:credo",
        "ex:test",
        "model:check",
        "schemas:export",
    } <= skipped


def test_ex_only_change_runs_elixir_and_skips_python() -> None:
    plan = plan_scoped_gate(_SAMPLE_BLOBS, ["ex/lib/tau.ex"], hook="pre-commit")
    names = {c.name for c in plan.checks}
    assert names == {"ex:compile", "ex:format", "ex:credo", "ex:test"}
    skipped = {name for name, _ in plan.skipped}
    assert {
        "py:format",
        "py:lint",
        "py:typecheck",
        "py:boundaries",
        "py:test",
        "docs:check",
    } <= skipped


def test_docs_only_change_runs_docs_check_and_skips_python_and_elixir() -> None:
    plan = plan_scoped_gate(_SAMPLE_BLOBS, ["docs/guide.md"], hook="pre-commit")
    names = {c.name for c in plan.checks}
    assert names == {"docs:check"}
    skipped = {name for name, _ in plan.skipped}
    assert {"py:test", "ex:test", "schemas:export", "model:check"} <= skipped


def test_schemas_change_runs_schemas_export_models_and_consumers() -> None:
    plan = plan_scoped_gate(_SAMPLE_BLOBS, ["schemas/vocabulary.cue"], hook="pre-commit")
    names = {c.name for c in plan.checks}
    assert {
        "schemas:export",
        "tokens:check",
        "docs:check",
        "model:check",
        "py:format",
        "py:lint",
        "py:typecheck",
        "py:boundaries",
        "py:test",
        "ex:compile",
        "ex:test",
    } <= names


def test_models_change_runs_model_check_and_docs_check() -> None:
    plan = plan_scoped_gate(_SAMPLE_BLOBS, ["models/bus.qnt"], hook="pre-commit")
    names = {c.name for c in plan.checks}
    assert names == {"docs:check", "model:check"}


@pytest.mark.parametrize(
    "root_file",
    [
        "mise.toml",
        "py/pyproject.toml",
        "py/uv.lock",
        "lefthook.yml",
        "py/tau/domain/gate.py",
    ],
)
def test_root_toolchain_lock_and_gate_changes_widen_to_all_checks(root_file: str) -> None:
    plan = plan_scoped_gate(_SAMPLE_BLOBS, [root_file], hook="pre-commit")
    names = {c.name for c in plan.checks}
    assert {
        "lock:check",
        "schemas:export",
        "docs:check",
        "ci:lint",
        "py:test",
        "ex:test",
        "model:check",
    } <= names
    assert plan.skipped == ()


def test_unknown_path_widens_conservatively() -> None:
    plan = plan_scoped_gate(_SAMPLE_BLOBS, ["custom/unknown.bin"], hook="pre-commit")
    assert plan.skipped == ()
    assert len(plan.checks) >= 10


def test_empty_changed_files_on_pre_commit_skips_all() -> None:
    plan = plan_scoped_gate(_SAMPLE_BLOBS, [], hook="pre-commit")
    assert plan.checks == ()
    assert len(plan.skipped) >= 10


def test_pre_push_selects_all_checks() -> None:
    plan = plan_scoped_gate(_SAMPLE_BLOBS, [], hook="pre-push")
    assert plan.skipped == ()
    assert {"lock:check", "py:test", "ex:test", "docs:check", "model:check"} <= {
        c.name for c in plan.checks
    }


def test_content_key_is_deterministic_and_ignores_unrelated_files() -> None:
    plan = plan_scoped_gate(_SAMPLE_BLOBS, [], hook="pre-push")
    by_name = {c.name: c for c in plan.checks}

    ex_key_before = compute_check_key(by_name["ex:test"], _SAMPLE_BLOBS)
    py_key_before = compute_check_key(by_name["py:test"], _SAMPLE_BLOBS)

    modified = dict(_SAMPLE_BLOBS)
    modified["py/tau/domain/bus.py"] = "new_blob_oid"

    assert compute_check_key(by_name["ex:test"], modified) == ex_key_before
    assert compute_check_key(by_name["py:test"], modified) != py_key_before


def test_diff_blobs_reports_added_modified_and_removed() -> None:
    base = {"a.py": "1", "b.py": "2"}
    current = {"a.py": "1", "b.py": "3", "c.py": "4"}
    assert diff_blobs(base, current) == ("b.py", "c.py")


def test_cache_skips_already_passed_checks_on_repeat_run_and_pre_push() -> None:
    head = dict(_SAMPLE_BLOBS)
    work = dict(_SAMPLE_BLOBS)
    work["py/tau/domain/bus.py"] = "changed_py_oid"
    runner = _FakeGateRunner(worktree=work, head=head)

    first = gate_run(hook="pre-commit", gate_runner=runner)
    assert first.passed is True
    assert len(runner.executed) == 5
    assert all(o.status == "passed" for o in first.outcomes)

    runner.executed.clear()
    second = gate_run(hook="pre-commit", gate_runner=runner)
    assert second.passed is True
    assert runner.executed == []
    assert all(o.status == "cached" for o in second.outcomes)

    # Commit the change (HEAD now matches worktree) and run pre-push:
    # py:* checks are already cached from pre-commit!
    runner.head["py/tau/domain/bus.py"] = "changed_py_oid"
    runner.executed.clear()
    push_report = gate_run(hook="pre-push", gate_runner=runner)
    assert push_report.passed is True
    py_outcomes = {o.name: o.status for o in push_report.outcomes if o.name.startswith("py:")}
    assert all(status == "cached" for status in py_outcomes.values())

    # Second pre-push is a 0-work no-op.
    runner.executed.clear()
    push_again = gate_run(hook="pre-push", gate_runner=runner)
    assert push_again.passed is True
    assert runner.executed == []
    assert all(o.status == "cached" for o in push_again.outcomes)


def test_failing_check_is_never_cached() -> None:
    head = dict(_SAMPLE_BLOBS)
    work = dict(_SAMPLE_BLOBS)
    work["py/tau/domain/bus.py"] = "broken_py_oid"
    runner = _FakeGateRunner(worktree=work, head=head, failing_targets={"basedpyright"})

    first = gate_run(hook="pre-commit", gate_runner=runner)
    assert first.passed is False
    by_name = {o.name: o for o in first.outcomes}
    assert by_name["py:typecheck"].status == "failed"
    assert by_name["py:typecheck"].key not in runner.passed_keys
    assert by_name["py:lint"].status == "passed"
    assert by_name["py:lint"].key in runner.passed_keys

    # Re-running retries ONLY the failed check; already-passed checks stay cached.
    runner.executed.clear()
    second = gate_run(hook="pre-commit", gate_runner=runner)
    assert second.passed is False
    assert len(runner.executed) == 1
    assert "basedpyright" in " ".join(runner.executed[0][0])


def test_pre_push_refuses_when_worktree_differs_in_uncached_check_inputs() -> None:
    head = dict(_SAMPLE_BLOBS)
    work = dict(_SAMPLE_BLOBS)
    work["ex/lib/tau.ex"] = "uncommitted_ex_edit"
    runner = _FakeGateRunner(worktree=work, head=head)

    report = gate_run(hook="pre-push", gate_runner=runner)
    assert report.passed is False
    assert "ex/lib/tau.ex" in report.stale_inputs
    assert runner.executed == []


def test_gate_strips_git_env_vars(tmp_path: Path) -> None:
    polluted = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "GIT_DIR": str(tmp_path / "fake-git-dir"),
        "GIT_INDEX_FILE": str(tmp_path / "fake-index"),
        "GIT_WORK_TREE": str(tmp_path / "fake-worktree"),
        "GIT_CONFIG_PARAMETERS": "core.bare=true",
        "GIT_AUTHOR_NAME": "Someone",
    }
    cleaned = scrub_git_env(polluted)
    assert cleaned == {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}

    # Also verify real subprocess execution via LocalGateRunner strips GIT_* from child env.
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    runner = LocalGateRunner(
        process=SubprocessProcess(subprocess_env),
        repo_root=tmp_path,
        env_provider=lambda: {**subprocess_env(), **polluted},
    )
    out_file = tmp_path / "child_env.json"
    code = (
        "import json, os, pathlib; "
        f"pathlib.Path({str(out_file)!r}).write_text("
        'json.dumps([k for k in os.environ if k.startswith("GIT_")]))'
    )
    status = runner.run_check([sys.executable, "-c", code])
    assert status == 0
    assert json.loads(out_file.read_text()) == []


def test_local_gate_runner_caches_in_git_common_dir_shared_across_worktrees(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git_env = {
        **scrub_git_env(subprocess_env()),
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, env=git_env, check=True)
    (repo / "README.md").write_text("# hello\n", encoding="utf-8")
    (repo / "CLAUDE.md").symlink_to("README.md")
    subprocess.run(["git", "add", "."], cwd=repo, env=git_env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "chore: init"], cwd=repo, env=git_env, check=True)

    wt = tmp_path / "wt"
    subprocess.run(
        ["git", "worktree", "add", "-q", "-b", "branch-a", str(wt)],
        cwd=repo,
        env=git_env,
        check=True,
    )

    proc = SubprocessProcess(subprocess_env)
    runner_main = LocalGateRunner(process=proc, repo_root=repo)
    runner_wt = LocalGateRunner(process=proc, repo_root=wt)

    # Symlink matches HEAD blob without spurious diff.
    assert diff_blobs(runner_main.head_blobs(), runner_main.worktree_blobs()) == ()

    key = "a" * 64
    assert runner_main.cache_has_passed(key) is False
    runner_main.cache_mark_passed(key)
    assert runner_wt.cache_has_passed(key) is True
    assert not (repo / ".tau").exists()
    assert not (wt / ".tau").exists()
    assert (repo / ".git" / "tau-gate" / "passed" / key).is_file()


def test_cli_gate_run_json_and_text(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = _FakeGateRunner(worktree=_SAMPLE_BLOBS, head=_SAMPLE_BLOBS)
    monkeypatch.setattr("tau.composition.gate_runner", lambda: fake)

    with pytest.raises(SystemExit) as exc:
        main(["gate", "run", "--hook", "pre-commit", "--json"])
    assert exc.value.code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["hook"] == "pre-commit"
    assert payload["passed"] is True
    assert payload["outcomes"] == []


def test_lefthook_pre_commit_uses_scoped_gate() -> None:
    lefthook = (Path(__file__).resolve().parents[2] / "lefthook.yml").read_text(encoding="utf-8")
    assert "tau gate run --hook pre-commit" in lefthook
    assert "no-commit-main:" in lefthook
    assert "gitleaks:" in lefthook
    assert "conventional-commit:" in lefthook


def test_special_paths_select_expected_checks() -> None:
    assert "tokens:check" in {
        c.name for c in plan_scoped_gate(_SAMPLE_BLOBS, ["py/tau_dev/design_tokens.py"]).checks
    }
    assert {"schemas:export", "repo:files"} <= {
        c.name for c in plan_scoped_gate(_SAMPLE_BLOBS, ["py/tau_dev/repo_tasks.py"]).checks
    }
    assert "ci:lint" in {
        c.name
        for c in plan_scoped_gate(_SAMPLE_BLOBS, ["py/tests/test_test_hygiene_policy.py"]).checks
    }
    assert "model:check" in {
        c.name for c in plan_scoped_gate(_SAMPLE_BLOBS, ["py/tests/test_bus_model.py"]).checks
    }
    assert "tokens:check" in {
        c.name for c in plan_scoped_gate(_SAMPLE_BLOBS, ["ex/priv/static/tokens.css"]).checks
    }
    assert {
        c.name for c in plan_scoped_gate(_SAMPLE_BLOBS, [".github/workflows/ci.yml"]).checks
    } == {"ci:lint"}
    assert {c.name for c in plan_scoped_gate(_SAMPLE_BLOBS, ["LICENSE"]).checks} == {"repo:files"}


def test_cli_gate_run_text_and_stale_output(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    head = dict(_SAMPLE_BLOBS)
    work = dict(_SAMPLE_BLOBS)
    work["ex/lib/tau.ex"] = "dirty"
    fake = _FakeGateRunner(worktree=work, head=head)
    monkeypatch.setattr("tau.composition.gate_runner", lambda: fake)

    with pytest.raises(SystemExit) as exc_stale:
        main(["gate", "run", "--hook", "pre-push"])
    assert exc_stale.value.code == 1
    assert "ex/lib/tau.ex" in capsys.readouterr().out

    with pytest.raises(SystemExit) as exc_ok:
        main(["gate", "run", "--hook", "pre-commit", "docs/guide.md"])
    assert exc_ok.value.code == 0
    out = capsys.readouterr().out
    assert "docs:check" in out
