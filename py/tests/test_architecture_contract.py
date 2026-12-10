"""The `tau_architecture` import-linter contract type (TEP-0004, "The check")."""

import json
from pathlib import Path
from typing import Any

import grimp
import pytest

from tau_dev.architecture import ArchitectureContract, Break, Model, breaks, load

REGISTRY: dict[str, Any] = {
    "layers": {
        "contracts": {"rank": 0, "may_import": []},
        "domain": {"rank": 1, "may_import": ["contracts"]},
        "app": {"rank": 2, "may_import": ["domain", "contracts"]},
        "adapters": {"rank": 2, "may_import": ["contracts"]},
        "composition": {"rank": 3, "may_import": ["app", "adapters", "domain", "contracts"]},
        "entrypoints": {"rank": 4, "may_import": ["composition", "contracts"]},
    },
    "testing": {"may_import": ["contracts"]},
    "paths": {
        "port": "contracts/{port}.py",
        "driver": "adapters/{port}/{driver}.py",
        "fake": "testing/fakes/{port}.py",
        "suite": "testing/conformance/{port}.py",
        "actions": "app",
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
    ("x.entrypoints.cli", "x.composition"),
    ("x.entrypoints.cli", "x.entrypoints.render"),
    ("x.composition", "x.app.bus.message"),
    ("x.composition", "x.adapters.bus.nats"),
    ("x.app.bus.message", "x.domain.bus"),
    ("x.app.bus.message", "json"),
    ("x.domain.bus", "x.contracts.bus"),
    ("x.adapters.bus.nats", "x.contracts.bus"),
    ("x.adapters.bus.nats", "nats"),
    ("x.adapters.bus.nats.codec", "nats"),
    ("x.testing.fakes.bus", "x.contracts.bus"),
]


def _model(root: str = "x") -> Model:
    return load(REGISTRY, root)


def _graph(*imports: tuple[str, str]) -> grimp.ImportGraph:
    graph = grimp.ImportGraph()
    graph.add_module("x")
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
        ("x.app.bus.message", "x.testing.fakes.bus", "app may not import testing"),
        ("x.testing.fakes.bus", "x.app.bus.message", "testing may not import app"),
    ],
)
def test_a_layer_imports_only_what_it_may_import(importer: str, imported: str, reason: str) -> None:
    assert breaks(_model(), _graph((importer, imported))) == [Break(importer, imported, reason)]


@pytest.mark.parametrize("importer", ["x.app.bus.message", "x.adapters.env.os", "x.composition"])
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


@pytest.mark.parametrize(
    ("importer", "imported", "reason"),
    [
        ("x.domain.bus", "x", "x is in no layer"),
        ("x", "x.adapters.bus.nats", "x is in no layer"),
        ("x.contracts.bus", "x.helper", "x.helper is in no layer"),
    ],
)
def test_a_module_in_no_layer_bridges_nothing(importer: str, imported: str, reason: str) -> None:
    assert breaks(_model(), _graph((importer, imported))) == [Break(importer, imported, reason)]


@pytest.mark.parametrize(
    ("importer", "imported", "reason"),
    [
        ("x.adapters.bus.nats", "x.adapters", "x.adapters.bus may not import x.adapters"),
        ("x.adapters", "x.adapters.env.os", "x.adapters may not import x.adapters.env"),
    ],
)
def test_the_adapters_package_bridges_no_ports(importer: str, imported: str, reason: str) -> None:
    assert breaks(_model(), _graph((importer, imported))) == [Break(importer, imported, reason)]


def test_modules_outside_the_root_are_not_judged() -> None:
    assert breaks(_model(), _graph(("other.app", "other.adapters"), ("other.app", "nats"))) == []


def test_the_drivers_layer_and_owners_are_read_from_the_model() -> None:
    layers = {"outbound" if k == "adapters" else k: v for k, v in REGISTRY["layers"].items()}
    paths = {**REGISTRY["paths"], "driver": "outbound/{port}/{driver}.py"}
    model = load({**REGISTRY, "layers": layers, "paths": paths}, "x")
    graph = grimp.ImportGraph()
    for importer, imported in [
        ("x.outbound.bus.nats", "nats"),
        ("x.outbound.bus.nats", "x.outbound.env.os"),
    ]:
        graph.add_import(importer=importer, imported=imported, line_number=1, line_contents="")
    assert breaks(model, graph) == [
        Break(
            "x.outbound.bus.nats",
            "x.outbound.env.os",
            "x.outbound.bus may not import x.outbound.env",
        )
    ]


def _contract(registry: Path, *, externals: bool = True) -> ArchitectureContract:
    return ArchitectureContract(
        name="architecture",
        session_options={"root_packages": ["x"], "include_external_packages": externals},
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


def test_the_contract_refuses_a_graph_without_its_root(tmp_path: Path) -> None:
    registry = tmp_path / "architecture.json"
    registry.write_text(json.dumps(REGISTRY), encoding="utf-8")
    graph = grimp.ImportGraph()
    graph.add_import(importer="other.app", imported="other.adapters")
    with pytest.raises(ValueError, match="root package x is not in the graph"):
        _contract(registry).check(graph, verbose=False)


def test_the_contract_refuses_a_graph_without_external_packages(tmp_path: Path) -> None:
    """Without them the graph holds no owned library, so the ownership rule could never fire."""
    registry = tmp_path / "architecture.json"
    registry.write_text(json.dumps(REGISTRY), encoding="utf-8")
    with pytest.raises(ValueError, match="include_external_packages"):
        _contract(registry, externals=False).check(_graph(), verbose=False)
