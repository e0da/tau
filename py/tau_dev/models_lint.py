"""Executable CI linter for Quint models and shared spells (#648)."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

from tau.testing.quint import find_vendored_spell_duplicates
from tau_dev.models_coverage import load_models_registry

_REPO_ROOT = Path(__file__).resolve().parents[2]
_MODULE_RE = re.compile(r"^module\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{", re.MULTILINE)
_RUN_TEST_RE = re.compile(r"^\s*run\s+[A-Za-z_][A-Za-z0-9_]*\s*=", re.MULTILINE)
_DOCSTRING_RE = re.compile(r"^\s*///", re.MULTILINE)

# Explicit legacy ratchet: multi-module defect file predating standard-modeling.
# Zero new entries may be added; remove once live_dashboard_defects.qnt is unified.
LEGACY_DEFECT_MODULE_RATCHET: frozenset[str] = frozenset(
    {
        "models/live_dashboard/live_dashboard_defects.qnt",
    }
)


def _registered_qnt_paths(models: dict[str, dict[str, Any]]) -> set[str]:
    registered: set[str] = set()
    for entry in models.values():
        for field in ("qnt", "defects_qnt"):
            val = entry.get(field)
            if isinstance(val, str):
                registered.add(val)
        for mod in entry.get("modules", []):
            if isinstance(mod, str):
                registered.add(mod)
    return registered


def _declared_modules(qnt_path: Path) -> list[str]:
    return _MODULE_RE.findall(qnt_path.read_text(encoding="utf-8"))


def check_orphaned_models(root: Path, models: dict[str, dict[str, Any]]) -> list[str]:
    """Verify every `models/<slug>/*.qnt` (excluding `models/spells/`) is registered."""
    models_dir = root / "models"
    if not models_dir.is_dir():
        return []
    registered = _registered_qnt_paths(models)
    errors: list[str] = []
    for qnt_file in sorted(models_dir.rglob("*.qnt")):
        rel = qnt_file.relative_to(root).as_posix()
        if rel.startswith("models/spells/"):
            continue
        if rel not in registered:
            errors.append(f"Orphaned Quint file not registered in schemas/models.cue: {rel}")
    return errors


def _expected_defect_modules(defects_path: Path) -> set[str]:
    stem = defects_path.stem
    expected = {stem}
    base_stem = stem.removesuffix("_defects")
    base_file = defects_path.with_name(f"{base_stem}.qnt")
    if base_file.is_file():
        for mod in _declared_modules(base_file):
            expected.add(f"{mod}_defects")
    return expected


def check_defect_module_names(root: Path) -> list[str]:
    """Verify every `*_defects.qnt` declares `module <slug>_defects`."""
    models_dir = root / "models"
    if not models_dir.is_dir():
        return []
    errors: list[str] = []
    for qnt_file in sorted(models_dir.rglob("*_defects.qnt")):
        rel = qnt_file.relative_to(root).as_posix()
        if rel.startswith("models/spells/") or rel in LEGACY_DEFECT_MODULE_RATCHET:
            continue
        declared = _declared_modules(qnt_file)
        expected = _expected_defect_modules(qnt_file)
        if not any(mod in expected for mod in declared):
            errors.append(
                f"{rel}: expected module in {sorted(expected)}, found {declared or ['<none>']}"
            )
    return errors


def check_spells_quality(root: Path) -> list[str]:
    """Verify every spell in `models/spells/*.qnt` has `///` docstrings and a `run` test."""
    spells_dir = root / "models" / "spells"
    if not spells_dir.is_dir():
        return ["Missing models/spells/ directory."]
    spell_files = sorted(spells_dir.glob("*.qnt"))
    if not spell_files:
        return ["No .qnt spell files found in models/spells/."]
    errors: list[str] = []
    for spell_file in spell_files:
        rel = spell_file.relative_to(root).as_posix()
        text = spell_file.read_text(encoding="utf-8")
        if not _DOCSTRING_RE.search(text):
            errors.append(f"{rel}: missing `///` docstrings.")
        if not _RUN_TEST_RE.search(text):
            errors.append(f"{rel}: missing embedded `run` unit test.")
    return errors


def check_vendored_spell_duplicates(root: Path) -> list[str]:
    """Verify zero vendored duplicates of `models/spells/` exist outside `models/spells/`."""
    models_dir = root / "models"
    if not models_dir.is_dir():
        return []
    errors: list[str] = []
    for dup_path, spell_name in find_vendored_spell_duplicates(models_dir):
        rel = dup_path.relative_to(root).as_posix()
        errors.append(
            f"{rel}: duplicates shared spell models/spells/{spell_name}; import it instead."
        )
    return errors


def lint_models(
    root: Path = _REPO_ROOT,
    models: dict[str, dict[str, Any]] | None = None,
) -> list[str]:
    """Run all Quint modeling standard lint checks and return error messages."""
    registry = load_models_registry(root) if models is None else models
    errors: list[str] = []
    errors.extend(check_orphaned_models(root, registry))
    errors.extend(check_defect_module_names(root))
    errors.extend(check_spells_quality(root))
    errors.extend(check_vendored_spell_duplicates(root))
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tau_dev.models_lint")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate Quint models and spells against docs/standards/modeling.md",
    )
    parser.parse_args(argv)

    errors = lint_models()
    if errors:
        for err in errors:
            print(f"models_lint: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
