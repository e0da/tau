"""Property and unit tests for pure tau.domain.chatgpt_parse."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from tau.domain.chatgpt_parse import parse_conversation_json


@given(
    conv_id=st.text(min_size=1, max_size=24),
    title=st.one_of(st.none(), st.text(max_size=40)),
)
def test_parse_conversation_json_preserves_id_on_minimal_payload(
    conv_id: str, title: str | None
) -> None:
    payload: dict[str, object] = {"conversation_id": conv_id, "mapping": {}}
    if title is not None:
        payload["title"] = title
    conv = parse_conversation_json(payload)
    assert conv.summary.id == conv_id
    assert isinstance(conv.nodes, tuple)


def test_parse_conversation_json_extracts_multimodal_attachments_and_sandbox_links() -> None:
    payload: dict[str, object] = {
        "conversation_id": "cid-1",
        "title": "Demo",
        "current_node": "n1",
        "mapping": {
            "n1": {
                "id": "n1",
                "parent": None,
                "children": [],
                "message": {
                    "id": "n1",
                    "author": {"role": "assistant", "name": "python"},
                    "create_time": 1700000000,
                    "content": {
                        "content_type": "multimodal_text",
                        "parts": [
                            "See [out](sandbox:/mnt/data/out.csv)",
                            {
                                "content_type": "image_asset_pointer",
                                "asset_pointer": "file-service://file-abc",
                            },
                            {"content_type": "audio_asset_pointer"},
                        ],
                    },
                    "metadata": {
                        "attachments": [{"id": "att-1", "name": "in.txt", "mimeType": "text/plain"}]
                    },
                },
            }
        },
    }
    conv = parse_conversation_json(payload)
    assert conv.summary.id == "cid-1"
    assert len(conv.nodes) == 1
    kinds = {r.kind for r in conv.nodes[0].resources}
    assert {"generated_image", "upload", "sandbox_file"}.issubset(kinds)
    assert any("audio_asset_pointer" in w for w in conv.parse_warnings)
