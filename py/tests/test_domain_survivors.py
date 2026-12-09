"""Behavior tests killing high-risk logic and boundary survivors in tau.domain."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tau.contracts.chatgpt import (
    Conversation,
    ConversationSummary,
    MessageNode,
    ResourceRecord,
    ResourceRef,
)
from tau.domain.chatgpt import linearize_conversation, render_transcript_markdown, slugify_title
from tau.domain.ci_stats import CITelemetryEvent, summarize_events
from tau.domain.config import ConfigStore
from tau.domain.docs import GovernedDoc, extract_frontmatter, validate_graph
from tau.domain.homebrew import collect_lock_resources
from tau.domain.mail import silent_peers
from tau.domain.release import (
    MAX_SUMMARY,
    CommitEntry,
    SemVer,
    compute_next_version,
    is_conventional_title,
)


def test_silent_peers_exact_count_and_age_boundaries() -> None:
    now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
    max_age = timedelta(seconds=10)
    heartbeats = {
        "zero_unread_stale": now - timedelta(seconds=20),
        "exact_boundary": now - max_age,
        "over_boundary": now - max_age - timedelta(microseconds=1),
    }
    unread = {
        "zero_unread_stale": 0,
        "exact_boundary": 1,
        "over_boundary": 1,
    }
    # count == 0 must never alarm; age == max_age must not alarm; age > max_age must alarm.
    assert silent_peers(now, max_age, heartbeats, unread) == ("over_boundary",)


def test_release_semver_bumps_and_title_length_boundary() -> None:
    assert is_conventional_title("feat(cli): " + "a" * MAX_SUMMARY) is True
    assert is_conventional_title("feat(cli): " + "a" * (MAX_SUMMARY + 1)) is False

    base = SemVer(1, 2, 3)
    breaking = [CommitEntry("feat", "cli", "break", breaking=True)]
    feat = [CommitEntry("feat", "cli", "add", breaking=False)]
    fix = [CommitEntry("fix", "cli", "bug", breaking=False)]

    assert compute_next_version(base, breaking) == (SemVer(2, 0, 0), "major")
    assert compute_next_version(base, feat) == (SemVer(1, 3, 0), "minor")
    assert compute_next_version(base, fix) == (SemVer(1, 2, 4), "patch")


def test_ci_stats_pass_rate_rounding_and_outcome_filtering() -> None:
    events = [
        CITelemetryEvent("1", "CI", "check", "pr", "success", 100, "2026-12-08T00:00:00Z"),
        CITelemetryEvent("2", "CI", "check", "pr", "failure", 200, "2026-12-08T00:01:00Z"),
        CITelemetryEvent("3", "CI", "check", "pr", "failure", 300, "2026-12-08T00:02:00Z"),
    ]
    summaries = summarize_events(events)
    assert len(summaries) == 1
    assert summaries[0].pass_rate_pct == 33.3


def test_docs_frontmatter_empty_block_and_model_evidence_requires_both_prefix_and_suffix() -> None:
    assert extract_frontmatter("---\n\n---\nbody\n", "a.md") == "\n"

    bad_prefix = GovernedDoc(
        id="model-1",
        kind="model",
        status="active",
        title="Bad Prefix",
        path="docs/models/0001.md",
        evidence=("py/tests/not_a_test_model.py",),
    )
    bad_suffix = GovernedDoc(
        id="model-2",
        kind="model",
        status="active",
        title="Bad Suffix",
        path="docs/models/0002.md",
        evidence=("py/tests/test_something.py",),
    )
    errs = validate_graph([bad_prefix, bad_suffix])
    assert len(errs) == 2
    assert any("docs/models/0001.md" in e and "test_*_model.py" in e for e in errs)
    assert any("docs/models/0002.md" in e and "test_*_model.py" in e for e in errs)


def test_chatgpt_uploaded_png_renders_as_markdown_image() -> None:
    ref = ResourceRef(reference="file-service://f1", kind="upload", filename="chart.png")
    rec = ResourceRecord(
        reference="file-service://f1",
        kind="upload",
        status="retrieved",
        local_path="assets/chart.png",
    )
    conv = Conversation(
        summary=ConversationSummary(
            id="c1",
            title="T",
            create_time=None,
            update_time=None,
            is_archived=False,
            url="https://chatgpt.com/c/c1",
        ),
        current_node="n1",
        nodes=(
            MessageNode(
                node_id="n1",
                parent_id=None,
                children_ids=(),
                role="assistant",
                text="See chart",
                resources=(ref,),
            ),
        ),
    )
    md = render_transcript_markdown(
        linearize_conversation(conv), (rec,), exported_at="2026-12-08T00:00:00Z"
    )
    assert "![chart.png](assets/chart.png)" in md


def test_uncovered_domain_edge_cases() -> None:
    # chatgpt.slugify_title truncation & trailing-dash stripping
    assert slugify_title("hello-world-extra", max_len=6) == "hello"
    # config traversal through a non-mapping scalar falls through to lower layer
    store = ConfigStore({"a": "scalar"}, {"a": {"b": "fallback"}})
    assert store.get("a.b") == "fallback"
    # homebrew collect_lock_resources skips non-dict dependency entries
    lock_data: dict[str, object] = {"package": [{"name": "tau", "dependencies": ["not-a-dict"]}]}
    assert collect_lock_resources(lock_data, "tau") == ()
