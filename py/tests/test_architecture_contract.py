"""The `tau_architecture` import-linter contract type (TEP-0004, "The check")."""

import json
from pathlib import Path
from typing import Any

import grimp
import pytest

from tau_lint.architecture import ArchitectureContract, Break, Model, breaks, load

REGISTRY: dict[str, Any] = {
    "layers": {
        "contracts": {"rank": 0, "may_import": []},
        "domain": {"rank": 1, "may_import": ["contracts"]},
        "app": {"rank": 2, "may_import": ["domain", "contracts"]},
        "adapters": {"rank": 2, "may_import": ["contracts"]},
        "bootstrap": {"rank": 3, "may_import": ["app", "adapters", "domain", "contracts"]},
        "entrypoints": {"rank": 4, "may_import": ["bootstrap", "contracts"]},
    },
    "ports": {
        "bus": {"default": "nats", "drivers": {"nats": {"owns": ["nats"], "uses": []}}},
        "env": {"default": "os", "drivers": {"os": {"owns": ["os"], "uses": []}}},
    },
    "programs": {
        "tau": {"entrypoint": "x.entrypoints.cli:main", "kind": "tool"},
        "export": {"entrypoint": "x.entrypoints.export:main", "kind": "tool"},
    },
}

ALLOWED = [
    ("x.entrypoints.cli", "x.bootstrap"),
    ("x.entrypoints.cli", "x.entrypoints.render"),
    ("x.bootstrap", "x.app.bus.message"),
    ("x.bootstrap", "x.adapters.bus.nats"),
    ("x.app.bus.message", "x.domain.bus"),
    ("x.app.bus.message", "json"),
    ("x.domain.bus", "x.contracts.bus"),
    ("x.adapters.bus.nats", "x.contracts.bus"),
    ("x.adapters.bus.nats", "nats"),
    ("x.adapters.bus.nats.codec", "nats"),
]


def _model(root: str = "x") -> Model:
    return load(REGISTRY, root)


def _graph(*imports: tuple[str, str]) -> grimp.ImportGraph:
    graph = grimp.ImportGraph()
    for importer, imported in [*ALLOWED, *imports]:
        graph.add_import(importer=importer, imported=imported, line_number=1, line_contents="")
    return graph


def test_the_imports_the_model_allows_break_nothing() -> None:
    assert breaks(_model(), _graph()) == []


@pytest.mark.parametrize(
    ("importer", "imported", "reason"),
    [
        ("x.app.bus.message", "x.adapters.bus.nats", "app may not import adapters"),
        ("x.adapters.bus.nats", "x.domain.bus", "adapters may not import domain"),
        ("x.entrypoints.cli", "x.app.bus.message", "entrypoints may not import app"),
        ("x.contracts.bus", "x.domain.bus", "contracts may not import domain"),
    ],
)
def test_a_layer_imports_only_what_it_may_import(importer: str, imported: str, reason: str) -> None:
    assert breaks(_model(), _graph((importer, imported))) == [Break(importer, imported, reason)]


@pytest.mark.parametrize("importer", ["x.app.bus.message", "x.adapters.env.os", "x.bootstrap"])
def test_only_its_owner_imports_an_owned_library(importer: str) -> None:
    assert breaks(_model(), _graph((importer, "nats"))) == [
        Break(importer, "nats", "nats is owned by x.adapters.bus.nats")
    ]


def test_adapter_ports_are_independent() -> None:
    assert breaks(_model(), _graph(("x.adapters.bus.nats", "x.adapters.env.os"))) == [
        Break(
            "x.adapters.bus.nats",
            "x.adapters.env.os",
            "x.adapters.bus may not import x.adapters.env",
        )
    ]


@pytest.mark.parametrize("importer", ["x.entrypoints.cli", "x.entrypoints.render"])
def test_only_its_own_modules_import_a_program(importer: str) -> None:
    """A helper that is in no program must not bridge two programs either."""
    assert breaks(_model(), _graph((importer, "x.entrypoints.export"))) == [
        Break(importer, "x.entrypoints.export", "program export is imported only from within it")
    ]


def test_modules_outside_the_root_are_not_judged() -> None:
    assert breaks(_model(), _graph(("other.app", "other.adapters"), ("other.app", "nats"))) == []


def _contract(registry: Path) -> ArchitectureContract:
    return ArchitectureContract(
        name="architecture",
        session_options={"root_packages": ["x"]},
        contract_options={"registry": str(registry), "root_package": "x"},
    )


def test_the_contract_reads_its_registry_and_reports_each_break(tmp_path: Path) -> None:
    registry = tmp_path / "architecture.json"
    registry.write_text(json.dumps(REGISTRY), encoding="utf-8")
    contract = _contract(registry)

    assert contract.check(_graph(), verbose=False).kept
    broken = contract.check(_graph(("x.app.bus.message", "nats")), verbose=False)
    assert not broken.kept
    assert broken.metadata == {
        "breaks": [Break("x.app.bus.message", "nats", "nats is owned by x.adapters.bus.nats")]
    }
