"""Unit, red-green fixture, adapter, and CLI tests for the pre-push gate (#723, #727, #729)."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from tau import composition
from tau.adapters.git.cli import CliGit
from tau.app import gate as gate_app
from tau.contracts.git import GitError, WorktreeState
from tau.contracts.process import Exit, Running
from tau.domain.prepush_gate import (
    CheckRule,
    GeneratedConsumerRule,
    PrePushConfig,
    PrePushConfigError,
    PrePushGateReport,
    WorktreeViolationCode,
    derive_checks_from_mise_toml,
    format_prepush_gate_report,
    match_glob,
    parse_git_status_porcelain,
    parse_git_status_porcelain_z,
    parse_prepush_config,
    parse_prepush_config_json,
    parse_prepush_config_toml,
    plan_prepush_checks,
    prepush_gate_report_payload,
    verify_detached_worktree,
)
from tau.entrypoints.cli import main


def _run_cli(argv: list[str]) -> int:
    with pytest.raises(SystemExit) as exc:
        main(argv)
    return int(exc.value.code) if isinstance(exc.value.code, int) else 1


SHA_A = "a" * 40
SHA_B = "b" * 40


def _sample_config() -> PrePushConfig:
    return PrePushConfig(
        checks=(
            CheckRule(
                check_id="py-fmt",
                argv=("ruff", "format", "--check", "py"),
                path_globs=("py/**/*.py",),
                kind="formatter",
            ),
            CheckRule(
                check_id="py-lint",
                argv=("ruff", "check", "py"),
                path_globs=("py/**/*.py",),
                kind="linter",
            ),
            CheckRule(
                check_id="web-typecheck",
                argv=("tsc", "--noEmit"),
                path_globs=("web/**/*.ts",),
                kind="typecheck",
            ),
            CheckRule(
                check_id="web-lint",
                argv=("eslint", "web"),
                path_globs=("web/**/*.ts",),
                kind="linter",
            ),
            CheckRule(
                check_id="secrets",
                argv=("gitleaks", "dir", "."),
                path_globs=(),
                always_run=True,
                kind="check",
            ),
        ),
        generated_consumers=(
            GeneratedConsumerRule(
                rule_id="openapi-web-client",
                artifact_globs=("schemas/generated/**", "clients/web/generated/**"),
                consumer_check_ids=("web-typecheck", "web-lint"),
            ),
        ),
    )


# ---------------------------------------------------------------------------
# #723: CI-derived check selection & red-green formatter check
# ---------------------------------------------------------------------------


def test_changed_formatter_covered_file_pulls_in_ci_formatter_check() -> None:
    plan = plan_prepush_checks(["./py/tau/domain/example.py"], _sample_config())
    selected_ids = [c.check_id for c in plan.selected]
    assert "py-fmt" in selected_ids
    assert "py-lint" in selected_ids
    assert "secrets" in selected_ids
    assert "web-typecheck" not in selected_ids
    fmt_check = next(c for c in plan.selected if c.check_id == "py-fmt")
    assert fmt_check.kind == "formatter"
    assert fmt_check.reasons == ("path:py/tau/domain/example.py",)


def test_derive_checks_from_mise_toml_preserves_ci_formatters_and_order() -> None:
    mise_toml = """
[tasks.lint]
run = [
  "ruff format --check .",
  "ruff check .",
]

[tasks.typecheck]
run = "basedpyright"

[tasks.test]
run = "pytest"

[tasks.check]
depends = ["lint", "typecheck", "test"]
run = "python -m repo_checks"
"""
    cfg = derive_checks_from_mise_toml(
        mise_toml,
        task_globs={"lint": ("py/**/*.py",), "typecheck": ("py/**/*.py",)},
    )
    ids = [c.check_id for c in cfg.checks]
    assert ids == ["lint[0]", "lint[1]", "typecheck", "test", "check"]
    kinds = {c.check_id: c.kind for c in cfg.checks}
    assert kinds["lint[0]"] == "formatter"
    assert kinds["lint[1]"] == "linter"
    assert kinds["typecheck"] == "typecheck"
    assert kinds["test"] == "test"
    assert kinds["check"] == "check"

    plan = plan_prepush_checks(["py/mod.py"], cfg)
    assert "lint[0]" in [c.check_id for c in plan.selected]


def test_derive_checks_mise_shorthand_string_depends_post_cycles_and_shlex() -> None:
    """Supports string depends, depends_post, shorthand tasks, and fails closed on cycles/shlex."""
    mise_toml = """
