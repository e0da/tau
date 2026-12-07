"""Adapter and CLI integration tests for tau chatgpt-export."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from tau.adapters.cdp import default_output_dir
from tau.adapters.chatgpt_bundle import write_bundle_atomic
from tau.adapters.chatgpt_cdp import (
    download_resources,
    ensure_authenticated,
    fetch_conversation_raw,
    list_conversations,
)
from tau.adapters.env import scope as env_scope
from tau.app.chatgpt import conversation
from tau.contracts.chatgpt import AuthRequiredError, ResourceRef
from tau.entrypoints.chatgpt_export import EXIT_OK, main


class _FakeEvaluator:
    def __init__(self, responses: list[object]) -> None:
        self._responses = list(responses)
        self.navigated: list[str] = []

    def navigate(self, url: str, wait_s: float = 1.5) -> None:
        self.navigated.append(url)

    def evaluate_json(self, expression: str) -> object:
        return self._responses.pop(0)


def _minimal_payload() -> dict[str, object]:
    return {
        "conversation_id": "11112222-3333-4444-5555-666677778888",
        "title": "Test Export",
        "create_time": 1735689600.0,
        "current_node": "n1",
        "mapping": {
            "n1": {
                "id": "n1",
                "parent": None,
                "children": [],
                "message": {
                    "author": {"role": "user"},
                    "content": {"content_type": "text", "parts": ["Hello world"]},
                    "metadata": {},
                },
            }
        },
    }


def test_env_scope_and_atomic_bundle_force_swap(tmp_path: Path) -> None:
    with env_scope({"CHATGPT_EXPORT_OUT": str(tmp_path)}):
        assert default_output_dir() == tmp_path

    payload = _minimal_payload()
    bundle_path, manifest = write_bundle_atomic(
        payload=payload, out_dir=tmp_path, exported_at="2026-12-06T00:00:00Z"
    )
    assert bundle_path.name == "2025-01-01-test-export-11112222"
    assert manifest.completeness_status == "complete"

    with pytest.raises(FileExistsError):
        write_bundle_atomic(payload=payload, out_dir=tmp_path, exported_at="2026-12-06T00:00:00Z")

    bundle_path_2, _ = write_bundle_atomic(
        payload=payload, out_dir=tmp_path, force=True, exported_at="2026-12-06T01:00:00Z"
    )
    assert bundle_path_2 == bundle_path
    loaded = json.loads((bundle_path / "manifest.json").read_text(encoding="utf-8"))
    assert loaded["exported_at"] == "2026-12-06T01:00:00Z"


def test_offline_bundle_cli_json_and_prebrowser_validation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capture_file = tmp_path / "raw.json"
    capture_file.write_text(json.dumps(_minimal_payload()), encoding="utf-8")
    out_dir = tmp_path / "exports"

    assert main(["bundle", str(capture_file), "--out", str(out_dir), "--json"]) == EXIT_OK
    emitted = json.loads(capsys.readouterr().out)
    assert emitted["manifest"]["schema_version"] == "1.0.0"

    assert main(["bundle", str(capture_file), "--out", str(out_dir)]) == 1
    assert main(["bundle", str(capture_file), "--out", str(out_dir), "--force"]) == EXIT_OK
    assert main(["export"]) == 1
    assert main(["export", "https://chatgpt.com/share/abc12345"]) == 1

    # Direct library-first API proof (zero CLI / argparse involvement)
    app_result = conversation.bundle(capture_file, out_dir=out_dir, force=True)
    assert app_result.manifest.schema_version == "1.0.0"
    assert app_result.bundle_path.is_dir()


def test_chatgpt_cdp_auth_list_fetch_and_download(tmp_path: Path) -> None:
    with pytest.raises(AuthRequiredError):
        ensure_authenticated(_FakeEvaluator([{"accessToken": None}]), interactive=False)

    nav_eval = _FakeEvaluator([{"wrong_origin": True}, {"accessToken": "tok-123"}])
    assert ensure_authenticated(nav_eval, interactive=False) == "tok-123"
    assert nav_eval.navigated == ["https://chatgpt.com"]

    api_eval = _FakeEvaluator(
        [
            {
                "status": 200,
                "text": json.dumps({"items": [{"id": "c1", "title": "A"}], "total": 1}),
            },
            {"status": 200, "text": json.dumps(_minimal_payload())},
        ]
    )
    assert list_conversations(api_eval, "tok-123")[0].title == "A"
    assert (
        fetch_conversation_raw(api_eval, "tok-123", "11112222-3333-4444-5555-666677778888")["title"]
        == "Test Export"
    )

    dl_eval = _FakeEvaluator(
        [
            {"b64": base64.b64encode(b"PNGDATA").decode("ascii"), "content_type": "image/png"},
            {"error": "metadata HTTP 404"},
        ]
    )
    refs = (
        ResourceRef("file-service://f1", "generated_image", file_id="f1"),
        ResourceRef("sandbox:/mnt/data/a.csv", "sandbox_file", filename="a.csv"),
        ResourceRef("file-service://f2", "upload", file_id="f2", filename="doc.pdf"),
    )
    records = download_resources(dl_eval, "tok-123", "c1", refs, tmp_path / "resources")
    assert records[0].status == "retrieved"
    assert records[1].status == "unavailable"
    assert records[2].reason == "metadata HTTP 404"
