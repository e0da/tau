"""Governed docs (`docs.check`) and the docs rendered from them (`docs.index`, `docs.glossary`)."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from tau.adapters.docs_fs import load_governed_docs
from tau.app.docs import glossary
from tau.domain.docs import (
    README_CLI_MARKER,
    README_DOCS_MARKER,
    GovernedDoc,
    check_generated_section,
    render_index,
    render_readme_cli_section,
    render_readme_docs_section,
    update_generated_section,
    validate_graph,
)
from tau.domain.spine_gate import evaluate_gate_c


@dataclass(frozen=True, slots=True)
class DocsResult:
    doc_count: int
    index_path: Path
    errors: tuple[str, ...] = ()
    stale: bool = False
    glossary_errors: tuple[str, ...] = ()
    readme_errors: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return (
            not self.errors
            and not self.stale
            and not self.glossary_errors
            and not self.readme_errors
        )


def _check_readme(
    root: Path,
    docs: Sequence[GovernedDoc],
    cli_commands: Sequence[tuple[str, str]],
) -> tuple[str, ...]:
    readme_file = root / "README.md"
    if not readme_file.is_file():
        return ("README.md is missing.",)
    text = readme_file.read_text(encoding="utf-8")
    errors: list[str] = []
    cli_body = render_readme_cli_section(cli_commands)
    if not check_generated_section(text, README_CLI_MARKER, cli_body):
        errors.append(
            f"README.md generated section '{README_CLI_MARKER}' is stale. "
            "Run `mise run docs:generate`."
        )
    docs_body = render_readme_docs_section(docs)
    if not check_generated_section(text, README_DOCS_MARKER, docs_body):
        errors.append(
            f"README.md generated section '{README_DOCS_MARKER}' is stale. "
            "Run `mise run docs:generate`."
        )
    return tuple(errors)


def check(
    root: Path,
    *,
    cli_commands: Sequence[tuple[str, str]] | None = None,
) -> DocsResult:
    """Validate governed docs, check INDEX.md, GLOSSARY.md, and README.md are current."""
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
    readme_errors = _check_readme(root, docs, cli_commands) if cli_commands is not None else ()
    return DocsResult(
        doc_count=len(docs),
        index_path=index_file,
        stale=stale,
        glossary_errors=glossary.check(root),
        readme_errors=readme_errors,
    )


def render(
    root: Path,
    *,
    cli_commands: Sequence[tuple[str, str]],
) -> DocsResult:
    """Validate governed docs and regenerate docs/INDEX.md, GLOSSARY.md, and README.md sections."""
    schema_file = root / "schemas" / "doc-frontmatter.cue"
    index_file = root / "docs" / "INDEX.md"
    docs, errors = load_governed_docs(root, schema_file)
    errors.extend(validate_graph(docs))
    if errors:
        return DocsResult(doc_count=len(docs), index_path=index_file, errors=tuple(errors))
    index_file.write_text(render_index(docs), encoding="utf-8")
    glossary.render(root)
    readme_file = root / "README.md"
    if readme_file.is_file():
        text = readme_file.read_text(encoding="utf-8")
        text = update_generated_section(
            text, README_CLI_MARKER, render_readme_cli_section(cli_commands)
        )
        text = update_generated_section(text, README_DOCS_MARKER, render_readme_docs_section(docs))
        readme_file.write_text(text, encoding="utf-8")
    return DocsResult(doc_count=len(docs), index_path=index_file)
