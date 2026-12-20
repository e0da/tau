"""Tests for shared Quint spells library, packaging helper, and anti-vendoring check (#648)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tau.testing.quint import (
    find_vendored_spell_duplicates,
    quint_spells_dir,
    run_quint_test,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPECTED_SPELLS = ("basic_spells.qnt", "tau_primitives.qnt", "fault_spells.qnt")


def test_quint_spells_dir_resolves_all_spells() -> None:
    spells_dir = quint_spells_dir()
    assert spells_dir == REPO_ROOT / "models" / "spells"
    for name in EXPECTED_SPELLS:
        assert (spells_dir / name).is_file(), f"Missing spell {name}"


@pytest.mark.parametrize("spell_name", EXPECTED_SPELLS)
def test_quint_spell_unit_tests_pass(spell_name: str) -> None:
    spell_path = quint_spells_dir() / spell_name
    result = run_quint_test(spell_path)
    assert result.ok, f"quint test failed for {spell_name}: {result.error or result.stderr}"
    assert len(result.passed) >= 1, f"Expected at least one passing run test in {spell_name}"


def test_find_vendored_spell_duplicates_clean_on_repo() -> None:
    assert find_vendored_spell_duplicates(REPO_ROOT / "models") == []


def test_find_vendored_spell_duplicates_flags_copy(tmp_path: Path) -> None:
    src = quint_spells_dir() / "basic_spells.qnt"
    vendored = tmp_path / "copied_spells" / "my_copy.qnt"
    vendored.parent.mkdir(parents=True)
    vendored.write_bytes(src.read_bytes())

    duplicates = find_vendored_spell_duplicates(tmp_path)
    assert duplicates == [(vendored, "basic_spells.qnt")]
