"""`architecture.check` counts one checkout by its own registry, through its ports (TEP-0010)."""

import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from tau.adapters.process.subprocess import SubprocessProcess
from tau.adapters.source_tree.fs import FsSourceTree
from tau.app.architecture import REGISTRY, check
from tau.contracts.import_graph import ImportGraph
from tau.contracts.process import Exit, Process
from tau.contracts.source_tree import SourceTree
from tau.domain.architecture import Counts, report
from tau.testing.fakes.import_graph import FakeImportGraph
from tau.testing.fakes.process import Call, FakeProcess, Program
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


BASE = Path("/base")


def _ports(
    tree: SourceTree, graph: ImportGraph | None = None, process: Process | None = None
) -> dict[str, Any]:
    return {
        "source_tree": tree,
        "import_graph": graph or FakeImportGraph(),
        "process": process or FakeProcess({}),
    }


def _with_head(files: dict[Path, str]) -> FakeSourceTree:
    return FakeSourceTree({ROOT / REGISTRY: json.dumps(MODEL), **files})


def _base(tree: FakeSourceTree, process: FakeProcess) -> Counts | None:
    found = check(ROOT, "x", base=(BASE, "python"), **_ports(tree, process=process))
    assert found is not None
    return found.base


@dataclass
class _TreeWithBase:
    """The head from a fake, the base from disk."""

    head: SourceTree
    disk: SourceTree
    base: Path

    def sources(self, package: Path) -> Mapping[str, str]:
        return (self.disk if package.is_relative_to(self.base) else self.head).sources(package)

    def text(self, path: Path) -> str | None:
        return (self.disk if path.is_relative_to(self.base) else self.head).text(path)


def test_a_checkout_without_a_registry_is_not_counted() -> None:
    found = check(ROOT, "x", **_ports(FakeSourceTree()))
    assert found is None


def test_breaks_and_layout_problems_are_counted() -> None:
    tree = FakeSourceTree(
        {
            ROOT / REGISTRY: json.dumps(MODEL),
            ROOT / "py/x/domain/a.py": "",
            ROOT / "py/x/loose.py": "",
        }
    )
    graph = FakeImportGraph({"x.domain.a": frozenset({"x.app.b"}), "x.app.b": frozenset()})
    found = check(ROOT, "x", **_ports(tree, graph))
    assert found is not None
    assert found.head == Counts(contract=1, layout=1)


def _counts_program(contract: int, layout: int) -> Program:
    def run(call: Call) -> Exit:
        return Exit(
            call.argv, 0, json.dumps({"contract": contract, "layout": layout}).encode(), b""
        )

    return run


def test_a_checkout_is_measured_by_its_own_era_of_checker() -> None:
    """A base from before the checker moved into tau is measured by the tools it had then."""
    tree = _with_head({BASE / REGISTRY: "{}", BASE / "py/tau_dev/burndown.py": ""})
    process = FakeProcess({"python": _counts_program(7, 9)})
    assert _base(tree, process) == Counts(contract=7, layout=9)
    (call,) = process.calls
    assert "'tau_dev.burndown'" in call.argv[2]
    assert call.argv[3:] == ("--measure", str(BASE))


def test_a_checkout_with_the_checker_in_tau_is_measured_by_tau_architecture_check() -> None:
    tree = _with_head({BASE / REGISTRY: "{}", BASE / "py/tau/app/architecture/__init__.py": ""})
    process = FakeProcess({"python": _counts_program(1, 2)})
    assert _base(tree, process) == Counts(1, 2)
    assert process.calls[0].argv[3:] == ("architecture", "check", "--measure", str(BASE))


def test_a_checkout_with_no_registry_or_no_checker_is_not_measured() -> None:
    process = FakeProcess({})
    assert _base(_with_head({}), process) is None
    assert _base(_with_head({BASE / REGISTRY: "{}"}), process) is None


def test_the_checkouts_own_package_is_imported_even_with_safe_path_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PYTHONSAFEPATH drops the working directory from sys.path; the checker still runs."""
    (tmp_path / "schemas/generated").mkdir(parents=True)
    (tmp_path / REGISTRY).write_text("{}")
    tools = tmp_path / "py/tau_dev"
    tools.mkdir(parents=True)
    (tools / "__init__.py").write_text("")
    (tools / "burndown.py").write_text('print(\'{"contract": 7, "layout": 9}\')\n')
    monkeypatch.setenv("PYTHONSAFEPATH", "1")
    process = SubprocessProcess(lambda: dict(os.environ))
    found = check(
        ROOT,
        "x",
        base=(tmp_path, sys.executable),
        source_tree=_TreeWithBase(_with_head({}), FsSourceTree(), tmp_path),
        import_graph=FakeImportGraph(),
        process=process,
    )
    assert found is not None
    assert found.base == Counts(contract=7, layout=9)


def test_the_report_shows_both_counts_against_the_base() -> None:
    table, warnings = report(Counts(contract=60, layout=76), Counts(contract=60, layout=77))
    assert "| Contract breaks | 60 | 60 | 0 |" in table
    assert "| Layout problems | 76 | 77 | -1 |" in table
    assert warnings == []


def test_a_base_without_the_registry_shows_only_this_change() -> None:
    table, warnings = report(Counts(contract=60, layout=77), None)
    assert "| Contract breaks | 60 | not measured |  |" in table
    assert warnings == []


def test_a_rising_count_is_warned() -> None:
    _, warnings = report(Counts(contract=61, layout=77), Counts(contract=60, layout=77))
    assert warnings == ["::warning title=TEP-0004 burn-down::contract breaks rose from 60 to 61"]
