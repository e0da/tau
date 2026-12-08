from __future__ import annotations

from pathlib import Path
from typing import Any

from tau.adapters.mutation_runner import (
    check_bare_pragmas_in_dir,
    execute_mutation_run,
    find_recorded_mutant,
    plan_diff_scope,
)
from tau.contracts.mutation import MutationOptions, MutationReport


def check_pragmas(target_dir: Path) -> list[str]:
    """Validate that no bare `# pragma: no mutate` exists under target_dir."""
    return check_bare_pragmas_in_dir(target_dir)


def show_recorded_mutant(results_path: Path, target: str) -> dict[str, Any] | None:
    """Look up a recorded mutant (killed or survived) without re-running the suite."""
    return find_recorded_mutant(results_path, target)


def run_mutation_suite(
    test_path: Path,
    target_dir: Path,
    module_prefix: str = "tau.domain.",
    options: MutationOptions | None = None,
) -> MutationReport:
    """Resource-oriented action: mutant.run."""
    opts = options or MutationOptions()
    unit_filter: dict[str, set[str] | None] | None = None
    extra_modules: set[str] | None = None
    if opts.diff_base is not None and opts.repo_root is not None:
        run_all, planned_units, planned_mods = plan_diff_scope(
            opts.repo_root, opts.diff_base, test_path
        )
        if not run_all:
            unit_filter = planned_units
            extra_modules = planned_mods
    return execute_mutation_run(
        test_path=test_path,
        target_dir=target_dir,
        module_prefix=module_prefix,
        options=opts,
        unit_filter=unit_filter,
        extra_modules=extra_modules,
    )
