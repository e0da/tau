"""`docs.glossary`: GLOSSARY.md, rendered from the vocabulary registry."""

from __future__ import annotations

from pathlib import Path

from tau.adapters.vocabulary import load_glossary
from tau.domain.glossary import render_glossary


def _rendered(root: Path) -> str:
    return render_glossary(load_glossary(root / "schemas" / "vocabulary.cue"))


def check(root: Path) -> bool:
    """Whether the committed GLOSSARY.md is the registry's rendering."""
    path = root / "GLOSSARY.md"
    return path.is_file() and path.read_text(encoding="utf-8") == _rendered(root)


def render(root: Path) -> Path:
    """Write GLOSSARY.md from schemas/vocabulary.cue."""
    path = root / "GLOSSARY.md"
    path.write_text(_rendered(root), encoding="utf-8")
    return path
