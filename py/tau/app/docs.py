"""Resource-oriented governed documentation actions (`docs.check`, `docs.index`)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from tau.contracts.docs import DocsStore, GovernedDocRecord
from tau.domain.docs import GovernedDoc, render_index, validate_graph


@dataclass(frozen=True, slots=True)
class DocsResult:
    doc_count: int
    index_path: Path
    errors: tuple[str, ...] = ()
    stale: bool = False

    @property
    def ok(self) -> bool:
        return not self.errors and not self.stale


def _to_domain(records: list[GovernedDocRecord]) -> list[GovernedDoc]:
    return [
        GovernedDoc(
            id=r.id,
            kind=r.kind,
            status=r.status,
            title=r.title,
            path=r.path,
            depends_on=r.depends_on,
            supersedes=r.supersedes,
            evidence=r.evidence,
            missing_evidence=r.missing_evidence,
        )
        for r in records
    ]


def check(store: DocsStore, root: Path) -> DocsResult:
    """Validate governed docs and verify docs/INDEX.md is up to date."""
    schema_file = root / "schemas" / "doc-frontmatter.cue"
    index_file = root / "docs" / "INDEX.md"
    records, errors = store.load_governed_docs(root, schema_file)
    docs = _to_domain(records)
    errors.extend(validate_graph(docs))
    if errors:
        return DocsResult(doc_count=len(docs), index_path=index_file, errors=tuple(errors))
    rendered = render_index(docs)
    stale = not index_file.is_file() or index_file.read_text(encoding="utf-8") != rendered
    return DocsResult(doc_count=len(docs), index_path=index_file, stale=stale)


def index(store: DocsStore, root: Path) -> DocsResult:
    """Validate governed docs and regenerate docs/INDEX.md."""
    schema_file = root / "schemas" / "doc-frontmatter.cue"
    index_file = root / "docs" / "INDEX.md"
    records, errors = store.load_governed_docs(root, schema_file)
    docs = _to_domain(records)
    errors.extend(validate_graph(docs))
    if errors:
        return DocsResult(doc_count=len(docs), index_path=index_file, errors=tuple(errors))
    index_file.write_text(render_index(docs), encoding="utf-8")
    return DocsResult(doc_count=len(docs), index_path=index_file)
