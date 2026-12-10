"""`tau_architecture`: one import-linter contract type built from the architecture registry.

TEP-0004 "The check". It reads `schemas/generated/architecture.json` and judges every direct
import inside one root package. A layer reaches the rest through the layers it may import, so
indirect imports are allowed.
"""

import json
from pathlib import Path
from typing import cast, override

from grimp import ImportGraph
from importlinter import Contract, ContractCheck, fields, output

from tau.domain.architecture import Break, Model, load
from tau.domain.architecture import breaks as _breaks

__all__ = ["ArchitectureContract", "Break", "Model", "breaks", "load"]


def breaks(model: Model, graph: ImportGraph) -> list[Break]:
    """Every direct import inside the root package that the model forbids."""
    inside = [m for m in graph.modules if m == model.root or m.startswith(f"{model.root}.")]
    return _breaks(model, {m: graph.find_modules_directly_imported_by(m) for m in inside})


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
