"""TEP-0004's burn-down report: the contract and layout counts, against the base, report only."""

import json
from pathlib import Path
from typing import Any

import pytest

from tau_lint.burndown import Counts, main, measure, report
from tau_lint.layout import problems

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
    "ports": {
        "bus": {"default": "nats", "drivers": {"nats": {"owns": ["nats"], "uses": [], "data": []}}}
    },
    "programs": {"tau": {"entrypoint": "tau.entrypoints.cli:main", "kind": "tool"}},
}

TREE = {
    "__init__.py": "",
    "contracts/__init__.py": "",
    "contracts/bus.py": "from typing import Protocol\nclass Bus(Protocol): ...\n",
    "domain/__init__.py": "",
    "domain/bus.py": "import tau.contracts.bus\n",
    "app/__init__.py": "",
    "app/send.py": "import tau.domain.bus\n",
}


def _checkout(path: Path, tree: dict[str, str]) -> Path:
    """A checkout holding the exported registry and a `tau` package."""
    (path / "schemas/generated").mkdir(parents=True)
    (path / "schemas/generated/architecture.json").write_text(json.dumps(REGISTRY))
    for name, text in {**TREE, **tree}.items():
        (path / "py/tau" / name).parent.mkdir(parents=True, exist_ok=True)
        (path / "py/tau" / name).write_text(text, encoding="utf-8")
    return path


def test_a_checkout_is_measured_with_its_own_package(tmp_path: Path) -> None:
    """The checkout's `tau` is judged, not the one installed with the tools."""
    root = _checkout(tmp_path, {"domain/send.py": "import tau.app.send\n"})
    layout = problems(REGISTRY, root / "py/tau")
    assert layout
    assert measure(root) == Counts(contract=1, layout=len(layout))


def test_a_checkout_without_the_registry_is_not_measured(tmp_path: Path) -> None:
    assert measure(tmp_path) is None


def test_the_report_shows_both_counts_against_the_base() -> None:
    table, warnings = report(Counts(contract=60, layout=76), Counts(contract=60, layout=77))
    assert "| Contract breaks | 60 | 60 | 0 |" in table
    assert "| Layout problems | 76 | 77 | -1 |" in table
    assert warnings == []


def test_a_base_without_the_registry_shows_only_this_change() -> None:
    table, warnings = report(Counts(contract=60, layout=77), None)
    assert "| Contract breaks | 60 | not measured |  |" in table
    assert warnings == []


@pytest.mark.parametrize(
    ("head", "warning"),
    [
        (Counts(contract=61, layout=77), "contract breaks rose from 60 to 61"),
        (Counts(contract=59, layout=78), "layout problems rose from 77 to 78"),
    ],
)
def test_a_rising_count_is_warned(head: Counts, warning: str) -> None:
    _, warnings = report(head, Counts(contract=60, layout=77))
    assert warnings == [f"::warning title=TEP-0004 burn-down::{warning}"]


def test_main_writes_the_summary_and_warns_without_failing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _checkout(tmp_path / "base", {})
    head = _checkout(tmp_path / "head", {"domain/send.py": "import tau.app.send\n"})
    summary = tmp_path / "summary.md"
    assert main(["--head", str(head), "--base", str(base), "--summary", str(summary)]) == 0
    assert "| Contract breaks | 1 | 0 | +1 |" in summary.read_text(encoding="utf-8")
    assert "contract breaks rose from 0 to 1" in capsys.readouterr().out
