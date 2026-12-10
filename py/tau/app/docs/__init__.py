"""Resource-oriented governed documentation actions (`docs.check`, `docs.index`).

The glossary is the child resource `docs.glossary`."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from tau.adapters.docs_fs import load_governed_docs
from tau.app.docs import glossary
from tau.domain.docs import render_index, validate_graph


@dataclass(frozen=True, slots=True)
class DocsResult:
    doc_count: int
    index_path: Path
    errors: tuple[str, ...] = ()
    stale: bool = False
    glossary_stale: bool = False

    @property
    def ok(self) -> bool:
        return not self.errors and not self.stale and not self.glossary_stale


def check(root: Path) -> DocsResult:
    """Validate governed docs and verify docs/INDEX.md and GLOSSARY.md are up to date."""
    schema_file = root / "schemas" / "doc-frontmatter.cue"
    index_file = root / "docs" / "INDEX.md"
    docs, errors = load_governed_docs(root, schema_file)
    errors.extend(validate_graph(docs))
    if errors:
        return DocsResult(doc_count=len(docs), index_path=index_file, errors=tuple(errors))
    rendered = render_index(docs)
    stale = not index_file.is_file() or index_file.read_text(encoding="utf-8") != rendered
    return DocsResult(
        doc_count=len(docs),
        index_path=index_file,
        stale=stale,
        glossary_stale=not glossary.check(root),
    )


def index(root: Path) -> DocsResult:
    """Validate governed docs and regenerate docs/INDEX.md."""
    schema_file = root / "schemas" / "doc-frontmatter.cue"
    index_file = root / "docs" / "INDEX.md"
    docs, errors = load_governed_docs(root, schema_file)
    errors.extend(validate_graph(docs))
    if errors:
        return DocsResult(doc_count=len(docs), index_path=index_file, errors=tuple(errors))
    index_file.write_text(render_index(docs), encoding="utf-8")
    return DocsResult(doc_count=len(docs), index_path=index_file)
