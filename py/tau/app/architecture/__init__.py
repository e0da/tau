"""`architecture.check`: TEP-0004's contract and layout counts for one checkout (TEP-0010)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tau.contracts.import_graph import ImportGraph
from tau.contracts.process import Process
from tau.contracts.source_tree import SourceTree
from tau.domain.architecture import Counts, breaks, load, problems, report

REGISTRY = Path("schemas/generated/architecture.json")
# Each era's own checker, newest first: a checkout is measured by the rules it had then.
CHECKERS = (
    ("py/tau/app/architecture/__init__.py", "tau.entrypoints.cli", ("architecture", "check")),
    ("py/tau_dev/burndown.py", "tau_dev.burndown", ()),
)


@dataclass(frozen=True)
class Check:
    """One checkout's counts, its base's when given, and the report of both."""

    head: Counts
    base: Counts | None
    table: str
    warnings: tuple[str, ...]


def check(
    root: Path,
    package: str,
    *,
    base: tuple[Path, str] | None = None,
    source_tree: SourceTree,
    import_graph: ImportGraph,
    process: Process,
) -> Check | None:
    """Judge `package` in the checkout at `root` by its registry, and `base`, a checkout and the
    Python to run its own checker with, when given. None when `root` has no registry."""
    head = _count(root, package, source_tree, import_graph)
    if head is None:
        return None
    then = _measure(*base, process, source_tree) if base else None
    table, warnings = report(head, then)
    return Check(head, then, table, tuple(warnings))


def _count(
    root: Path, package: str, source_tree: SourceTree, import_graph: ImportGraph
) -> Counts | None:
    text = source_tree.text(root / REGISTRY)
    if text is None:
        return None
    registry: dict[str, Any] = json.loads(text)
    found = breaks(load(registry, package), import_graph.imports(package))
    layout = problems(registry, source_tree.sources(root / "py" / package))
    return Counts(contract=len(found), layout=len(layout))


def _measure(root: Path, python: str, process: Process, source_tree: SourceTree) -> Counts | None:
    """The counts of another checkout, by that checkout's own checker and registry, in its own
    process so its package is the one imported. None when it has neither to judge by."""
    if source_tree.text(root / REGISTRY) is None:
        return None
    found = next(
        ((m, args) for marker, m, args in CHECKERS if source_tree.text(root / marker) is not None),
        None,
    )
    if found is None:
        return None
    module, args = found
    first = (
        f"import runpy, sys; sys.path.insert(0, {str(root / 'py')!r}); "
        f"runpy.run_module({module!r}, run_name='__main__', alter_sys=True)"
    )
    argv = [python, "-c", first, *args, "--measure", str(root)]
    done = process.run(argv, cwd=root / "py").checked()
    return Counts(**json.loads(done.out))
