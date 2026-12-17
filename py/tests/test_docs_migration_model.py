"""Property and invariant tests for docs migration domain logic."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from tau.domain.docs_migration import (
    build_inventory,
    check_no_prose_docs,
    extract_doc_title,
    format_pointer,
    infer_issue_kind,
    is_core_path,
    is_valid_pointer,
    migrated_from_marker,
    parse_migrated_from,
    render_issue_body,
    rewrite_doc_links,
)


@given(n=st.integers(min_value=1, max_value=999_999))
def test_pointer_round_trip(n: int) -> None:
    rendered = format_pointer(n)
    assert is_valid_pointer(rendered) == n
    assert len(rendered.splitlines()) == 1


@given(text=st.text(min_size=0, max_size=80).filter(lambda s: not s.startswith("Moved to #")))
def test_non_pointer_text_is_rejected(text: str) -> None:
    assert is_valid_pointer(text) is None


@given(path=st.from_regex(r"docs/[a-z]{1,8}/[a-z0-9-]{1,12}\.md", fullmatch=True))
def test_migrated_from_marker_round_trip(path: str) -> None:
    body = f"{migrated_from_marker(path)}\n\n# Title\n"
    assert parse_migrated_from(body) == path


def test_inventory_partitions_all_markdown_files_disjointly() -> None:
    files = (
        ("README.md", "# Repo\n"),
        ("AGENTS.md", "# Agents\n"),
        ("docs/guides/a.md", "# Guide A\n"),
        ("docs/adrs/0001-x.md", "# ADR X\n"),
        ("docs/guides/p.md", "Moved to #7.\n"),
        ("docs/guides/ref.md", "# Referenced\n"),
        ("py/app.py", 'DOC = "docs/guides/ref.md"\n'),
    )
    inv = build_inventory(files)
    all_paths = {e.path for e in inv.entries}
    core_paths = {e.path for e in inv.core}
    mig_paths = {e.path for e in inv.to_migrate}
    ptr_paths = {e.path for e in inv.pointers}
    assert core_paths | mig_paths | ptr_paths == all_paths
    assert core_paths.isdisjoint(mig_paths)
    assert core_paths.isdisjoint(ptr_paths)
    assert mig_paths.isdisjoint(ptr_paths)
    assert "docs/guides/ref.md" in core_paths
    assert "docs/guides/p.md" in ptr_paths


def test_no_prose_docs_passes_when_all_non_core_docs_are_pointers() -> None:
    files = (
        ("docs/guides/a.md", format_pointer(12)),
        ("docs/specs/s.feature", "Feature: S\n"),
        ("docs/guides/used.md", "# Used\n"),
        ("scripts/check.sh", "cat docs/guides/used.md\n"),
    )
    assert check_no_prose_docs(files) == ()


def test_rewrite_doc_links_is_idempotent() -> None:
    text = "See [Guide](../guides/a.md) and [ADR](docs/adrs/0001-x.md#sec).\n"
    mapping = {"docs/guides/a.md": 10, "docs/adrs/0001-x.md": 11}
    once = rewrite_doc_links(text, "docs/specs/foo.md", mapping)
    twice = rewrite_doc_links(once, "docs/specs/foo.md", mapping)
    assert once == "See [Guide](#10) and [ADR](#11).\n"
    assert twice == once


def test_core_paths_and_frontmatter_metadata() -> None:
    assert is_core_path("tests/fixtures/sample.md") == "test-or-golden"
    fm_adr = '---\nid: adr-1\nkind: adr\ntitle: "My ADR"\n---\n\nBody\n'
    assert infer_issue_kind("docs/other/custom.md", fm_adr) == "adr"
    assert extract_doc_title("docs/other/custom.md", fm_adr) == "My ADR"
    assert extract_doc_title("docs/other/plain-name.md", "Just text\n") == "plain-name"


def test_rewrite_doc_links_ignores_external_and_unknown_targets() -> None:
    text = (
        "[Ext](https://example.com) [Frag](#top) [Root](/docs/guides/a.md) "
        "[Unknown](docs/guides/missing.md)\n"
    )
    out = rewrite_doc_links(text, "README.md", {"docs/guides/a.md": 5})
    assert out == (
        "[Ext](https://example.com) [Frag](#top) [Root](#5) [Unknown](docs/guides/missing.md)\n"
    )


def test_render_issue_body_is_idempotent_and_no_prose_ignores_root_files() -> None:
    body = render_issue_body("docs/guides/a.md", "# A\n")
    assert render_issue_body("docs/guides/a.md", body) == body
    assert check_no_prose_docs((("NOTES.md", "# Root note\n"),)) == ()
