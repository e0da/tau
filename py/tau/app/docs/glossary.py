"""`docs.glossary`: GLOSSARY.md, rendered from the vocabulary registry, and the words it retires."""

from __future__ import annotations

from pathlib import Path

from tau.adapters.docs_fs import tracked_texts
from tau.adapters.vocabulary import load_glossary, load_vocabulary_json
from tau.domain.glossary import forbidden, lint, render_glossary
from tau.domain.vocabulary import RenameManifest, derive_rename_manifest

LISTS_RETIRED_WORDS = frozenset(
    {"schemas/vocabulary.cue", "GLOSSARY.md", "docs/teps/3-vocabulary.md"}
)


def _registry(root: Path) -> Path:
    return root / "schemas" / "vocabulary.cue"


def check(root: Path) -> tuple[str, ...]:
    """Each problem: GLOSSARY.md is not the registry's rendering, or a tracked file uses a retired
    word outside a blockquote (the files that define the retired words are exempt)."""
    glossary = load_glossary(_registry(root))
    path = root / "GLOSSARY.md"
    fresh = path.is_file() and path.read_text(encoding="utf-8") == render_glossary(glossary)
    stale = () if fresh else ("GLOSSARY.md is missing or stale. Run `mise run docs:glossary`.",)
    rules = forbidden(glossary)
    return stale + tuple(
        problem
        for name, text in tracked_texts(root)
        if name not in LISTS_RETIRED_WORDS
        for problem in lint(name, text, rules)
    )


def render(root: Path) -> Path:
    """Write GLOSSARY.md from schemas/vocabulary.cue."""
    path = root / "GLOSSARY.md"
    path.write_text(render_glossary(load_glossary(_registry(root))), encoding="utf-8")
    return path


def plan(from_path: Path, to_path: Path) -> RenameManifest:
    """Derive a deterministic LSC rename manifest between two SKOS vocabulary registries."""
    return derive_rename_manifest(load_vocabulary_json(from_path), load_vocabulary_json(to_path))
