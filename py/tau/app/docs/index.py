"""`docs.index`: docs/INDEX.md, generated from governed doc front matter."""

from __future__ import annotations

from pathlib import Path

from tau.adapters.docs_fs import load_governed_docs
from tau.app.docs import DocsResult
from tau.domain.docs import render_index, validate_graph


def render(root: Path) -> DocsResult:
    """Validate governed docs and regenerate docs/INDEX.md."""
    schema_file = root / "schemas" / "doc-frontmatter.cue"
    index_file = root / "docs" / "INDEX.md"
    docs, errors = load_governed_docs(root, schema_file)
    errors.extend(validate_graph(docs))
    if errors:
        return DocsResult(doc_count=len(docs), index_path=index_file, errors=tuple(errors))
    index_file.write_text(render_index(docs), encoding="utf-8")
    return DocsResult(doc_count=len(docs), index_path=index_file)