[tasks]
fmt = "ruff format --check ."
lint = ["ruff check .", "basedpyright"]
post = "python -m post_verify"

[tasks.check]
depends = "fmt"
depends_post = ["lint", "post"]
run = "pytest"
"""
    cfg = derive_checks_from_mise_toml(mise_toml)
    assert [c.check_id for c in cfg.checks] == ["fmt", "check", "lint[0]", "lint[1]", "post"]

    # Cyclic depends fails closed
    cyclic = """
[tasks.a]
depends = "b"
run = "echo a"

[tasks.b]
depends = "a"
run = "echo b"

[tasks.check]
depends = "a"
"""
    with pytest.raises(PrePushConfigError, match="cyclic"):
        derive_checks_from_mise_toml(cyclic)

    # Unclosed shell quote wraps shlex.split ValueError in PrePushConfigError
    bad_quote = """
[tasks.check]
run = 'ruff check "unclosed'
"""
    with pytest.raises(PrePushConfigError, match="invalid shell command"):
        derive_checks_from_mise_toml(bad_quote)

    # Unsupported task definition type fails closed
    bad_type = """
[tasks]
check = 123
"""
    with pytest.raises(PrePushConfigError, match="unsupported definition"):
        derive_checks_from_mise_toml(bad_type)


def test_red_green_ci_formatter_fixture(tmp_path: Path) -> None:
    """Red -> green (#723): CI-derived formatter fails unformatted file, passes after format."""
    fmt_script = tmp_path / "check_fmt.py"
    fmt_script.write_text(
        "import pathlib, sys\n"
        "p = pathlib.Path(sys.argv[1])\n"
        "text = p.read_text()\n"
        "sys.exit(0 if text.endswith('\\n') and '  ' not in text else 1)\n",
        encoding="utf-8",
    )
    target = tmp_path / "src" / "widget.py"
    target.parent.mkdir(parents=True)
    target.write_text("x  =  1", encoding="utf-8")

    mise_toml = f"""
[tasks.fmt_check]
run = "{sys.executable} {fmt_script} {target}"

[tasks.check]
depends = ["fmt_check"]
"""
    cfg = derive_checks_from_mise_toml(mise_toml, task_globs={"fmt_check": ("src/**/*.py",)})
    plan = plan_prepush_checks(["src/widget.py"], cfg)
    assert [c.check_id for c in plan.selected] == ["fmt_check"]

    red = subprocess.run(plan.selected[0].argv, check=False)
    assert red.returncode != 0

    target.write_text("x = 1\n", encoding="utf-8")
    green = subprocess.run(plan.selected[0].argv, check=False)
    assert green.returncode == 0


def test_glob_matching_dot_collapse_traversal_rejection_and_widening() -> None:
    assert match_glob("py/a.py", "py/**/*.py")
    assert match_glob("py/a/b/c.py", "py/**/*.py")
    assert match_glob("py/./a/./b.py", "py/**/*.py")
    assert match_glob("docs/a.md", "docs/?.md")
    assert not match_glob("docs/ab.md", "docs/?.md")
    assert not match_glob("", "py/**/*.py")
    assert not match_glob("py/a.py", "")

    # Reject `..` path traversal in changed_paths and globs
    with pytest.raises(PrePushConfigError, match="path traversal"):
        plan_prepush_checks(["py/../secrets.txt"], _sample_config())
    with pytest.raises(PrePushConfigError, match="path traversal"):
        plan_prepush_checks(["../outside.py"], _sample_config())
    with pytest.raises(PrePushConfigError, match="path traversal"):
        plan_prepush_checks(
            ["py/a.py"],
            PrePushConfig(checks=(CheckRule("c", ("echo", "hi"), ("../**/*.py",)),)),
        )

    # Embedded `.` segments collapse so generated_consumers cannot be bypassed
    dot_plan = plan_prepush_checks(["schemas/./generated/./api.json"], _sample_config())
    assert dot_plan.changed_paths == ("schemas/generated/api.json",)
    assert dot_plan.triggered_consumer_rules == ("openapi-web-client",)
    assert "web-typecheck" in [c.check_id for c in dot_plan.selected]

    # Unmatched file widens conservatively when widen_on_unmatched=True
    plan_wide = plan_prepush_checks(["Makefile"], _sample_config())
    assert len(plan_wide.selected) == len(_sample_config().checks)
    assert all("widen:unmatched:Makefile" in c.reasons for c in plan_wide.selected)

    # Empty changed_paths selects nothing
    empty_plan = plan_prepush_checks([], _sample_config())
    assert empty_plan.selected == ()
    assert len(empty_plan.skipped) == len(_sample_config().checks)

    # With widen_on_unmatched=False, unmatched paths do not widen
    narrow_cfg = PrePushConfig(
        checks=(CheckRule("py-lint", ("ruff", "check"), ("py/**/*.py",)),),
        widen_on_unmatched=False,
    )
    narrow_plan = plan_prepush_checks(["README.md"], narrow_cfg)
    assert narrow_plan.selected == ()
    assert narrow_plan.skipped == (("py-lint", "no matching paths or consumer rules"),)


def test_whitespace_padded_check_ids_consistent_across_consumer_rules() -> None:
    """Stripped check_ids never raise KeyError when referenced by GeneratedConsumerRule."""
    cfg = PrePushConfig(
        checks=(CheckRule(" web-tsc ", ("tsc", "--noEmit"), ("web/**/*.ts",), kind="typecheck"),),
        generated_consumers=(
            GeneratedConsumerRule(
                rule_id=" gen-client ",
                artifact_globs=("clients/gen/**",),
                consumer_check_ids=("web-tsc",),
            ),
        ),
    )
    plan = plan_prepush_checks(["clients/gen/api.ts"], cfg)
    assert [c.check_id for c in plan.selected] == ["web-tsc"]
    assert plan.triggered_consumer_rules == ("gen-client",)


def test_config_parsing_toml_json_and_fail_closed_errors() -> None:
    toml_text = """
widen_on_unmatched = true

[[checks]]
check_id = "py-fmt"
argv = ["ruff", "format", "--check", "."]
path_globs = ["py/**/*.py"]
kind = "formatter"

[[checks]]
check_id = "web-tsc"
argv = ["tsc", "--noEmit"]
path_globs = ["web/**/*.ts"]
kind = "typecheck"

[[generated_consumers]]
rule_id = "client-gen"
artifact_globs = ["clients/gen/**"]
consumer_check_ids = ["web-tsc"]
"""
    cfg_toml = parse_prepush_config_toml(toml_text)
    assert len(cfg_toml.checks) == 2
    assert len(cfg_toml.generated_consumers) == 1

    json_text = json.dumps(
        {
            "checks": [
                {
                    "check_id": "py-fmt",
                    "argv": ["ruff", "format", "--check", "."],
                    "path_globs": ["py/**/*.py"],
                    "kind": "formatter",
                }
            ]
        }
    )
    cfg_json = parse_prepush_config_json(json_text)
    assert cfg_json.checks[0].check_id == "py-fmt"


def test_config_validation_fails_closed_on_invalid_inputs() -> None:
    with pytest.raises(PrePushConfigError):
        parse_prepush_config_toml("[broken")
    with pytest.raises(PrePushConfigError):
        parse_prepush_config_json("{broken")
    with pytest.raises(PrePushConfigError):
        parse_prepush_config_json("[]")
    with pytest.raises(PrePushConfigError):
        parse_prepush_config({})
    with pytest.raises(PrePushConfigError):
        parse_prepush_config({"checks": []})
    with pytest.raises(PrePushConfigError):
        parse_prepush_config({"checks": ["not-a-map"]})
    with pytest.raises(PrePushConfigError):
        parse_prepush_config({"checks": [{"check_id": 123, "argv": ["a"], "path_globs": ["*"]}]})
    with pytest.raises(PrePushConfigError):
        parse_prepush_config({"checks": [{"check_id": "", "argv": ["a"], "path_globs": ["*"]}]})
    with pytest.raises(PrePushConfigError):
        parse_prepush_config(
            {
                "checks": [
                    {"check_id": "dup", "argv": ["a"], "path_globs": ["*"]},
                    {"check_id": "dup", "argv": ["b"], "path_globs": ["*"]},
                ]
            }
        )
    with pytest.raises(PrePushConfigError):
        parse_prepush_config({"checks": [{"check_id": "c", "argv": [], "path_globs": ["*"]}]})
    with pytest.raises(PrePushConfigError):
        parse_prepush_config({"checks": [{"check_id": "c", "argv": [1], "path_globs": ["*"]}]})
    with pytest.raises(PrePushConfigError):
        parse_prepush_config({"checks": [{"check_id": "c", "argv": ["a"], "path_globs": []}]})
    with pytest.raises(PrePushConfigError):
        parse_prepush_config(
            {"checks": [{"check_id": "c", "argv": ["a"], "path_globs": ["*"], "always_run": "yes"}]}
        )
    with pytest.raises(PrePushConfigError):
        parse_prepush_config(
            {"checks": [{"check_id": "c", "argv": ["a"], "path_globs": ["*"], "kind": ""}]}
        )


def test_consumer_and_mise_config_validation_fails_closed() -> None:
    with pytest.raises(PrePushConfigError):
        parse_prepush_config(
            {
                "checks": [{"check_id": "c", "argv": ["a"], "path_globs": ["*"]}],
                "generated_consumers": "bad",
            }
        )
    with pytest.raises(PrePushConfigError):
        parse_prepush_config(
            {
                "checks": [{"check_id": "c", "argv": ["a"], "path_globs": ["*"]}],
                "widen_on_unmatched": "bad",
            }
        )
    with pytest.raises(PrePushConfigError):
        parse_prepush_config(
            {
                "checks": [{"check_id": "c", "argv": ["a"], "path_globs": ["*"]}],
                "generated_consumers": ["not-a-map"],
            }
        )
    with pytest.raises(PrePushConfigError):
        parse_prepush_config(
            {
                "checks": [{"check_id": "c", "argv": ["a"], "path_globs": ["*"]}],
                "generated_consumers": [{"rule_id": 99}],
            }
        )
    with pytest.raises(PrePushConfigError):
        parse_prepush_config(
            {
                "checks": [{"check_id": "c", "argv": ["a"], "path_globs": ["*"]}],
                "generated_consumers": [
                    {"rule_id": "", "artifact_globs": ["a/**"], "consumer_check_ids": ["c"]}
                ],
            }
        )
    with pytest.raises(PrePushConfigError):
        parse_prepush_config(
            {
                "checks": [{"check_id": "c", "argv": ["a"], "path_globs": ["*"]}],
                "generated_consumers": [
                    {"rule_id": "r1", "artifact_globs": ["a/**"], "consumer_check_ids": ["c"]},
                    {"rule_id": "r1", "artifact_globs": ["b/**"], "consumer_check_ids": ["c"]},
                ],
            }
        )
    with pytest.raises(PrePushConfigError):
        parse_prepush_config(
            {
                "checks": [{"check_id": "c", "argv": ["a"], "path_globs": ["*"]}],
                "generated_consumers": [
                    {"rule_id": "r1", "artifact_globs": [], "consumer_check_ids": ["c"]}
                ],
            }
        )
    with pytest.raises(PrePushConfigError):
        parse_prepush_config(
            {
                "checks": [{"check_id": "c", "argv": ["a"], "path_globs": ["*"]}],
                "generated_consumers": [
                    {"rule_id": "r1", "artifact_globs": ["a/**"], "consumer_check_ids": []}
                ],
            }
        )
    with pytest.raises(PrePushConfigError):
        parse_prepush_config(
            {
                "checks": [{"check_id": "c", "argv": ["a"], "path_globs": ["*"]}],
                "generated_consumers": [
                    {"rule_id": "r1", "artifact_globs": ["a/**"], "consumer_check_ids": ["missing"]}
                ],
            }
        )
    with pytest.raises(PrePushConfigError):
        derive_checks_from_mise_toml("[broken")
    with pytest.raises(PrePushConfigError):
        derive_checks_from_mise_toml("[tasks.other]\nrun = 'echo hi'\n")
    with pytest.raises(PrePushConfigError):
        derive_checks_from_mise_toml("[tasks.check]\ndepends = ['missing']\n")


# ---------------------------------------------------------------------------
# #727: Generated-artifact -> downstream consumer dependency expansion
# ---------------------------------------------------------------------------


def test_generated_contract_change_pulls_in_downstream_consumer_checks() -> None:
    """Changing a generated client pulls in consumer typecheck & lint with zero consumer edits."""
    plan = plan_prepush_checks(
        ["py/api/schema.py", "clients/web/generated/api_client.ts"],
        _sample_config(),
    )
    selected_ids = [c.check_id for c in plan.selected]
    assert "web-typecheck" in selected_ids
    assert "web-lint" in selected_ids
    assert plan.triggered_consumer_rules == ("openapi-web-client",)
    tsc = next(c for c in plan.selected if c.check_id == "web-typecheck")
    expected_reason = "generated-consumer:openapi-web-client:clients/web/generated/api_client.ts"
    assert expected_reason in tsc.reasons


def test_red_green_regenerated_contract_breaks_downstream_consumer(tmp_path: Path) -> None:
    """Red -> green (#727): regenerated contract breaks consumer typecheck and fails closed."""
    contract = tmp_path / "schemas" / "generated" / "api.json"
    contract.parent.mkdir(parents=True)
    consumer = tmp_path / "consumer" / "client_usage.json"
    consumer.parent.mkdir(parents=True)
    typecheck_script = tmp_path / "consumer" / "typecheck.py"

    # Contract narrowed field `status` from string -> enum; consumer still expects string.
    contract.write_text(json.dumps({"status_type": "enum"}), encoding="utf-8")
    consumer.write_text(json.dumps({"expected_status_type": "string"}), encoding="utf-8")
    typecheck_script.write_text(
        "import json, pathlib, sys\n"
        "c = json.loads(pathlib.Path(sys.argv[1]).read_text())\n"
        "u = json.loads(pathlib.Path(sys.argv[2]).read_text())\n"
        "if c['status_type'] != u['expected_status_type']:\n"
        "    print('TS2322: status type mismatch', file=sys.stderr)\n"
        "    sys.exit(1)\n",
        encoding="utf-8",
    )

    cfg = PrePushConfig(
        checks=(
            CheckRule(
                "backend-test",
                (sys.executable, "-c", "pass"),
                ("backend/**/*.py",),
                kind="test",
            ),
            CheckRule(
                "consumer-typecheck",
                (sys.executable, str(typecheck_script), str(contract), str(consumer)),
                ("consumer/**",),
                kind="typecheck",
            ),
        ),
        generated_consumers=(
            GeneratedConsumerRule(
                rule_id="contract-to-consumer",
                artifact_globs=("schemas/generated/**",),
                consumer_check_ids=("consumer-typecheck",),
            ),
        ),
    )

    # Only backend + regenerated contract changed; consumer was NOT edited by hand.
    plan = plan_prepush_checks(["backend/model.py", "schemas/generated/api.json"], cfg)
    assert [c.check_id for c in plan.selected] == ["backend-test", "consumer-typecheck"]
    assert plan.triggered_consumer_rules == ("contract-to-consumer",)

    # Red: executing the planned consumer typecheck fails closed.
    consumer_check = next(c for c in plan.selected if c.check_id == "consumer-typecheck")
    red = subprocess.run(consumer_check.argv, capture_output=True, text=True, check=False)
    assert red.returncode != 0
    assert "TS2322" in red.stderr

    # Green: update consumer to match regenerated contract; check now passes.
    consumer.write_text(json.dumps({"expected_status_type": "enum"}), encoding="utf-8")
    green = subprocess.run(consumer_check.argv, capture_output=True, text=True, check=False)
    assert green.returncode == 0


# ---------------------------------------------------------------------------
# #729: Clean detached worktree at pinned SHA verification
# ---------------------------------------------------------------------------


def test_parse_git_status_porcelain_and_z_format() -> None:
    assert parse_git_status_porcelain("") == (False, ())
    assert parse_git_status_porcelain("\n  \n") == (False, ())
    assert parse_git_status_porcelain("?? new.txt\n?? dir/tmp.log\n") == (
        False,
        ("new.txt", "dir/tmp.log"),
    )
    assert parse_git_status_porcelain(" M py/mod.py\n?? scratch.txt\n") == (
        True,
        ("scratch.txt",),
    )
    assert parse_git_status_porcelain("?? spaced file.txt\0") == (
        False,
        ("spaced file.txt",),
    )
    assert parse_git_status_porcelain_z("R  new.py\0old.py\0?? untracked name.txt\0") == (
        True,
        ("untracked name.txt",),
    )


def test_verify_detached_worktree_accepts_clean_detached_at_pinned_sha() -> None:
    state = WorktreeState(
        head_sha=SHA_A.upper(),
        is_detached=True,
        is_dirty=False,
        untracked_files=(),
        branch=None,
    )
    res = verify_detached_worktree(state, pinned_sha=SHA_A)
    assert res.accepted is True
    assert res.violations == ()
    assert res.head_sha == SHA_A
    assert res.pinned_sha == SHA_A


def test_verify_detached_worktree_refuses_dirty_untracked_wrong_sha_and_branch() -> None:
    dirty = verify_detached_worktree(
        WorktreeState(head_sha=SHA_A, is_detached=True, is_dirty=True),
        pinned_sha=SHA_A,
    )
    assert not dirty.accepted
    assert [v.code for v in dirty.violations] == [WorktreeViolationCode.DIRTY_WORKTREE]

    untracked = verify_detached_worktree(
        WorktreeState(
            head_sha=SHA_A,
            is_detached=True,
            is_dirty=False,
            untracked_files=("tmp.txt",),
        ),
        pinned_sha=SHA_A,
    )
    assert not untracked.accepted
    assert [v.code for v in untracked.violations] == [WorktreeViolationCode.UNTRACKED_FILES]

    wrong_sha = verify_detached_worktree(
        WorktreeState(head_sha=SHA_B, is_detached=True, is_dirty=False),
        pinned_sha=SHA_A,
    )
    assert not wrong_sha.accepted
    assert [v.code for v in wrong_sha.violations] == [WorktreeViolationCode.HEAD_SHA_MISMATCH]

    on_branch = verify_detached_worktree(
        WorktreeState(head_sha=SHA_A, is_detached=False, is_dirty=False, branch="feat/demo"),
        pinned_sha=SHA_A,
    )
    assert not on_branch.accepted
    assert [v.code for v in on_branch.violations] == [WorktreeViolationCode.NOT_DETACHED]
    assert "feat/demo" in on_branch.violations[0].detail

    bad_shas = verify_detached_worktree(
        WorktreeState(head_sha="not-a-sha", is_detached=True, is_dirty=False),
        pinned_sha="short",
    )
    assert not bad_shas.accepted
    assert {v.code for v in bad_shas.violations} == {
        WorktreeViolationCode.INVALID_PINNED_SHA,
        WorktreeViolationCode.INVALID_HEAD_SHA,
    }


class _ScriptedProcess:
    def __init__(self, exits: list[Exit]) -> None:
        self._exits = iter(exits)

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        stdin: bytes = b"",
        timeout: float | None = None,
    ) -> Exit:
        _ = (argv, cwd, env, stdin, timeout)
        return next(self._exits)

    def tee(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
    ) -> Exit:
        _ = (argv, cwd, env)
        return next(self._exits)

    def start(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
    ) -> Running:
        _ = (argv, cwd, env)
        raise NotImplementedError


