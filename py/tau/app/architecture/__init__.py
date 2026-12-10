"""`architecture.check`: TEP-0004's contract and layout counts for one checkout (TEP-0010)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tau.contracts.import_graph import ImportGraph
from tau.contracts.source_tree import SourceTree
from tau.domain.architecture import Counts, breaks, load, problems

REGISTRY = Path("schemas/generated/architecture.json")


def check(
    root: Path, package: str, *, source_tree: SourceTree, import_graph: ImportGraph
) -> Counts | None:
    """The counts of `package` in the checkout at `root`, judged by that checkout's registry. None
    when it has no registry."""
    text = source_tree.text(root / REGISTRY)
    if text is None:
        return None
    registry: dict[str, Any] = json.loads(text)
    found = breaks(load(registry, package), import_graph.imports(package))
    layout = problems(registry, source_tree.sources(root / "py" / package))
    return Counts(contract=len(found), layout=len(layout))
