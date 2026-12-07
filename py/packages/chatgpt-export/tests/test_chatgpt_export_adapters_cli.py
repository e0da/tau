"""Adapter and CLI integration tests for chatgpt-export."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
from chatgpt_export.adapters.bundler import bundle_from_capture_file, write_bundle_atomic
from chatgpt_export.adapters.chatgpt_client import (
    AuthRequiredError,
    download_resources,
    ensure_authenticated,
    fetch_conversation,
    list_conversations,
)
from chatgpt_export.contracts.models import ResourceRef
from chatgpt_export.entrypoints.cli import EXIT_OK, main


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


def test_atomic_bundle_and_force_overwrite(tmp_path: Path) -> None:
    payload = _minimal_payload()
    bundle_path, manifest = write_bundle_atomic(
        payload=payload,
        out_dir=tmp_path,
        exported_at="2026-12-06T00:00:00Z",
    )
    assert bundle_path.name == "2025-01-01-test-export-11112222"
    assert (bundle_path / "capture.json").is_file()
    assert (bundle_path / "transcript.md").is_file()
    assert (bundle_path / "manifest.json").is_file()
    assert manifest.completeness_status == "complete"

    with pytest.raises(FileExistsError):
        write_bundle_atomic(payload=payload, out_dir=tmp_path, exported_at="2026-12-06T00:00:00Z")

    bundle_path_2, _ = write_bundle_atomic(
        payload=payload,
        out_dir=tmp_path,
        force=True,
        exported_at="2026-12-06T01:00:00Z",
    )
    assert bundle_path_2 == bundle_path
    loaded_manifest = json.loads((bundle_path / "manifest.json").read_text(encoding="utf-8"))
    assert loaded_manifest["exported_at"] == "2026-12-06T01:00:00Z"


def test_offline_bundle_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    capture_file = tmp_path / "raw.json"
    capture_file.write_text(json.dumps(_minimal_payload()), encoding="utf-8")
    out_dir = tmp_path / "exports"

    rc = main(["bundle", str(capture_file), "--out", str(out_dir)])
    assert rc == EXIT_OK
    stdout = capsys.readouterr().out
    assert "2025-01-01-test-export-11112222" in stdout

    # Re-bundling without --force fails cleanly with exit code 1.
    assert main(["bundle", str(capture_file), "--out", str(out_dir)]) == 1
    assert main(["bundle", str(capture_file), "--out", str(out_dir), "--force"]) == EXIT_OK

    # Direct helper smoke test.
    path, manifest = bundle_from_capture_file(capture_file, out_dir, force=True)
    assert path.is_dir()
    assert manifest.active_branch_messages == 1

    # Export validates targets before launching Chrome.
    assert main(["export"]) == 1
    assert main(["export", "https://chatgpt.com/share/abc12345"]) == 1


def test_chatgpt_client_auth_list_fetch_and_download(tmp_path: Path) -> None:
    # Unauthenticated non-interactive raises AuthRequiredError.
    unauth = _FakeEvaluator([{"accessToken": None}])
    with pytest.raises(AuthRequiredError):
        ensure_authenticated(unauth, interactive=False)

    # Wrong origin navigates to chatgpt.com and retries.
    nav_eval = _FakeEvaluator([{"wrong_origin": True}, {"accessToken": "tok-123"}])
    assert ensure_authenticated(nav_eval, interactive=False) == "tok-123"
    assert nav_eval.navigated == ["https://chatgpt.com"]

    # List conversations + fetch conversation.
    list_page = {
        "items": [{"id": "cid-1", "title": "Alpha", "create_time": 100, "update_time": 200}],
        "total": 1,
    }
    api_eval = _FakeEvaluator(
        [
            {"status": 200, "text": json.dumps(list_page)},
            {"status": 200, "text": json.dumps(_minimal_payload())},
        ]
    )
    items = list_conversations(api_eval, "tok-123")
    assert len(items) == 1
    assert items[0].title == "Alpha"
    conv = fetch_conversation(api_eval, "tok-123", "11112222-3333-4444-5555-666677778888")
    assert conv["title"] == "Test Export"

    # Resource download: one success, one missing file_id, one HTTP error.
    dl_eval = _FakeEvaluator(
        [
            {"b64": base64.b64encode(b"PNGDATA").decode("ascii"), "content_type": "image/png"},
            {"error": "metadata HTTP 404"},
        ]
    )
    refs = (
        ResourceRef(reference="file-service://f1", kind="generated_image", file_id="f1"),
        ResourceRef(reference="sandbox:/mnt/data/a.csv", kind="sandbox_file", filename="a.csv"),
        ResourceRef(reference="file-service://f2", kind="upload", file_id="f2", filename="doc.pdf"),
    )
    records = download_resources(dl_eval, "tok-123", "cid-1", refs, tmp_path / "resources")
    assert records[0].status == "retrieved"
    assert records[0].local_path == "resources/01-f1.png"
    assert (tmp_path / "resources" / "01-f1.png").read_bytes() == b"PNGDATA"
    assert records[1].status == "unavailable"
    assert records[2].status == "unavailable"
    assert records[2].reason == "metadata HTTP 404"
