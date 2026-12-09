"""Pure domain unit and property tests for tau.domain.chatgpt."""

from __future__ import annotations

import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tau.contracts.chatgpt import (
    Citation,
    Conversation,
    ConversationSummary,
    MessageNode,
    ResourceRecord,
    ResourceRef,
)
from tau.domain.chatgpt import (
    build_manifest,
    bundle_dir_name,
    conversation_url,
    linearize_conversation,
    parse_conversation_id,
    render_transcript_markdown,
    sha256_bytes,
    slugify_title,
)


def test_parse_conversation_id_and_bundle_name() -> None:
    cid = "6789abcd-1234-5678-90ab-cdef12345678"
    assert parse_conversation_id(cid) == cid
    assert parse_conversation_id(f"https://chatgpt.com/c/{cid}") == cid
    assert parse_conversation_id(f"https://chatgpt.com/g/g-p-1/c/{cid}?x=1") == cid
    assert conversation_url(cid) == f"https://chatgpt.com/c/{cid}"

    with pytest.raises(ValueError, match="/share/"):
        parse_conversation_id(f"https://chatgpt.com/share/{cid}")
    with pytest.raises(ValueError, match="empty"):
        parse_conversation_id("   ")
    with pytest.raises(ValueError, match="Unrecognized"):
        parse_conversation_id("bad id!")

    assert bundle_dir_name(cid, "Hello World!", 1735689600.0, "2026-01-01") == (
        "2025-01-01-hello-world-6789abcd"
    )
    assert bundle_dir_name(cid, "!!!", None, "2026-01-02") == "2026-01-02-untitled-6789abcd"


@given(st.text(max_size=120))
def test_slugify_title_property(title: str) -> None:
    slug = slugify_title(title, max_len=48)
    assert 1 <= len(slug) <= 48
    assert re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug)


def test_linearize_render_and_manifest() -> None:
    cid = "6789abcd-1234-5678-90ab-cdef12345678"
    summary = ConversationSummary(
        id=cid,
        title='Design "Flat" Layout',
        create_time=1735689600.0,
        update_time=1735693200.0,
        is_archived=False,
        url=conversation_url(cid),
    )
    pdf_ref = ResourceRef("file-service://f1", "upload", file_id="f1", filename="spec.pdf")
    img_ref = ResourceRef("file-service://img1", "generated_image", file_id="img1")
    sbx_ref = ResourceRef("sandbox:/mnt/data/out.csv", "sandbox_file", filename="out.csv")

    conv = Conversation(
        summary=summary,
        current_node="n3",
        nodes=(
            MessageNode("root", None, ("n1",)),
            MessageNode(
                "n1", "root", ("n2", "n2_alt"), role="user", text="Hi", resources=(pdf_ref,)
            ),
            MessageNode("n2_alt", "n1", (), role="assistant", text="Old branch"),
            MessageNode(
                "n2", "n1", ("n3",), role="tool", author_name="python", tool_outputs=("ok",)
            ),
            MessageNode(
                "n3",
                "n2",
                (),
                role="assistant",
                text="Done",
                thinking="Checked spec",
                citations=(Citation("Docs", "https://example.com"),),
                resources=(img_ref, sbx_ref),
                create_time=1735689660.0,
                model_slug="gpt-5",
            ),
        ),
    )
    lin = linearize_conversation(conv)
    assert lin.alternate_branches == 1
    assert len(lin.active_messages) == 3
    assert len(lin.resources) == 3

    records = (
        ResourceRecord(
            "file-service://f1",
            "upload",
            "retrieved",
            "resources/01-spec.pdf",
            sha256_bytes(b"p"),
            1,
            "application/pdf",
        ),
        ResourceRecord(
            "file-service://img1",
            "generated_image",
            "retrieved",
            "resources/02-img1.png",
            sha256_bytes(b"i"),
            1,
            "image/png",
        ),
        ResourceRecord(
            "sandbox:/mnt/data/out.csv", "sandbox_file", "unavailable", reason="expired"
        ),
    )
    md = render_transcript_markdown(lin, records, exported_at="2026-12-06T00:00:00Z")
    assert 'title: "Design \\"Flat\\" Layout"' in md
    assert "<summary>Reasoning</summary>" in md
    assert "<summary>Tool output</summary>" in md
    assert "- Attachment: [spec.pdf](resources/01-spec.pdf)" in md
    assert "![file-service://img1](resources/02-img1.png)" in md
    assert "Resource unavailable (`out.csv`): expired" in md
    assert "[^1]: [Docs](https://example.com)" in md

    manifest = build_manifest(
        tool_version="0.1.0",
        exported_at="2026-12-06T00:00:00Z",
        conversation=lin,
        capture_bytes=b"{}",
        transcript_bytes=md.encode("utf-8"),
        resources=records,
    )
    assert manifest.completeness_status == "partial"
    assert manifest.resource_coverage == "partial"
    assert manifest.to_dict()["schema_version"] == "1.0.0"


def test_linearize_edge_cases_cycle_dangling_and_missing() -> None:
    summary = ConversationSummary(
        "conv-12345678", "Edge", None, None, False, conversation_url("conv-12345678")
    )
    missing = linearize_conversation(Conversation(summary, None, ()))
    assert any("Missing or unresolved current_node" in w for w in missing.warnings)

    dangling = linearize_conversation(
        Conversation(summary, "a", (MessageNode("a", "gone", (), role="user", text="hi"),))
    )
    assert any("Dangling parent node" in w for w in dangling.warnings)

    cyclic = linearize_conversation(
        Conversation(
            summary,
            "a",
            (
                MessageNode("a", "b", ("b",), role="system"),
                MessageNode("b", "a", ("a",), role="user", text="x", hidden=True),
            ),
        )
    )
    assert any("Cycle detected" in w for w in cyclic.warnings)
    assert cyclic.active_messages == ()


def test_slugify_title_truncation_and_fallback() -> None:
    from tau.domain.chatgpt import slugify_title

    assert slugify_title("!!!") == "untitled"
    assert slugify_title("a" * 48) == "a" * 48
    assert slugify_title("a" * 47 + " bbb") == "a" * 47
    assert slugify_title("a" * 50) == "a" * 48
