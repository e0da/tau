"""Domain unit and property tests for chatgpt-export."""

from __future__ import annotations

import re

import pytest
from chatgpt_export.contracts.models import ResourceRecord
from chatgpt_export.domain.conversation import parse_conversation_payload
from chatgpt_export.domain.identifiers import (
    bundle_dir_name,
    parse_conversation_id,
    slugify_title,
)
from chatgpt_export.domain.manifest import build_manifest, sha256_bytes
from chatgpt_export.domain.markdown import render_transcript_markdown
from hypothesis import given
from hypothesis import strategies as st


def _sample_payload() -> dict[str, object]:
    return {
        "conversation_id": "6789abcd-1234-5678-90ab-cdef12345678",
        "title": "Design Review: Hexagonal CLI!",
        "create_time": 1735689600.0,
        "update_time": 1735693200.0,
        "is_archived": False,
        "current_node": "n4",
        "mapping": {
            "root": {"id": "root", "parent": None, "children": ["n1"], "message": None},
            "n1": {
                "id": "n1",
                "parent": "root",
                "children": ["n2", "n2_alt"],
                "message": {
                    "author": {"role": "user"},
                    "create_time": 1735689601.0,
                    "content": {"content_type": "text", "parts": ["Check this PDF."]},
                    "metadata": {
                        "attachments": [
                            {
                                "id": "file-abc123",
                                "name": "spec.pdf",
                                "mimeType": "application/pdf",
                            }
                        ]
                    },
                },
            },
            "n2_alt": {
                "id": "n2_alt",
                "parent": "n1",
                "children": [],
                "message": {
                    "author": {"role": "assistant"},
                    "content": {"content_type": "text", "parts": ["Old branch answer"]},
                    "metadata": {},
                },
            },
            "n2": {
                "id": "n2",
                "parent": "n1",
                "children": ["n3"],
                "message": {
                    "author": {"role": "assistant"},
                    "content": {
                        "content_type": "thoughts",
                        "thoughts": [{"summary": "Plan", "content": "Inspect the PDF"}],
                    },
                    "metadata": {},
                },
            },
            "n3": {
                "id": "n3",
                "parent": "n2",
                "children": ["n4"],
                "message": {
                    "author": {"role": "tool", "name": "python"},
                    "content": {"content_type": "execution_output", "text": "rows=42"},
                    "metadata": {},
                },
            },
            "n4": {
                "id": "n4",
                "parent": "n3",
                "children": [],
                "message": {
                    "author": {"role": "assistant"},
                    "create_time": 1735689660.0,
                    "content": {
                        "content_type": "multimodal_text",
                        "parts": [
                            "See [report](sandbox:/mnt/data/out.csv) and chart:",
                            {
                                "content_type": "image_asset_pointer",
                                "asset_pointer": "file-service://file-img999",
                            },
                        ],
                    },
                    "metadata": {
                        "model_slug": "gpt-5",
                        "content_references": [
                            {
                                "matched_text": "[1]",
                                "items": [
                                    {"title": "Example Docs", "url": "https://example.com/docs"}
                                ],
                            }
                        ],
                    },
                },
            },
        },
    }


def test_parse_conversation_id_variants() -> None:
    cid = "6789abcd-1234-5678-90ab-cdef12345678"
    assert parse_conversation_id(cid) == cid
    assert parse_conversation_id(f"https://chatgpt.com/c/{cid}") == cid
    assert parse_conversation_id(f"https://chatgpt.com/g/g-p-123/c/{cid}?ref=1") == cid
    assert parse_conversation_id(f"https://chat.openai.com/c/{cid}") == cid

    with pytest.raises(ValueError, match="/share/"):
        parse_conversation_id("https://chatgpt.com/share/6789abcd-1234-5678-90ab-cdef12345678")
    with pytest.raises(ValueError, match="empty"):
        parse_conversation_id("   ")
    with pytest.raises(ValueError, match="Unrecognized"):
        parse_conversation_id("not a valid id!")


@given(st.text(max_size=120))
def test_slugify_title_property(title: str) -> None:
    slug = slugify_title(title, max_len=48)
    assert 1 <= len(slug) <= 48
    assert re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug)


def test_bundle_dir_name_uses_timestamp_or_fallback() -> None:
    cid = "6789abcd-1234-5678-90ab-cdef12345678"
    assert bundle_dir_name(cid, "Hello World!", 1735689600.0, "2026-01-01") == (
        "2025-01-01-hello-world-6789abcd"
    )
    assert bundle_dir_name(cid, "!!!", None, "2026-01-02") == "2026-01-02-untitled-6789abcd"


def test_parse_render_and_manifest_complete_flow() -> None:
    parsed = parse_conversation_payload(_sample_payload())
    assert parsed.summary.id == "6789abcd-1234-5678-90ab-cdef12345678"
    assert parsed.total_mapping_nodes == 6
    assert parsed.alternate_branches == 1
    assert len(parsed.active_messages) == 4
    assert len(parsed.resources) == 3
    assert parsed.warnings == ()

    records = (
        ResourceRecord(
            reference="file-service://file-abc123",
            kind="upload",
            status="retrieved",
            local_path="resources/01-spec.pdf",
            sha256=sha256_bytes(b"pdf"),
            bytes=3,
            content_type="application/pdf",
        ),
        ResourceRecord(
            reference="file-service://file-img999",
            kind="generated_image",
            status="retrieved",
            local_path="resources/02-chart.png",
            sha256=sha256_bytes(b"png"),
            bytes=3,
            content_type="image/png",
        ),
        ResourceRecord(
            reference="sandbox:/mnt/data/out.csv",
            kind="sandbox_file",
            status="unavailable",
            reason="sandbox session expired",
        ),
    )

    md = render_transcript_markdown(parsed, records, exported_at="2026-12-06T00:00:00Z")
    assert 'conversation_id: "6789abcd-1234-5678-90ab-cdef12345678"' in md
    assert "<summary>Reasoning</summary>" in md
    assert "<summary>Tool output</summary>" in md
    assert "![file-service://file-img999](resources/02-chart.png)" in md
    assert "- Attachment: [spec.pdf](resources/01-spec.pdf)" in md
    assert "Resource unavailable (`out.csv`): sandbox session expired" in md
    assert "[^1]: [Example Docs](https://example.com/docs)" in md

    manifest = build_manifest(
        tool_version="0.1.0",
        exported_at="2026-12-06T00:00:00Z",
        conversation=parsed,
        capture_bytes=b"{}",
        transcript_bytes=md.encode("utf-8"),
        resources=records,
    )
    assert manifest.completeness_status == "partial"
    assert manifest.resource_coverage == "partial"
    data = manifest.to_dict()
    assert data["schema_version"] == "1.0.0"


