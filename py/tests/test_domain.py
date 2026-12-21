"""Behavioral and property-based tests for tau.domain."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tau.domain.ci_stats import CITelemetryEvent, render_summary_table, summarize_events
from tau.domain.docs import (
    GovernedDoc,
    extract_frontmatter,
    render_index,
    validate_graph,
)


def test_extract_frontmatter_valid() -> None:
    text = "---\nid: adr-0001\n---\n# Title\n"
    assert extract_frontmatter(text, "docs/adrs/0001.md") == "id: adr-0001\n"


def test_extract_frontmatter_missing_start() -> None:
    with pytest.raises(ValueError, match="missing YAML front matter"):
        extract_frontmatter("# No front matter\n", "docs/adrs/0001.md")


def test_extract_frontmatter_unterminated() -> None:
    with pytest.raises(ValueError, match="unterminated YAML front matter"):
        extract_frontmatter("---\nid: adr-0001\n# forgot closing fence\n", "docs/adrs/0001.md")


def test_validate_graph_catches_duplicates_and_dangling_refs() -> None:
    docs = [
        GovernedDoc("a", "adr", "accepted", "A", "docs/adrs/a.md"),
        GovernedDoc("a", "adr", "accepted", "A2", "docs/adrs/a2.md"),
        GovernedDoc(
            "b",
            "spec",
            "active",
            "B",
            "docs/specs/b.md",
            depends_on=("missing-dep",),
            supersedes=("missing-sup",),
        ),
    ]
    errors = validate_graph(docs)
    assert any("duplicate id 'a'" in e for e in errors)
    assert any("depends_on references unknown id 'missing-dep'" in e for e in errors)
    assert any("supersedes references unknown id 'missing-sup'" in e for e in errors)
    assert any("must depend on at least one model-* doc" in e for e in errors)
    assert any("executable .feature BDD file" in e for e in errors)


def test_validate_graph_enforces_executable_model_and_bdd_evidence() -> None:
    bad_docs = [
        GovernedDoc("model-1", "model", "active", "M1", "docs/models/m1.md"),
        GovernedDoc(
            "spec-1",
            "spec",
            "active",
            "S1",
            "docs/specs/s1.md",
            depends_on=("model-1",),
            evidence=("docs/specs/s1.feature",),
            missing_evidence=("docs/specs/s1.feature",),
        ),
    ]
    bad_errors = validate_graph(bad_docs)
    assert any("executable test_*_model.py proof" in e for e in bad_errors)
    assert any("evidence path does not exist" in e for e in bad_errors)

    good_docs = [
        GovernedDoc(
            "model-1",
            "model",
            "active",
            "M1",
            "docs/models/m1.md",
            evidence=("py/tests/test_m1_model.py",),
        ),
        GovernedDoc(
            "spec-1",
            "spec",
            "active",
            "S1",
            "docs/specs/s1.md",
            depends_on=("model-1",),
            evidence=("docs/specs/s1.feature",),
        ),
    ]
    assert validate_graph(good_docs) == []


@pytest.mark.parametrize(
    ("kind", "path"),
    [
        ("standard", "docs/guides/g.md"),
        ("guide", "docs/standards/s.md"),
        ("retro", "docs/principles/p.md"),
    ],
)
def test_validate_graph_refuses_a_kind_outside_its_directory(kind: str, path: str) -> None:
    errors = validate_graph([GovernedDoc("x", kind, "active", "X", path)])
    assert errors == [f"{path}: kind '{kind}' does not belong in {path.rsplit('/', 1)[0]}/"]


@pytest.mark.parametrize(
    ("kind", "path"),
    [
        ("architecture", "docs/architecture/a.md"),
        ("guide", "docs/guides/g.md"),
        ("standard", "docs/standards/s.md"),
        ("principle", "docs/principles/p.md"),
    ],
)
def test_validate_graph_accepts_each_kind_in_its_directory(kind: str, path: str) -> None:
    assert validate_graph([GovernedDoc("x", kind, "active", "X", path)]) == []


def test_render_index_is_deterministic_and_sorted() -> None:
    docs = [
        GovernedDoc("b", "guide", "active", "B", "docs/guides/b.md", depends_on=("a",)),
        GovernedDoc("a", "adr", "accepted", "A", "docs/adrs/a.md"),
    ]
    rendered = render_index(docs)
    assert rendered.index("`a`") < rendered.index("`b`")
    assert "[A](adrs/a.md)" in rendered
    assert "`a`" in rendered.splitlines()[-1]


@given(
    durations=st.lists(st.integers(min_value=0, max_value=100_000), min_size=1, max_size=20),
    outcomes=st.lists(
        st.sampled_from(["success", "failure", "cancelled"]), min_size=1, max_size=20
    ),
)
def test_summarize_events_invariants(durations: list[int], outcomes: list[str]) -> None:
    events = [
        CITelemetryEvent(
            run_id=str(i),
            workflow="CI",
            job="check",
            tier="pr",
            outcome=outcomes[i % len(outcomes)],
            duration_ms=d,
            timestamp="2026-01-01T00:00:00Z",
        )
        for i, d in enumerate(durations)
    ]
    summaries = summarize_events(events)
    assert len(summaries) == 1
    s = summaries[0]
    assert s.runs == len(durations)
    assert 0.0 <= s.pass_rate_pct <= 100.0
    assert min(durations) <= s.median_ms <= s.max_ms == max(durations)


def test_render_summary_table_empty_and_non_empty() -> None:
    assert "No CI telemetry artifacts" in render_summary_table([])
    events = [
        CITelemetryEvent("1", "CI", "check", "pr", "success", 100, "2026-01-01T00:00:00Z"),
        CITelemetryEvent("2", "CI", "check", "pr", "failure", 300, "2026-01-01T00:00:01Z"),
    ]
    table = render_summary_table(summarize_events(events))
    assert "check | 2 | 50.0% | 200 | 300" in table
