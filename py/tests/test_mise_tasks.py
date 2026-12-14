"""Check the repository's mise task and toolchain policy."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any, cast

_REPO_ROOT = Path(__file__).resolve().parents[2]
_MISE_TOML = _REPO_ROOT / "mise.toml"


def _is_inline_script(cmd: object) -> bool:
    return isinstance(cmd, str) and ("\n" in cmd or cmd.lstrip().startswith("#!/"))


def test_mise_toml_forbids_inline_shell_scripts() -> None:
    data: dict[str, Any] = tomllib.loads(_MISE_TOML.read_text(encoding="utf-8"))
    tasks: dict[str, Any] = data.get("tasks", {})
    offenders: list[str] = []
    for name, task in tasks.items():
        if not isinstance(task, dict):
            continue
        run: Any = cast(dict[str, Any], task).get("run")
        commands: list[object] = cast(list[object], run) if isinstance(run, list) else [run]
        if any(_is_inline_script(cmd) for cmd in commands):
            offenders.append(name)
    assert offenders == [], f"Inline shell scripts are forbidden in mise.toml: {offenders}"


def test_mise_installs_npm_tools_with_bun() -> None:
    data = tomllib.loads(_MISE_TOML.read_text(encoding="utf-8"))
    assert data["tools"]["bun"] == "latest"
    assert data["settings"]["npm"]["package_manager"] == "bun"


def test_repo_tasks_check_files_validates_required_files_and_symlink(tmp_path: Path) -> None:
    from tau_dev.repo_tasks import check_files

    assert check_files(tmp_path) == 1
    for name in ("LICENSE", "README.md", "AGENTS.md", "GLOSSARY.md", ".editorconfig", ".gitignore"):
        (tmp_path / name).write_text("ok\n", encoding="utf-8")
    assert check_files(tmp_path) == 1
    (tmp_path / "CLAUDE.md").symlink_to("AGENTS.md")
    assert check_files(tmp_path) == 0