def test_cligit_worktree_state_fails_closed_on_symbolic_ref_and_non_utf8(tmp_path: Path) -> None:
    # symbolic-ref exit 128 must raise GitError, NOT report is_detached=True
    proc_128 = _ScriptedProcess(
        [
            Exit(argv=(), status=0, stdout=f"{SHA_A}\n".encode(), stderr=b""),
            Exit(argv=(), status=128, stdout=b"", stderr=b"fatal: bad HEAD"),
        ]
    )
    with pytest.raises(GitError, match="symbolic-ref"):
        CliGit(proc_128, tmp_path).worktree_state(tmp_path)

    # symbolic-ref exit 1 with non-empty stderr must also raise GitError
    proc_stderr = _ScriptedProcess(
        [
            Exit(argv=(), status=0, stdout=f"{SHA_A}\n".encode(), stderr=b""),
            Exit(argv=(), status=1, stdout=b"", stderr=b"error: corrupt ref"),
        ]
    )
    with pytest.raises(GitError, match="symbolic-ref"):
        CliGit(proc_stderr, tmp_path).worktree_state(tmp_path)

    # non-UTF-8 bytes in `git status -z` output must raise GitError
    proc_bad_utf8 = _ScriptedProcess(
        [
            Exit(argv=(), status=0, stdout=f"{SHA_A}\n".encode(), stderr=b""),
            Exit(argv=(), status=1, stdout=b"", stderr=b""),
            Exit(argv=(), status=0, stdout=b"?? \xff\xfe\x00", stderr=b""),
        ]
    )
    with pytest.raises(GitError, match="UTF-8"):
        CliGit(proc_bad_utf8, tmp_path).worktree_state(tmp_path)


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        [
            "env",
            "-u",
            "GIT_DIR",
            "-u",
            "GIT_WORK_TREE",
            "-u",
            "GIT_INDEX_FILE",
            "-u",
            "GIT_COMMON_DIR",
            "git",
            "-C",
            str(repo),
            *args,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_git_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "hello.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "hello.py")
    _git(repo, "commit", "-m", "initial")
    return _git(repo, "rev-parse", "HEAD")


def test_adapter_and_cli_detached_worktree_end_to_end(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    pinned_sha = _init_git_repo(repo)
    detached = tmp_path / "detached"
    _git(repo, "worktree", "add", "--detach", str(detached), pinned_sha)

    # Disable showUntrackedFiles in repo config to prove --untracked-files=all still catches them
    _git(repo, "config", "status.showUntrackedFiles", "no")

    cli_git = CliGit(composition.process(), detached)

    # 1. Clean detached worktree at exact pinned_sha passes
    state = cli_git.worktree_state(detached)
    assert state.is_detached is True
    assert state.is_dirty is False
    assert state.untracked_files == ()
    assert state.head_sha == pinned_sha

    cfg_path = tmp_path / "prepush.json"
    cfg_path.write_text(
        json.dumps(
            {
                "checks": [
                    {
                        "check_id": "py-fmt",
                        "argv": ["ruff", "format", "--check", "."],
                        "path_globs": ["**/*.py"],
                        "kind": "formatter",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    rc = _run_cli(
        [
            "gate",
            "check",
            "--config",
            str(cfg_path),
            "--worktree",
            str(detached),
            "--pinned-sha",
            pinned_sha,
            "--json",
            "hello.py",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["accepted"] is True
    assert payload["worktree"]["accepted"] is True
    assert payload["plan"]["selected"][0]["check_id"] == "py-fmt"

    # 2. Mutable branch worktree at same SHA is refused (exit 1)
    rc_branch = _run_cli(
        [
            "gate",
            "check",
            "--worktree",
            str(repo),
            "--pinned-sha",
            pinned_sha,
            "--json",
        ]
    )
    assert rc_branch == 1
    branch_payload = json.loads(capsys.readouterr().out)
    assert branch_payload["accepted"] is False
    assert branch_payload["worktree"]["violations"][0]["code"] == "not_detached"

    # 3. Untracked file (with spaces) is refused even with showUntrackedFiles=no
    untracked_file = detached / "scratch file.tmp"
    untracked_file.write_text("oops\n", encoding="utf-8")
    rc_untracked = _run_cli(
        [
            "gate",
            "check",
            "--worktree",
            str(detached),
            "--pinned-sha",
            pinned_sha,
        ]
    )
    assert rc_untracked == 1
    text_out = capsys.readouterr().out
    assert "worktree REFUSE" in text_out
    assert "untracked_files" in text_out
    untracked_file.unlink()

    # 4. Modified tracked file in detached worktree is refused
    (detached / "hello.py").write_text("x = 2\n", encoding="utf-8")
    rc_dirty = _run_cli(
        [
            "gate",
            "check",
            "--worktree",
            str(detached),
            "--pinned-sha",
            pinned_sha,
            "--json",
        ]
    )
    assert rc_dirty == 1
    dirty_payload = json.loads(capsys.readouterr().out)
    assert dirty_payload["worktree"]["violations"][0]["code"] == "dirty_worktree"


def test_cli_and_app_fail_closed_error_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Conflicting --config and --mise-toml -> exit 2
    rc = _run_cli(["gate", "check", "--config", "a.toml", "--mise-toml", "mise.toml"])
    assert rc == 2
    assert "error:" in capsys.readouterr().err

    # --worktree without --pinned-sha -> exit 2
    rc2 = _run_cli(["gate", "check", "--worktree", str(tmp_path)])
    assert rc2 == 2
    assert "error:" in capsys.readouterr().err

    # Missing config file -> exit 2
    rc3 = _run_cli(["gate", "check", "--config", str(tmp_path / "nope.toml"), "a.py"])
    assert rc3 == 2
    assert "error:" in capsys.readouterr().err

    # Binary/non-UTF-8 config file -> exit 2 (wrapped in PrePushConfigError)
    bin_cfg = tmp_path / "binary.toml"
    bin_cfg.write_bytes(b"\xff\xfe\x00\x01")
    rc_bin = _run_cli(["gate", "check", "--config", str(bin_cfg), "a.py"])
    assert rc_bin == 2
    assert "cannot read pre-push config" in capsys.readouterr().err

    # Non-git directory -> GitError -> exit 2
    rc4 = _run_cli(["gate", "check", "--worktree", str(tmp_path), "--pinned-sha", SHA_A])
    assert rc4 == 2
    assert "error:" in capsys.readouterr().err

    # Nothing provided -> exit 2
    rc5 = _run_cli(["gate", "check"])
    assert rc5 == 2
    assert "error:" in capsys.readouterr().err

    # Default mise.toml loading via app.gate.check
    mise_file = tmp_path / "mise.toml"
    mise_file.write_text("[tasks.check]\nrun = 'ruff format --check .'\n", encoding="utf-8")
    report = gate_app.check(["a.py"], mise_toml_path=mise_file, git=composition.git())
    assert report.accepted is True
    assert report.plan is not None
    assert report.plan.selected[0].check_id == "check"
    assert "run  check" in format_prepush_gate_report(report)
    assert prepush_gate_report_payload(report)["worktree"] is None

    # Adapter error on non-git dir raises GitError
    with pytest.raises(GitError):
        CliGit(composition.process(), tmp_path).worktree_state(tmp_path)

    # Report formatting with skipped checks
    plan = plan_prepush_checks(["py/a.py"], _sample_config())
    formatted = format_prepush_gate_report(PrePushGateReport(plan=plan, worktree=None))
    assert "skip web-typecheck" in formatted
