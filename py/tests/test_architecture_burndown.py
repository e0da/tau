"""TEP-0004's burn-down report: the contract and layout counts, against the base, report only."""

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

import tau_dev
from tau_dev.burndown import Counts, main, measure, report
from tau_dev.layout import problems

TOOLS = Path(tau_dev.__file__).parent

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


def _checkout(path: Path, tree: dict[str, str], *, tools: bool = True) -> Path:
    """A checkout holding the exported registry, a `tau` package and, unless told not to, a copy of
    these tools."""
    (path / "schemas/generated").mkdir(parents=True)
    if tools:
        shutil.copytree(
            TOOLS, path / "py" / TOOLS.name, ignore=shutil.ignore_patterns("__pycache__")
        )
        rules = path / "py/tau/domain/architecture.py"
        rules.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(TOOLS.parent / "tau/domain/architecture.py", rules)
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


def test_a_checkout_is_measured_by_its_own_checker(tmp_path: Path) -> None:
    """A base whose folders or tools were since renamed is judged by the rules it had then."""
    root = _checkout(tmp_path, {}, tools=False)
    tools = root / "py/older_tools"
    tools.mkdir()
    (tools / "__init__.py").write_text("")
    (tools / "burndown.py").write_text('print(\'{"contract": 7, "layout": 9}\')\n')
    assert measure(root) == Counts(contract=7, layout=9)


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


def test_a_report_writes_the_summary_and_warns_without_failing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _checkout(tmp_path / "base", {})
    head = _checkout(tmp_path / "head", {"domain/send.py": "import tau.app.send\n"})
    summary = tmp_path / "summary.md"
    argv = ["--head", str(head), "--base", str(base), "--summary", str(summary), "--report"]
    assert main(argv) == 0
    assert "| Contract breaks | 1 | 0 | +1 |" in summary.read_text(encoding="utf-8")
    assert "contract breaks rose from 0 to 1" in capsys.readouterr().out


def test_a_checkout_with_two_development_packages_is_refused(tmp_path: Path) -> None:
    """Picking one by name would measure with the wrong rules without saying so."""
    root = _checkout(tmp_path, {})
    shutil.copytree(root / "py/tau_dev", root / "py/zz_tools")
    with pytest.raises(ValueError, match="tau_dev, zz_tools"):
        measure(root)


def test_the_checkouts_own_checker_runs_with_safe_path_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PYTHONSAFEPATH drops the working directory from sys.path; the checkout's tools still load."""
    root = _checkout(tmp_path, {}, tools=False)
    tools = root / "py/older_tools"
    tools.mkdir()
    (tools / "__init__.py").write_text("")
    (tools / "burndown.py").write_text('print(\'{"contract": 7, "layout": 9}\')\n')
    monkeypatch.setenv("PYTHONSAFEPATH", "1")
    assert measure(root) == Counts(contract=7, layout=9)


def test_without_report_any_count_fails(tmp_path: Path) -> None:
    """`architecture check` gates: a single break fails it unless only a report was asked for."""
    head = _checkout(tmp_path, {"domain/send.py": "import tau.app.send\n"})
    assert main(["--head", str(head)]) == 1
    assert main(["--head", str(head), "--report"]) == 0
