"""docs check: GLOSSARY.md is the registry's rendering, and every governed directory exists."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tau.app import docs
from tau.domain.glossary import Entry, Forbidden, Glossary, Group, render_glossary
from tau.domain.vocabulary import Resource
from tau.entrypoints.cli import main

REPO_ROOT = Path(__file__).resolve().parents[2]

SMALL = Glossary(
    primitives=(Entry("log", "An append-only sequence.", ("Kreps",)),),
    groups=(
        Group(
            "Architecture", "Use only the layers you need.", (Entry("domain/", "Pure logic.", ()),)
        ),
        Group(
            "Runtime",
            None,
            (
                Entry(
                    "Package kind",
                    "A package's shape.",
                    (),
                    replaces=("archetype",),
                    never=(Forbidden(r"\b(complexity|package) tiers?\b", "package kind"),),
                ),
            ),
        ),
    ),
    resources=(Resource("bus", plural="buses"), Resource("message", parent="bus")),
    verbs=(("get", "standard", "Fetch one."),),
    events=(("created", "A resource was made."),),
    initialisms=(("CI", "continuous integration"),),
)


def test_render_lays_out_the_registry_in_reader_order() -> None:
    text = render_glossary(SMALL)

    headings = [line for line in text.splitlines() if line.startswith("#")]
    assert headings == [
        "# Glossary",
        "## Primitives",
        "## Architecture",
        "## Runtime",
        "## Resources",
        "## Verbs",
        "## Event words",
        "## Initialisms",
        "## Retired words",
    ]
    assert "| **log** | An append-only sequence. | Kreps |" in text
    assert "## Architecture\n\nUse only the layers you need.\n\n| Term | Meaning |" in text
    assert "| **`domain/`** | Pure logic. |" in text
    assert "| `bus` | — | `buses` |" in text
    assert "| `message` | `bus` | `messages` |" in text
    assert "| `get` | Standard | Fetch one. |" in text
    assert "| archetype | Package kind |" in text
    assert r"| `\b(complexity\|package) tiers?\b` | package kind |" in text
    assert text.startswith("<!-- Rendered from schemas/vocabulary.cue")
    assert text.endswith("|\n") and not text.endswith("\n\n")


def _root(tmp_path: Path) -> Path:
    """The repo, linked entry by entry, with a GLOSSARY.md of its own to change."""
    for entry in REPO_ROOT.iterdir():
        if entry.name != "GLOSSARY.md":
            (tmp_path / entry.name).symlink_to(entry)
    shutil.copy(REPO_ROOT / "GLOSSARY.md", tmp_path / "GLOSSARY.md")
    return tmp_path


def test_docs_check_fails_on_a_stale_or_missing_glossary(tmp_path: Path) -> None:
    root = _root(tmp_path)
    assert docs.check(root).ok

    glossary = root / "GLOSSARY.md"
    glossary.write_text(glossary.read_text(encoding="utf-8") + "\nHand edit.\n", encoding="utf-8")
    stale = docs.check(root)
    assert (stale.ok, stale.glossary_stale, stale.stale) == (False, True, False)

    glossary.unlink()
    assert docs.check(root).glossary_stale


def test_glossary_render_writes_what_docs_check_expects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _root(tmp_path)
    (root / "GLOSSARY.md").write_text("stale\n", encoding="utf-8")
    monkeypatch.chdir(root)

    with pytest.raises(SystemExit) as rendered:
        main(["docs", "glossary", "render"])
    assert rendered.value.code == 0
    assert capsys.readouterr().out == "wrote GLOSSARY.md\n"

    with pytest.raises(SystemExit) as checked:
        main(["docs", "check"])
    assert checked.value.code == 0


def test_docs_check_fails_when_a_governed_directory_is_missing(tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root / "docs").unlink()
    (root / "docs").mkdir()
    for entry in (REPO_ROOT / "docs").iterdir():
        if entry.name != "adrs":
            (root / "docs" / entry.name).symlink_to(entry)

    assert "docs/adrs/ is missing" in docs.check(root).errors
