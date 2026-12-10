"""The architecture registry (TEP-0004) vets, and refuses each seeded bug its fixtures name."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = REPO_ROOT / "schemas"
BASE = (SCHEMAS / "architecture.cue", SCHEMAS / "vocabulary.cue")
FIXTURES = sorted((SCHEMAS / "conformance" / "architecture").glob("*.cue"))

pytestmark = pytest.mark.skipif(shutil.which("cue") is None, reason="cue is a mise tool")


def _vet(*files: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["cue", "vet", "-c", *map(str, files)], capture_output=True, text=True, check=False
    )


def test_the_registry_vets() -> None:
    proc = _vet(*BASE)
    assert proc.returncode == 0, proc.stderr


def test_every_invariant_has_a_refusal_fixture() -> None:
    stems = {fixture.stem for fixture in FIXTURES}
    for invariant in ("ai1", "ai2", "ai3", "ai4", "ai5"):
        assert any(s.startswith(f"refuse-{invariant}-") for s in stems), invariant
    assert {s.split("-", 1)[0] for s in stems} == {"accept", "refuse"}


@pytest.mark.parametrize("fixture", FIXTURES, ids=lambda f: f.stem)
def test_an_overlay_vets_or_is_refused_as_its_fixture_says(fixture: Path) -> None:
    proc = _vet(*BASE, fixture)
    header = fixture.read_text(encoding="utf-8").splitlines()[2].removeprefix("// ")

    if fixture.stem.startswith("accept-"):
        assert header.startswith("accepts: "), fixture.name
        assert proc.returncode == 0, proc.stderr
    else:
        error = header.removeprefix("refuses: ")
        assert header.startswith("refuses: ") and error.strip(), f"{fixture.name}: no error named"
        assert proc.returncode != 0, f"{fixture.name} vetted, but must be refused"
        assert error in proc.stderr, proc.stderr


def _cycle(uses: Mapping[str, frozenset[str]]) -> list[str]:
    """A path that returns to its start through `uses`, or [] when there is none."""
    done: set[str] = set()

    def visit(node: str, path: list[str]) -> list[str]:
        if node in path:
            return [*path[path.index(node) :], node]
        if node in done:
            return []
        for nxt in sorted(uses.get(node, frozenset())):
            if found := visit(nxt, [*path, node]):
                return found
        done.add(node)
        return []

    for start in sorted(uses):
        if found := visit(start, []):
            return found
    return []


def test_cycle_finds_a_seeded_cycle() -> None:
    """AI4's seeded bug: config/file uses config."""
    assert _cycle({"config": frozenset({"config"})}) == ["config", "config"]
    assert _cycle({"config": frozenset({"env"}), "env": frozenset()}) == []
    assert _cycle({"a": frozenset({"b"}), "b": frozenset({"a"})}) == ["a", "b", "a"]


def test_ai4_no_driver_reaches_its_own_port_through_uses() -> None:
    exported = subprocess.run(
        ["cue", "export", *map(str, BASE), "-e", "architecture", "--out", "json"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    ports: dict[str, dict[str, dict[str, dict[str, list[str]]]]] = json.loads(exported)["ports"]
    uses = {
        port: frozenset(u for driver in entry["drivers"].values() for u in driver["uses"])
        for port, entry in ports.items()
    }
    assert {"config", "env", "process"} <= set(uses)
    assert _cycle(uses) == []
