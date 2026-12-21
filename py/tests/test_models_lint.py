"""Unit tests for `tau_dev.models_lint` (#648)."""

from __future__ import annotations

import ast
import re
import tomllib
from itertools import chain
from pathlib import Path

from tau.testing.quint import quint_spells_dir
from tau_dev.models_lint import (
    check_defect_module_names,
    check_orphaned_models,
    check_spells_quality,
    check_vendored_spell_duplicates,
    lint_models,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_repo_models_lint_clean() -> None:
    assert lint_models(REPO_ROOT) == []


def test_check_orphaned_models_flags_unregistered_qnt(tmp_path: Path) -> None:
    orphan = tmp_path / "models" / "unregistered" / "unregistered.qnt"
    orphan.parent.mkdir(parents=True)
    orphan.write_text("module unregistered {}\n", encoding="utf-8")

    errors = check_orphaned_models(tmp_path, {})
    assert errors == [
        "Orphaned Quint file not registered in schemas/models.cue: "
        "models/unregistered/unregistered.qnt"
    ]


def test_check_defect_module_names_flags_mismatch(tmp_path: Path) -> None:
    defect = tmp_path / "models" / "foo" / "foo_defects.qnt"
    defect.parent.mkdir(parents=True)
    defect.write_text("module foo_seeded_defects {}\n", encoding="utf-8")

    errors = check_defect_module_names(tmp_path)
    assert len(errors) == 1
    assert "models/foo/foo_defects.qnt" in errors[0]


def test_check_defect_module_names_accepts_uniform_name(tmp_path: Path) -> None:
    defect = tmp_path / "models" / "foo" / "foo_defects.qnt"
    defect.parent.mkdir(parents=True)
    defect.write_text("module foo_defects {}\n", encoding="utf-8")

    assert check_defect_module_names(tmp_path) == []


def test_check_spells_quality_flags_missing_docs_and_tests(tmp_path: Path) -> None:
    spell = tmp_path / "models" / "spells" / "bare.qnt"
    spell.parent.mkdir(parents=True)
    spell.write_text("module bare { pure val X = 1 }\n", encoding="utf-8")

    errors = check_spells_quality(tmp_path)
    assert any("missing `///` docstrings" in e for e in errors)
    assert any("missing embedded `run` unit test" in e for e in errors)


def test_check_vendored_spell_duplicates_flags_copy(tmp_path: Path) -> None:
    src = quint_spells_dir() / "fault_spells.qnt"
    dup = tmp_path / "models" / "my_model" / "fault_spells.qnt"
    dup.parent.mkdir(parents=True)
    dup.write_bytes(src.read_bytes())

    errors = check_vendored_spell_duplicates(tmp_path)
    assert len(errors) == 1
    assert "models/my_model/fault_spells.qnt" in errors[0]


def test_standalone_solver_stays_retired() -> None:
    project = tomllib.loads((REPO_ROOT / "py/pyproject.toml").read_text(encoding="utf-8"))
    assert not re.search(r"\bz3[-_.]+solver\b", repr(project), re.IGNORECASE)
    sources = chain.from_iterable(
        (REPO_ROOT / "py" / name).rglob("*.py") for name in ("tau", "tau_dev", "tests")
    )
    for path in sources:
        for node in ast.walk(ast.parse(path.read_bytes())):
            if isinstance(node, ast.Import):
                assert all(alias.name.split(".")[0] != "z3" for alias in node.names), path
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                assert (node.module or "").split(".")[0] != "z3", path
