"""Executable pytest-bdd bindings for docs/specs/chatgpt-export.feature."""
# pyright: reportUntypedFunctionDecorator=false, reportUnknownMemberType=false

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tau.adapters.chatgpt_bundle import write_bundle_atomic
from tau.domain.chatgpt import parse_conversation_id

REPO_ROOT = Path(__file__).resolve().parents[2]
scenarios(str(REPO_ROOT / "docs" / "specs" / "chatgpt-export.feature"))


@pytest.fixture
def chatgpt_ctx(tmp_path: Path) -> dict[str, object]:
    return {"out_root": tmp_path, "payload": None, "bundle_dir": None, "target": "", "error": None}


@given("a valid ChatGPT conversation payload with an inactive branch and a file attachment")
def _valid_payload(chatgpt_ctx: dict[str, object]) -> None:
    chatgpt_ctx["payload"] = {
        "conversation_id": "11111111-2222-3333-4444-555555555555",
        "title": "BDD Export Check",
        "create_time": 1735689600.0,
        "update_time": 1735689660.0,
        "current_node": "n2",
        "mapping": {
            "root": {"id": "root", "parent": None, "children": ["n1"], "message": None},
            "n1": {
                "id": "n1",
                "parent": "root",
                "children": ["n2", "n_inactive"],
                "message": {
                    "id": "m1",
                    "author": {"role": "user"},
                    "create_time": 1735689600.0,
                    "content": {"content_type": "text", "parts": ["Hello BDD"]},
                    "metadata": {
                        "attachments": [
                            {
                                "id": "file-bdd-1",
                                "name": "notes.pdf",
                                "mime_type": "application/pdf",
                            }
                        ]
                    },
                },
            },
            "n_inactive": {
                "id": "n_inactive",
                "parent": "n1",
                "children": [],
                "message": {
                    "id": "m_alt",
                    "author": {"role": "assistant"},
                    "create_time": 1735689630.0,
                    "content": {"content_type": "text", "parts": ["Inactive branch reply"]},
                    "metadata": {},
                },
            },
            "n2": {
                "id": "n2",
                "parent": "n1",
                "children": [],
                "message": {
                    "id": "m2",
                    "author": {"role": "assistant"},
                    "create_time": 1735689660.0,
                    "content": {"content_type": "text", "parts": ["Confirmed executable"]},
                    "metadata": {},
                },
            },
        },
    }


@when("I parse, linearize, render, and write the bundle atomically")
def _run_bundle(chatgpt_ctx: dict[str, object]) -> None:
    payload = chatgpt_ctx["payload"]
    out_root = chatgpt_ctx["out_root"]
    assert isinstance(payload, dict) and isinstance(out_root, Path)
    bundle_dir, _ = write_bundle_atomic(
        payload=cast(dict[str, object], payload),
        out_dir=out_root,
        exported_at="2026-01-01T00:00:00Z",
    )
    chatgpt_ctx["bundle_dir"] = bundle_dir


@then(parsers.parse('the bundle directory contains "{f1}", "{f2}", and "{f3}"'))
def _check_bundle_files(chatgpt_ctx: dict[str, object], f1: str, f2: str, f3: str) -> None:
    bundle_dir = chatgpt_ctx["bundle_dir"]
    assert isinstance(bundle_dir, Path)
    assert (bundle_dir / f1).is_file()
    assert (bundle_dir / f2).is_file()
    assert (bundle_dir / f3).is_file()


@then(
    "the rendered transcript preserves chronological active messages and omits the inactive branch"
)
def _check_transcript_order(chatgpt_ctx: dict[str, object]) -> None:
    bundle_dir = chatgpt_ctx["bundle_dir"]
    assert isinstance(bundle_dir, Path)
    md = (bundle_dir / "transcript.md").read_text(encoding="utf-8")
    assert md.index("Hello BDD") < md.index("Confirmed executable")
    assert "Inactive branch reply" not in md


@then("the manifest accounts for the referenced file attachment")
def _check_manifest_attachment(chatgpt_ctx: dict[str, object]) -> None:
    bundle_dir = chatgpt_ctx["bundle_dir"]
    assert isinstance(bundle_dir, Path)
    manifest = cast(
        dict[str, object], json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    )
    resources = cast(list[dict[str, object]], manifest["resources"])
    assert any(
        r.get("reference") == "file-service://file-bdd-1"
        and r.get("kind") == "upload"
        and r.get("status") == "unavailable"
        for r in resources
    )


@given(parsers.parse('a public ChatGPT share URL "{url}"'))
def _share_url(chatgpt_ctx: dict[str, object], url: str) -> None:
    chatgpt_ctx["target"] = url


@when("I parse the target conversation identifier")
def _parse_target(chatgpt_ctx: dict[str, object]) -> None:
    try:
        parse_conversation_id(str(chatgpt_ctx["target"]))
    except ValueError as err:
        chatgpt_ctx["error"] = str(err)


@then("target parsing fails with a share-link rejection error")
def _check_share_error(chatgpt_ctx: dict[str, object]) -> None:
    err = chatgpt_ctx["error"]
    assert isinstance(err, str) and "share" in err.lower()


def test_all_spec_feature_files_are_bound_in_bdd_tests() -> None:
    """Guarantee no orphaned .feature file exists in docs/specs/ without pytest-bdd bindings."""
    tests_dir = REPO_ROOT / "py" / "tests"
    bdd_sources = "\n".join(p.read_text(encoding="utf-8") for p in tests_dir.glob("test_*_bdd.py"))
    feature_files = sorted((REPO_ROOT / "docs" / "specs").glob("*.feature"))
    assert feature_files, "Expected at least one executable .feature file in docs/specs/"
    for feat in feature_files:
        assert feat.name in bdd_sources, f"Orphaned .feature file not bound in tests: {feat.name}"
