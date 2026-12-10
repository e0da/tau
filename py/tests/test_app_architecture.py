"""`architecture.check` counts one checkout by its own registry, through its ports (TEP-0010)."""

import json
from pathlib import Path

from tau.app.architecture import REGISTRY, check
from tau.domain.architecture import Counts
from tau.testing.fakes.import_graph import FakeImportGraph
from tau.testing.fakes.source_tree import FakeSourceTree

ROOT = Path("/checkout")
MODEL: dict[str, object] = {
    "layers": {
        "domain": {"may_import": []},
        "app": {"may_import": ["domain"]},
    },
    "testing": {"may_import": []},
    "paths": {
        "port": "contracts/{port}.py",
        "driver": "adapters/{port}/{driver}.py",
        "fake": "testing/fakes/{port}.py",
        "suite": "testing/conformance/{port}.py",
        "actions": "app",
    },
    "ports": {},
    "programs": {},
}


def test_a_checkout_without_a_registry_is_not_counted() -> None:
    assert check(ROOT, "x", source_tree=FakeSourceTree(), import_graph=FakeImportGraph()) is None


def test_breaks_and_layout_problems_are_counted() -> None:
    tree = FakeSourceTree(
        {
            ROOT / REGISTRY: json.dumps(MODEL),
            ROOT / "py/x/domain/a.py": "",
            ROOT / "py/x/loose.py": "",
        }
    )
    graph = FakeImportGraph({"x.domain.a": frozenset({"x.app.b"}), "x.app.b": frozenset()})
    assert check(ROOT, "x", source_tree=tree, import_graph=graph) == Counts(contract=1, layout=1)
