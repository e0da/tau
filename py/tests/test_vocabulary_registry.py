"""The vocabulary registry (TEP-3) vets, and refuses each overlay its fixtures name."""

from __future__ import annotations

import importlib
import inspect
import json
import pkgutil
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, cast

import pytest

import tau.app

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
        error = expected.removeprefix("refuses: ")
        assert expected.startswith("refuses: ") and error.strip(), f"{fixture.name}: no error named"
        assert error in proc.stderr, proc.stderr


def test_no_never_pattern_forbids_a_registered_term_or_its_own_replacement() -> None:
    exported = subprocess.run(
        ["cue", "export", str(REGISTRY), "-e", "vocabulary", "--out", "json"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    vocabulary = json.loads(exported)
    entries = [*vocabulary["primitives"].values(), *vocabulary["terms"].values()]
    rules = [rule for entry in entries for rule in entry.get("never", [])]
    allowed = [
        *(t["pref_label"] for t in vocabulary["terms"].values()),
        *(rule["use"] for rule in rules),
    ]

    hits = [
        (rule["pattern"], text)
        for rule in rules
        for text in allowed
        if re.search(rule["pattern"], text, re.IGNORECASE)
    ]
    assert hits == []


MAX_VERBS = 53
MAX_DOMAIN_HEAD_TERMS = 140


def _export_vocabulary() -> dict[str, Any]:
    exported = subprocess.run(
        ["cue", "export", str(REGISTRY), "-e", "vocabulary", "--out", "json"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return cast(dict[str, Any], json.loads(exported))


def _used_app_verbs() -> frozenset[str]:
    modules = (
        tau.app.__name__,
        *(m.name for m in pkgutil.walk_packages(tau.app.__path__, prefix=f"{tau.app.__name__}.")),
    )
    return frozenset(
        name
        for module in modules
        for name, obj in inspect.getmembers(importlib.import_module(module), inspect.isfunction)
        if obj.__module__ == module and not name.startswith("_")
    )


def test_every_registered_verb_is_used_by_an_app_action() -> None:
    """Reflexion check: no registered verb may linger unused in schemas/vocabulary.cue."""
    vocabulary = _export_vocabulary()
    registered_verbs = {
        name for name, meta in vocabulary["verbs"].items() if meta["kind"] == "registered"
    }
    unused = sorted(registered_verbs - _used_app_verbs())
    assert unused == [], f"Unused registered verbs in schemas/vocabulary.cue: {unused}"


def test_verb_and_domain_head_ratchets() -> None:
    """Ratchet ceilings on total verbs and head=='domain' terms so sprawl only moves down."""
    vocabulary = _export_vocabulary()
    verb_count = len(vocabulary["verbs"])
    assert verb_count <= MAX_VERBS, f"Verb count {verb_count} exceeds ratchet ceiling {MAX_VERBS}"

    domain_head_terms = [
        term_id for term_id, term in vocabulary["terms"].items() if term["head"] == "domain"
    ]
    assert len(domain_head_terms) <= MAX_DOMAIN_HEAD_TERMS, (
        f"head=='domain' count {len(domain_head_terms)} exceeds ratchet ceiling "
        f"{MAX_DOMAIN_HEAD_TERMS}"
    )

    primitives = set(vocabulary["primitives"])
    misclassified = [
        (term_id, term["pref_label"], last_word)
        for term_id, term in vocabulary["terms"].items()
        if term["head"] == "domain"
        and (last_word := term["pref_label"].strip().lower().split()[-1]) in primitives
    ]
    assert misclassified == [], (
        f"Terms ending in a registered primitive must use that primitive as head: {misclassified}"
    )
