"""Pure assurance gate planner: maps changed files to the deterministic check plan (TEP-0001)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

GateTier = Literal["T1", "T2"]

ALL_CHECKS: tuple[str, ...] = (
    "docs:check",
    "ci:lint",
    "lint",
    "typecheck",
    "boundaries",
    "test",
    "mutate",
)

_CHECK_ARGV: dict[str, tuple[str, ...]] = {
    "docs:check": ("mise", "run", "docs:check"),
    "ci:lint": ("mise", "run", "ci:lint"),
    "lint": ("mise", "run", "lint"),
    "typecheck": ("mise", "run", "typecheck"),
    "boundaries": ("mise", "run", "boundaries"),
    "test": ("mise", "run", "test"),
    "mutate": ("mise", "run", "mutate"),
}

_INFRA_FILES: frozenset[str] = frozenset({"mise.toml", "lefthook.yml", ".gitleaks.toml"})


@dataclass(frozen=True, slots=True)
class GateCheck:
    """One check selected by `plan_gate`."""

    name: str
    argv: tuple[str, ...]
    scope: str


@dataclass(frozen=True, slots=True)
class GatePlan:
    """Deterministic, side-effect-free assurance plan for a set of changed files."""

    tier: GateTier
    changed_files: tuple[str, ...]
    checks: tuple[GateCheck, ...]
    skipped: tuple[tuple[str, str], ...]


def _classify_one(path: str) -> tuple[str, ...]:
    if path in _INFRA_FILES:
        result: tuple[str, ...] = ("infra",)
    elif path.startswith(".github/workflows/"):
        result = ("workflows",)
    elif path.startswith("schemas/"):
        result = ("schemas",)
    elif path.startswith("docs/") or path.endswith(".md"):
        result = ("docs",)
    elif path.startswith("py/tau/domain/") and path.endswith(".py"):
        result = ("python", "domain")
    elif path.startswith("py/") or path in ("pyproject.toml", "uv.lock"):
        result = ("python",)
    else:
        result = ("unknown",)
    return result


def _classify(files: Sequence[str]) -> set[str]:
    buckets: set[str] = set()
    for raw in files:
        if path := raw.strip().removeprefix("./"):
            buckets.update(_classify_one(path))
    return buckets


def plan_gate(changed_files: Sequence[str], *, tier: GateTier = "T1") -> GatePlan:
    """Select the minimal sound set of checks for `changed_files` at `tier`.

    Infra (`mise.toml`, `lefthook.yml`, `.gitleaks.toml`) and unrecognized paths widen
    conservatively to all core checks (TEP-0001).
    """
    normalized = tuple(f.strip().removeprefix("./") for f in changed_files if f.strip())
    buckets = _classify(normalized)
    widen = "infra" in buckets or "unknown" in buckets

    selected: list[GateCheck] = []
    skipped: list[tuple[str, str]] = []

    def decide(name: str, run: bool, scope: str, skip_reason: str) -> None:
        if run:
            selected.append(GateCheck(name=name, argv=_CHECK_ARGV[name], scope=scope))
        else:
            skipped.append((name, skip_reason))

    run_docs = widen or "docs" in buckets or "schemas" in buckets
    decide(
        "docs:check",
        run_docs,
        "widen" if widen else ("schemas" if "schemas" in buckets else "docs"),
        "no docs or schema files changed",
    )

    run_ci_lint = "workflows" in buckets or "infra" in buckets
    decide(
        "ci:lint",
        run_ci_lint,
        "infra" if "infra" in buckets else "workflows",
        "no workflow files changed",
    )

    run_python = widen or "python" in buckets or "schemas" in buckets
    py_scope = "widen" if widen else ("schemas" if "schemas" in buckets else "python")
    for name in ("lint", "typecheck", "boundaries", "test"):
        decide(name, run_python, py_scope, "no python or schema files changed")

    run_mutate = "domain" in buckets
    decide("mutate", run_mutate, "changed-domain", "no domain modules changed")

    return GatePlan(
        tier=tier,
        changed_files=normalized,
        checks=tuple(selected),
        skipped=tuple(skipped),
    )
