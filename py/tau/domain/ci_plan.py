"""What `tau ci run` runs, by the kind of repo it runs in: one CI for tau and every overlay."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import cast

INVALID_CHECK_TASK_EXIT = 2


class RepoKind(Enum):
    TAU = "tau"
    OVERLAY = "overlay"


@dataclass(frozen=True)
class Stage:
    name: str
    argv: tuple[str, ...]


_PLANS: dict[RepoKind, tuple[Stage, ...]] = {
    RepoKind.TAU: (Stage("repo checks", ("mise", "run", "check")),),
    RepoKind.OVERLAY: (
        Stage("lockfile is current", ("uv", "lock", "--check")),
        Stage("overlay pins match", ("tau", "overlay", "pin", "check")),
        Stage("config contribution merges", ("tau", "overlay", "sync", "--validate")),
        Stage("repo checks", ("mise", "run", "check")),
    ),
}


def plan(kind: RepoKind) -> tuple[Stage, ...]:
    """The stages for `kind`, in order; the first failure ends the run."""
    return _PLANS[kind]


def _has_non_blank_strings(value: object) -> bool:
    if not isinstance(value, list):
        return False
    items = cast("list[object]", value)
    return any(isinstance(item, str) and bool(item.strip()) for item in items)


def _check_task_is_non_empty(check: Mapping[str, object]) -> bool:
    run_val = check.get("run")
    depends_val = check.get("depends")
    has_run = (isinstance(run_val, str) and bool(run_val.strip())) or _has_non_blank_strings(
        run_val
    )
    return has_run or _has_non_blank_strings(depends_val)


def validate_mise_check_task(toml_text: str | None) -> str | None:
    """Return an error message if `mise.toml` is missing or omits a non-empty `[tasks.check]`."""
    if toml_text is None:
        return "mise.toml is missing; overlays must define a non-empty [tasks.check] in mise.toml."
    try:
        data: Mapping[str, object] = tomllib.loads(toml_text)
    except tomllib.TOMLDecodeError as exc:
        return (
            f"mise.toml is not valid TOML ({exc}); overlays must define a non-empty [tasks.check]."
        )
    tasks = data.get("tasks")
    check = cast("Mapping[str, object]", tasks).get("check") if isinstance(tasks, dict) else None
    if not isinstance(check, dict):
        return (
            "mise.toml is missing [tasks.check]; "
            "overlays must define a non-empty [tasks.check] with run or depends."
        )
    return (
        None
        if _check_task_is_non_empty(cast("Mapping[str, object]", check))
        else "mise.toml [tasks.check] is empty; define a non-empty run or depends."
    )
