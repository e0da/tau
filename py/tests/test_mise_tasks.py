"""Check the repository's mise task and toolchain policy."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any, cast

_REPO_ROOT = Path(__file__).resolve().parents[2]
_MISE_TOML = _REPO_ROOT / "mise.toml"

# Legacy inline blocks tracked in #415 for extraction; do not add new ones.
_LEGACY_INLINE_TASKS = frozenset({"schemas:export", "check"})


def _is_inline_script(cmd: object) -> bool:
    return isinstance(cmd, str) and ("\n" in cmd or cmd.lstrip().startswith("#!/"))


def test_mise_toml_forbids_new_inline_shell_scripts() -> None:
    data: dict[str, Any] = tomllib.loads(_MISE_TOML.read_text(encoding="utf-8"))
    tasks: dict[str, Any] = data.get("tasks", {})
    offenders: list[str] = []
    for name, task in tasks.items():
        if name in _LEGACY_INLINE_TASKS or not isinstance(task, dict):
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