def test_parse_edge_cases_cycles_missing_node_and_warnings() -> None:
    with pytest.raises(ValueError, match="missing conversation_id"):
        parse_conversation_payload({"title": "No ID"})

    cyclic = parse_conversation_payload(
        {
            "id": "conv-cycle-0001",
            "title": "Cyclic",
            "current_node": "a",
            "mapping": {
                "a": {"id": "a", "parent": "b", "children": ["b"], "message": None},
                "b": {
                    "id": "b",
                    "parent": "a",
                    "children": ["a"],
                    "message": {
                        "author": {"role": "assistant"},
                        "content": {"content_type": "custom_widget", "parts": []},
                        "metadata": {},
                    },
                },
            },
        }
    )
    assert any("Cycle detected" in w for w in cyclic.warnings)
    assert any("Unsupported or empty content_type" in w for w in cyclic.warnings)

    missing_curr = parse_conversation_payload(
        {"id": "conv-missing-01", "title": "Empty", "mapping": {}}
    )
    assert any("Missing or unresolved current_node" in w for w in missing_curr.warnings)

    dangling = parse_conversation_payload(
        {
            "id": "conv-dangling-1",
            "title": "Dangling",
            "current_node": "child",
            "mapping": {
                "child": {
                    "id": "child",
                    "parent": "missing_parent",
                    "children": [],
                    "message": None,
                }
            },
        }
    )
    assert any("Dangling parent node" in w for w in dangling.warnings)

    manifest = build_manifest(
        tool_version="0.1.0",
        exported_at="2026-12-06T00:00:00Z",
        conversation=missing_curr,
        capture_bytes=b"{}",
        transcript_bytes=b"# Empty\n",
        resources=(),
    )
    assert manifest.completeness_status == "partial"
    assert manifest.resource_coverage == "none_referenced"


def test_parse_complete_manifest_and_legacy_citations() -> None:
    payload: dict[str, object] = {
        "conversation_id": "conv-clean-0001",
        "title": "Clean Chat",
        "create_time": True,
        "current_node": "m3",
        "mapping": {
            "m0": {
                "id": "m0",
                "parent": None,
                "children": ["m1"],
                "message": {
                    "author": {"role": "system"},
                    "content": {"content_type": "text", "parts": [""]},
                    "metadata": {},
                },
            },
            "m1": {
                "id": "m1",
                "parent": "m0",
                "children": ["m2"],
                "message": {
                    "author": {"role": "user"},
                    "content": {"content_type": "text", "parts": ["Hidden"]},
                    "metadata": {"is_visually_hidden_from_conversation": True},
                },
            },
            "m2": {
                "id": "m2",
                "parent": "m1",
                "children": ["m3"],
                "message": {
                    "author": {"role": "assistant"},
                    "content": {"content_type": "reasoning_recap", "content": "Thought for 2s"},
                    "metadata": {},
                },
            },
            "m3": {
                "id": "m3",
                "parent": "m2",
                "children": [],
                "message": {
                    "author": {"role": "assistant"},
                    "content": {
                        "content_type": "multimodal_text",
                        "parts": [
                            {"text": "Answer"},
                            {"content_type": "audio_asset_pointer"},
                            123,
                        ],
                    },
                    "metadata": {
                        "citations": [
                            {"metadata": {"title": "Legacy Ref", "url": "https://example.org"}}
                        ]
                    },
                },
            },
        },
    }
    parsed = parse_conversation_payload(payload)
    assert parsed.summary.create_time is None
    assert len(parsed.active_messages) == 2
    assert any("audio_asset_pointer" in w for w in parsed.warnings)
    assert parsed.active_messages[1].citations[0].title == "Legacy Ref"

    clean_parsed = parse_conversation_payload(
        {
            "conversation_id": "conv-ok-00001",
            "title": "OK",
            "current_node": "u1",
            "mapping": {
                "u1": {
                    "id": "u1",
                    "parent": None,
                    "children": [],
                    "message": {
                        "author": {"role": "user"},
                        "content": {"content_type": "text", "parts": ["Hi"]},
                        "metadata": {},
                    },
                }
            },
        }
    )
    ok_rec = ResourceRecord(
        reference="file-service://f1",
        kind="upload",
        status="retrieved",
        local_path="resources/01-a.txt",
        sha256=sha256_bytes(b"ok"),
        bytes=2,
        content_type="text/plain",
    )
    manifest = build_manifest(
        tool_version="0.1.0",
        exported_at="2026-12-06T00:00:00Z",
        conversation=clean_parsed,
        capture_bytes=b"{}",
        transcript_bytes=b"# OK\n",
        resources=(ok_rec,),
    )
    assert manifest.completeness_status == "complete"
    assert manifest.resource_coverage == "all_retrieved"
