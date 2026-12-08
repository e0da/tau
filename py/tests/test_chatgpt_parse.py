"""Behavior and property tests for pure tau.domain.chatgpt_parse."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tau.domain.chatgpt_parse import parse_conversation_json


@given(
    conv_id=st.text(min_size=1, max_size=24),
    title=st.one_of(st.none(), st.text(min_size=1, max_size=40)),
)
def test_parse_conversation_json_preserves_id_and_title(conv_id: str, title: str | None) -> None:
    payload: dict[str, object] = {"conversation_id": conv_id, "mapping": {}}
    if title is not None:
        payload["title"] = title
    conv = parse_conversation_json(payload)
    assert conv.summary.id == conv_id
    assert conv.summary.title == (title if title is not None else "Untitled")
    assert isinstance(conv.nodes, tuple)


def test_parse_summary_fields_id_fallback_and_validation() -> None:
    with pytest.raises(ValueError, match="missing conversation_id/id"):
        parse_conversation_json({"mapping": {}})

    conv = parse_conversation_json(
        {
            "id": "alt-id",
            "title": "",
            "create_time": 100.5,
            "update_time": True,
            "is_archived": True,
            "current_node": "root",
            "mapping": {"root": {"parent": None, "children": ["c1", 123], "message": None}},
        }
    )
    assert conv.summary.id == "alt-id"
    assert conv.summary.title == "Untitled"
    assert conv.summary.create_time == 100.5
    assert conv.summary.update_time is None
    assert conv.summary.is_archived is True
    assert conv.current_node == "root"
    assert conv.nodes[0].children_ids == ("c1",)
    assert conv.nodes[0].role is None


def test_parse_multimodal_attachments_sandbox_and_metadata() -> None:
    payload: dict[str, object] = {
        "conversation_id": "cid-1",
        "title": "Demo",
        "current_node": "n1",
        "mapping": {
            "n1": {
                "parent": "p0",
                "children": ["c1"],
                "message": {
                    "author": {"name": "python"},
                    "create_time": 1700000000,
                    "content": {
                        "content_type": "multimodal_text",
                        "parts": [
                            "See [out](sandbox:/mnt/data/out.csv)",
                            {"content_type": "text", "text": "extra"},
                            {
                                "content_type": "image_asset_pointer",
                                "asset_pointer": "file-service://file-abc",
                            },
                            {"content_type": "image_asset_pointer", "asset_pointer": ""},
                            {"content_type": "audio_asset_pointer"},
                            {},
                        ],
                    },
                    "metadata": {
                        "model_slug": "gpt-4o",
                        "is_visually_hidden_from_conversation": True,
                        "attachments": [
                            {"id": "att-1", "name": "in.txt", "mimeType": "text/plain"},
                            {"name": "no-id.bin", "mime_type": "application/octet-stream"},
                        ],
                    },
                },
            }
        },
    }
    conv = parse_conversation_json(payload)
    node = conv.nodes[0]
    assert node.parent_id == "p0"
    assert node.role == "unknown"
    assert node.author_name == "python"
    assert node.content_type == "multimodal_text"
    assert node.create_time == 1700000000.0
    assert node.model_slug == "gpt-4o"
    assert node.hidden is True
    assert "extra" in node.text
    refs = {r.reference: r for r in node.resources}
    assert refs["file-service://file-abc"].file_id == "file-abc"
    assert refs["file-service://file-abc"].mime_type == "image/png"
    assert refs["image_asset_pointer"].kind == "generated_image"
    assert refs["file-service://att-1"].filename == "in.txt"
    assert refs["file-service://att-1"].mime_type == "text/plain"
    assert refs["no-id.bin"].mime_type == "application/octet-stream"
    assert refs["sandbox:/mnt/data/out.csv"].filename == "out.csv"
    assert refs["sandbox:/mnt/data/out.csv"].kind == "sandbox_file"
    assert any("audio_asset_pointer" in w for w in conv.parse_warnings)
    assert not any("text." in w for w in conv.parse_warnings)


def test_parse_citations_dedup_and_fallbacks() -> None:
    payload: dict[str, object] = {
        "conversation_id": "cid-cit",
        "mapping": {
            "n1": {
                "message": {
                    "author": {"role": "assistant"},
                    "content": {"parts": ["hi"]},
                    "metadata": {
                        "content_references": [
                            {
                                "matched_text": "[1]",
                                "items": [
                                    {"url": "https://a.example", "title": "Site A"},
                                    {"url": "https://a.example", "title": "Dup A"},
                                ],
                            },
                            {"url": "https://b.example"},
                        ],
                        "citations": [
                            {"metadata": {"url": "https://c.example", "title": "Site C"}},
                            {"url": "https://d.example", "title": "Site D"},
                            {"url": "https://a.example", "title": "Dup"},
                        ],
                    },
                }
            }
        },
    }
    conv = parse_conversation_json(payload)
    cits = conv.nodes[0].citations
    assert [(c.url, c.title, c.marker) for c in cits] == [
        ("https://a.example", "Site A", "[1]"),
        ("https://b.example", "https://b.example", None),
        ("https://c.example", "Site C", None),
        ("https://d.example", "Site D", None),
    ]


def test_parse_thoughts_code_and_unsupported_content_types() -> None:
    payload: dict[str, object] = {
        "conversation_id": "cid-types",
        "mapping": {
            "t1": {
                "message": {
                    "author": {"role": "assistant"},
                    "content": {
                        "content_type": "thoughts",
                        "thoughts": [
                            {"summary": "Step 1", "content": "Details"},
                            {"content": "Only body"},
                            {"summary": "Only summary"},
                        ],
                    },
                }
            },
            "t2": {
                "message": {
                    "author": {"role": "assistant"},
                    "content": {"content_type": "reasoning_recap", "content": "Recap text"},
                }
            },
            "c1": {
                "message": {
                    "author": {"role": "tool"},
                    "content": {"content_type": "code", "text": "print(1)"},
                }
            },
            "c2": {
                "message": {
                    "author": {"role": "tool"},
                    "content": {"content_type": "execution_output", "result": "1\n"},
                }
            },
            "u1": {
                "message": {
                    "author": {"role": "system"},
                    "content": {"content_type": "user_editable_context", "parts": []},
                }
            },
            "u2": {
                "message": {
                    "author": {"role": "assistant"},
                    "content": {"content_type": "custom_widget", "parts": []},
                }
            },
        },
    }
    conv = parse_conversation_json(payload)
    by_id = {n.node_id: n for n in conv.nodes}
    assert by_id["t1"].thinking == "**Step 1**\nDetails\n\nOnly body\n\nOnly summary"
    assert by_id["t2"].thinking == "Recap text"
    assert by_id["c1"].tool_outputs == ("print(1)",)
    assert by_id["c2"].tool_outputs == ("1\n",)
    assert any("custom_widget" in w for w in conv.parse_warnings)
    assert not any("user_editable_context" in w for w in conv.parse_warnings)
