"""Governed docs (`docs.check`) and the docs rendered from them (`docs.index`, `docs.glossary`)."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from tau.adapters.docs_fs import load_governed_docs
from tau.app.docs import glossary
from tau.domain.docs import render_index, validate_graph
from tau.domain.spine_gate import evaluate_gate_c


@dataclass(frozen=True, slots=True)
class DocsResult:
    doc_count: int
    index_path: Path
    errors: tuple[str, ...] = ()
    stale: bool = False
    glossary_errors: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.errors and not self.stale and not self.glossary_errors


def check(root: Path) -> DocsResult:
    """Validate governed docs, check INDEX.md and GLOSSARY.md are current, lint retired words."""
    schema_file = root / "schemas" / "doc-frontmatter.cue"
    index_file = root / "docs" / "INDEX.md"
    docs, errors = load_governed_docs(root, schema_file)
    errors.extend(validate_graph(docs))
    if errors:
        return DocsResult(doc_count=len(docs), index_path=index_file, errors=tuple(errors))
    specs_dir = root / "docs" / "specs"
    if specs_dir.is_dir():
        for spec_md in sorted(specs_dir.glob("*.md")):
            gate_c = evaluate_gate_c(spec_md.read_text(encoding="utf-8"))
            if gate_c.warning is not None:
                print(
                    f"WARNING: {spec_md.relative_to(root).as_posix()}: {gate_c.warning}",
                    file=sys.stderr,
                )
    rendered = render_index(docs)
    stale = not index_file.is_file() or index_file.read_text(encoding="utf-8") != rendered
    return DocsResult(
        doc_count=len(docs),
        index_path=index_file,
        stale=stale,
        glossary_errors=glossary.check(root),
    )
