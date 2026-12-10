"""The vocabulary registry (TEP-0003) vets, and refuses each overlay its fixtures name."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
REGISTRY = REPO_ROOT / "schemas" / "vocabulary.cue"
FIXTURES = sorted((REPO_ROOT / "schemas" / "conformance" / "vocabulary").glob("*.cue"))

pytestmark = pytest.mark.skipif(shutil.which("cue") is None, reason="cue is a mise tool")


def _vet(*files: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["cue", "vet", "-c", *map(str, files)], capture_output=True, text=True, check=False
    )


def _expectation(fixture: Path) -> str:
    """The fixture's header: what it shows, and after `refuses: ` the error it must cause."""
    return fixture.read_text(encoding="utf-8").splitlines()[2].removeprefix("// ")


def test_the_registry_vets() -> None:
    proc = _vet(REGISTRY)
    assert proc.returncode == 0, proc.stderr


def test_every_fixture_is_an_accept_or_a_refuse() -> None:
    names = {fixture.stem.split("-", 1)[0] for fixture in FIXTURES}
    assert names == {"accept", "refuse"}


@pytest.mark.parametrize("fixture", FIXTURES, ids=lambda f: f.stem)
def test_an_overlay_vets_or_is_refused_as_its_fixture_says(fixture: Path) -> None:
    proc = _vet(REGISTRY, fixture)
    expected = _expectation(fixture)

    if fixture.stem.startswith("accept-"):
        assert proc.returncode == 0, proc.stderr
    else:
        assert proc.returncode != 0, f"{fixture.name} vetted, but must be refused"
        assert expected.removeprefix("refuses: ") in proc.stderr, proc.stderr
