from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tau.contracts.chatgpt import (
    Citation,
    Conversation,
    ConversationSummary,
    MessageNode,
    ResourceRecord,
    ResourceRef,
)
from tau.domain.channels import ChannelStore
from tau.domain.chatgpt import linearize_conversation, render_transcript_markdown
from tau.domain.ci_stats import CITelemetryEvent, summarize_events
from tau.domain.docs import GovernedDoc, extract_frontmatter, render_index, validate_graph
from tau.domain.mail import silent_peers
from tau.domain.mutation import (
    compile_mutated_module,
    generate_mutant_specs,
    mutated_function_defaults,
    plan_changed_units,
)
from tau.domain.release import (
    CommitEntry,
    SemVer,
    compute_next_version,
    is_conventional_title,
    render_release_notes,
)


def test_channel_store_rejects_three_node_cycle_not_through_start() -> None:
    with pytest.raises(ValueError, match="Cycle"):
        ChannelStore(
            stable={},
            channels={
                "a": ("b", {}),
                "b": ("c", {}),
                "c": ("b", {}),
            },
        )


def test_chatgpt_render_image_kind_or_ext_and_duplicate_citation_url() -> None:
    summary = ConversationSummary(
        "c1", "T", 1735689600.0, 1735689600.0, False, "https://chatgpt.com/c/c1"
    )
    ref_gen = ResourceRef("sediment://g1", "generated_image", "g1.bin")
    ref_up = ResourceRef("file-service://u1", "upload", "pic.png")
    conv = Conversation(
        summary=summary,
        current_node="n1",
        nodes=(
            MessageNode(
                "n1",
                None,
                (),
                role="assistant",
                text="See links",
                citations=(
                    Citation("First", "https://example.com/a"),
                    Citation("Dup", "https://example.com/a"),
                    Citation("Second", "https://example.com/b"),
                ),
                resources=(ref_gen, ref_up),
            ),
        ),
    )
    lin = linearize_conversation(conv)
    records = (
        ResourceRecord("sediment://g1", "generated_image", "retrieved", "res/g1.bin", "aa", 1, "x"),
        ResourceRecord("file-service://u1", "upload", "retrieved", "res/pic.png", "bb", 1, "y"),
    )
    md = render_transcript_markdown(lin, records, "2026-01-01T00:00:00Z")
    assert md.count("![") == 2
    assert "(res/g1.bin)" in md
    assert "(res/pic.png)" in md
    assert "Sources: [^1] [^1] [^2]" in md
    assert "[^2]: [Second](https://example.com/b)" in md


def test_ci_stats_pass_rate_rounding_and_outcome() -> None:
    events = [
        CITelemetryEvent("r1", "ci", "lint", "fast", "success", 10, "2026-01-01T00:00:00Z"),
        CITelemetryEvent("r2", "ci", "lint", "fast", "success", 20, "2026-01-01T00:00:00Z"),
        CITelemetryEvent("r3", "ci", "lint", "fast", "failure", 30, "2026-01-01T00:00:00Z"),
    ]
    summary = summarize_events(events)
    assert len(summary) == 1
    assert summary[0].pass_rate_pct == 66.7


def test_docs_frontmatter_hr_in_body_and_empty_depends_on_and_model_evidence() -> None:
    doc_with_hr = "---\nid: d1\n---\nBody\n---\nMore\n"
    assert extract_frontmatter(doc_with_hr, "docs/d1.md") == "id: d1\n"
    assert extract_frontmatter("---\n\n---\nBody\n", "docs/empty.md") == "\n"

    bad_model = GovernedDoc(
        id="m1",
        kind="model",
        status="active",
        title="M1",
        path="docs/models/m1.md",
        depends_on=(),
        evidence=("py/tests/foo_model.py",),
    )
    errors = validate_graph([bad_model])
    assert any("test_*_model.py" in e for e in errors)

    rendered = render_index([bad_model])
    assert "| `m1` | `model` | `active` | [M1](models/m1.md) | — |" in rendered


def test_mail_silent_peers_boundary_and_zero_count() -> None:
    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    max_age = timedelta(seconds=10)
    unread = {"zero": 0, "exact": 2, "stale": 1}
    heartbeats = {
        "zero": now - timedelta(seconds=60),
        "exact": now - timedelta(seconds=10),
        "stale": now - timedelta(seconds=11),
    }
    assert silent_peers(now, max_age, heartbeats, unread) == ("stale",)


def test_mutation_plan_changed_units_top_level_whitespace_and_bool_false_to_true() -> None:
    before = "def a(x):\n    return x + 1\n"
    after = "\n\ndef a(x):\n    return x + 1\n"
    assert plan_changed_units(before, after) == set()

    src = "def f():\n    return False\n"
    specs = generate_mutant_specs(src, "m", "m.py", operators="core")
    false_spec = next(s for s in specs if s.description == "False->True")
    ns: dict[str, object] = {}
    exec(compile_mutated_module(src, false_spec), ns)  # noqa: S102
    fn = ns["f"]
    assert callable(fn)
    assert fn() is True


def test_mutated_function_defaults_non_literal_fallback_and_kwonly_without_default() -> None:
    sentinel = object()
    src = "def f(x=SENTINEL, *, req, y=SENTINEL):\n    return (x, req, y)\n"
    specs = generate_mutant_specs(src, "m", "m.py", operators="core")
    fallback_specs = generate_mutant_specs("def g():\n    return 1\n", "m", "m.py")
    dummy_spec = specs[0] if specs else fallback_specs[0]
    ok, defs, kwdefs = mutated_function_defaults(
        src, dummy_spec, (sentinel,), {"y": sentinel}, fn_globals={"SENTINEL": sentinel}
    )
    assert ok is True
    assert defs == (sentinel,)
    assert kwdefs == {"y": sentinel}
    ok_missing, _, _ = mutated_function_defaults(src, dummy_spec, (sentinel,), {"y": sentinel})
    assert ok_missing is False


def test_release_title_boundary_next_version_and_rollups() -> None:
    assert is_conventional_title("feat: " + "a" * 72) is True
    assert is_conventional_title("feat: " + "a" * 73) is False

    cur = SemVer(1, 2, 3)
    major = CommitEntry("feat", None, "break", breaking=True)
    minor = CommitEntry("feat", None, "add", breaking=False)
    patch = CommitEntry("fix", None, "bug", breaking=False)
    assert compute_next_version(cur, [major]) == (SemVer(2, 0, 0), "major")
    assert compute_next_version(cur, [minor]) == (SemVer(1, 3, 0), "minor")
    assert compute_next_version(cur, [patch]) == (SemVer(1, 2, 4), "patch")

    notes = render_release_notes(
        "tau",
        SemVer(2, 0, 0),
        "major",
        [major],
        since_minor=[minor],
        since_major=[patch],
    )
    assert "Rollup since last minor" in notes and "add" in notes
    assert "Rollup since last major" in notes and "bug" in notes
