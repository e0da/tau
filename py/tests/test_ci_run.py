"""`tau ci run`: one CI that runs tau's checks in tau and the overlay checks in an overlay."""

from __future__ import annotations

from pathlib import Path

from tau.adapters.overlay_fs import FsOverlay
from tau.app.ci import run
from tau.app.overlay import sync
from tau.domain.ci_plan import (
    INVALID_CHECK_TASK_EXIT,
    RepoKind,
    plan,
    validate_mise_check_task,
)


def test_tau_runs_its_own_checks() -> None:
    assert [s.argv for s in plan(RepoKind.TAU)] == [("mise", "run", "check")]


def test_an_overlay_checks_its_lock_config_and_repo_checks() -> None:
    assert [s.argv for s in plan(RepoKind.OVERLAY)] == [
        ("uv", "lock", "--check"),
        ("tau", "overlay", "pin", "check"),
        ("tau", "overlay", "sync", "--validate"),
        ("mise", "run", "check"),
    ]


def test_run_stops_at_the_first_failing_stage_and_returns_its_code() -> None:
    seen: list[tuple[str, ...]] = []

    def runner(argv: tuple[str, ...]) -> int:
        seen.append(argv)
        return 4 if argv[0] == "uv" else 0

    assert run(kind=RepoKind.OVERLAY, runner=runner) == 4
    assert seen == [("uv", "lock", "--check")]


def test_run_outside_tau_and_any_overlay_is_refused(tmp_path: Path) -> None:
    assert run(start=tmp_path) == 5


def test_validate_refuses_a_conflict_and_never_writes(tmp_path: Path) -> None:
    repo, target = tmp_path / "o", tmp_path / "home" / "config.toml"
    (repo / "config").mkdir(parents=True)
    (repo / "config" / "tau.toml").write_text('[bus]\nurl = "x"\n', encoding="utf-8")
    assert sync(validate=True, store=FsOverlay(repo, target)) == 4
    (repo / "config" / "tau.toml").write_text("[team]\nsize = 3\n", encoding="utf-8")
    assert sync(validate=True, store=FsOverlay(repo, target)) == 0
    assert not target.exists()


def test_an_overlay_with_its_own_mise_and_schemas_is_still_an_overlay(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "tau.toml").write_text("", encoding="utf-8")
    (tmp_path / "schemas").mkdir()
    (tmp_path / "mise.toml").write_text('[tasks.check]\nrun = "pytest"\n', encoding="utf-8")
    seen: list[tuple[str, ...]] = []

    def runner(argv: tuple[str, ...]) -> int:
        seen.append(argv)
        return 0

    assert run(start=tmp_path, runner=runner) == 0
    assert seen == [s.argv for s in plan(RepoKind.OVERLAY)]


def test_validate_mise_check_task_accepts_non_empty_run_or_depends() -> None:
    assert validate_mise_check_task('[tasks.check]\nrun = "pytest"\n') is None
    assert validate_mise_check_task('[tasks.check]\nrun = ["ruff check", "pytest"]\n') is None
    assert validate_mise_check_task('[tasks.check]\ndepends = ["lint", "test"]\n') is None


def test_validate_mise_check_task_rejects_missing_invalid_or_empty() -> None:
    for bad in (
        None,
        "not valid = [toml",
        '[tools]\npython = "3.13"\n',
        '[tasks.check]\nrun = "   "\n',
        '[tasks.check]\nrun = ["", "  "]\n',
        "[tasks.check]\ndepends = []\n",
        '[tasks.check]\nrun = ""\ndepends = []\n',
    ):
        err = validate_mise_check_task(bad)
        assert err is not None
        assert "[tasks.check]" in err


def test_overlay_missing_mise_toml_fails_loudly_with_exit_2(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "tau.toml").write_text("", encoding="utf-8")
    seen: list[tuple[str, ...]] = []

    def runner(argv: tuple[str, ...]) -> int:
        seen.append(argv)
        return 0

    assert run(start=tmp_path, runner=runner) == INVALID_CHECK_TASK_EXIT
    assert seen == []
