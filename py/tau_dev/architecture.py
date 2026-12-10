"""`tau_architecture`: one import-linter contract type built from the architecture registry.

TEP-0004 "The check". It reads `schemas/generated/architecture.json` and judges every direct
import inside one root package. A layer reaches the rest through the layers it may import, so
indirect imports are allowed.
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast, override

from grimp import ImportGraph
from importlinter import Contract, ContractCheck, fields, output


@dataclass(frozen=True)
class Break:
    importer: str
    imported: str
    reason: str


def _within(module: str, package: str) -> bool:
    return module == package or module.startswith(f"{package}.")


@dataclass(frozen=True)
class Model:
    root: str
    may_import: Mapping[str, frozenset[str]]
    drivers: str
    owners: Mapping[str, str]
    programs: Mapping[str, str]

    def layer(self, module: str) -> str | None:
        parts = module.split(".")
        return (
            parts[1]
            if parts[0] == self.root and parts[1:2] and parts[1] in self.may_import
            else None
        )

    def port(self, module: str) -> str | None:
        parts = module.split(".")
        return ".".join(parts[:3]) if self.layer(module) == self.drivers and parts[2:] else None

    def program(self, module: str) -> str | None:
        return next((name for m, name in self.programs.items() if _within(module, m)), None)


def load(registry: Mapping[str, Any], root: str) -> Model:
    """The model of one root package, from the exported registry."""
    layers = cast("dict[str, dict[str, list[str]]]", registry["layers"])
    ports = cast("dict[str, dict[str, dict[str, dict[str, list[str]]]]]", registry["ports"])
    programs = cast("dict[str, dict[str, str]]", registry["programs"])
    driver = cast("dict[str, str]", registry["paths"])["driver"]
    return Model(
        root=root,
        may_import={
            **{layer: frozenset(entry["may_import"]) for layer, entry in layers.items()},
            # `testing` sits outside the layers, and no layer's may_import names it
            "testing": frozenset(cast("dict[str, list[str]]", registry["testing"])["may_import"]),
        },
        drivers=driver.split("/")[0],
        owners={
            library: f"{root}."
            + driver.format(port=port, driver=name).removesuffix(".py").replace("/", ".")
            for port, entry in ports.items()
            for name, owned in entry["drivers"].items()
            for library in owned["owns"]
        },
        programs={
            entry["entrypoint"].split(":")[0]: name
            for name, entry in programs.items()
            if entry["entrypoint"].startswith(f"{root}.")
        },
    )


def _layers(model: Model, importer: str, imported: str) -> str | None:
    source, target = model.layer(importer), model.layer(imported)
    if source and target and target != source and target not in model.may_import[source]:
        return f"{source} may not import {target}"
    return None


def _unlayered(model: Model, importer: str, imported: str) -> str | None:
    if not _within(imported, model.root):
        return None
    loose = next((m for m in (importer, imported) if model.layer(m) is None), None)
    return f"{loose} is in no layer" if loose else None


def _owned(model: Model, importer: str, imported: str) -> str | None:
    owner = model.owners.get(imported)
    return f"{imported} is owned by {owner}" if owner and not _within(importer, owner) else None


def _ports(model: Model, importer: str, imported: str) -> str | None:
    if not model.layer(importer) == model.layer(imported) == model.drivers:
        return None
    source, target = model.port(importer) or importer, model.port(imported) or imported
    return f"{source} may not import {target}" if source != target else None


def _programs(model: Model, importer: str, imported: str) -> str | None:
    target = model.program(imported)
    if target and model.program(importer) != target:
        return f"program {target} is imported only from within it"
    return None


RULES: tuple[Callable[[Model, str, str], str | None], ...] = (
    _layers,
    _unlayered,
    _owned,
    _ports,
    _programs,
)


def breaks(model: Model, graph: ImportGraph) -> list[Break]:
    """Every direct import inside the root package that the model forbids."""
    return [
        Break(importer, imported, reason)
        for importer in sorted(m for m in graph.modules if _within(m, model.root))
        for imported in sorted(graph.find_modules_directly_imported_by(importer))
        for rule in RULES
        if (reason := rule(model, importer, imported))
    ]


class ArchitectureContract(Contract):
    """Configured with the exported `registry` and the `root_package` it judges."""

    registry = fields.StringField()
    root_package = fields.StringField()

    @override
    def check(self, graph: ImportGraph, verbose: bool) -> ContractCheck:
        registry = json.loads(Path(str(self.registry)).read_text(encoding="utf-8"))
        model = load(registry, str(self.root_package))
        if model.root not in graph.modules:
            raise ValueError(f"root package {model.root} is not in the graph")
        externals = str(self.session_options.get("include_external_packages")).lower() == "true"
        if model.owners and not externals:
            raise ValueError(
                "owned libraries are judged only with include_external_packages = true"
            )
        found = breaks(model, graph)
        return ContractCheck(kept=not found, metadata={"breaks": found})

    @override
    def render_broken_contract(self, check: ContractCheck) -> None:
        for each in cast("list[Break]", check.metadata["breaks"]):
            output.print_error(f"{each.importer} -> {each.imported}: {each.reason}")
