"""Adapter and CLI integration tests for tau chatgpt-export."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import ClassVar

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
from tau.compose import bundle_store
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

    app_result = conversation.bundle(
        capture_file, store=bundle_store(), out_dir=out_dir, force=True
    )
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


def test_fs_bundle_store_adapter(tmp_path: Path) -> None:
    from tau.adapters.chatgpt_bundle import FsBundleStore

    store = FsBundleStore()
    assert isinstance(store.default_output_dir(), Path)

    res = store.write_bundle(_minimal_payload(), tmp_path / "out", force=False)
    assert res.bundle_path.exists()
    assert res.manifest.conversation.title == "Test Export"
    with pytest.raises(FileExistsError):
        store.write_bundle(_minimal_payload(), tmp_path / "out", force=False)
    res_forced = store.write_bundle(_minimal_payload(), tmp_path / "out", force=True)
    assert res_forced.bundle_path.exists()

    cap = tmp_path / "capture.json"
    cap.write_text(json.dumps(_minimal_payload()), encoding="utf-8")
    res2 = store.bundle_from_capture(cap, tmp_path / "out2", force=True)
    assert res2.bundle_path.exists()
    assert res2.manifest.conversation.id == "11112222-3333-4444-5555-666677778888"


class _SpyBundleStore:
    def __init__(self, tmp_path: Path) -> None:
        from tau.adapters.chatgpt_bundle import FsBundleStore

        self._real = FsBundleStore()
        self._tmp = tmp_path
        self.forces: list[bool] = []
        self.fetcher_counts: list[int] = []

    def default_output_dir(self) -> Path:
        return self._real.default_output_dir()

    def write_bundle(
        self,
        payload: dict[str, object],
        out_dir: Path,
        *,
        force: bool = False,
        resource_fetcher: object = None,
    ) -> object:
        self.forces.append(force)
        if callable(resource_fetcher):
            recs = resource_fetcher(
                (ResourceRef("sandbox:/mnt/a.csv", "sandbox_file", filename="a.csv"),),
                self._tmp / "res",
            )
            self.fetcher_counts.append(len(recs))  # type: ignore[arg-type]
        return self._real.write_bundle(
            payload,
            out_dir,
            force=force,
            resource_fetcher=resource_fetcher,  # type: ignore[arg-type]
        )

    def bundle_from_capture(
        self, capture_json: Path, out_dir: Path, *, force: bool = False
    ) -> object:
        return self._real.bundle_from_capture(capture_json, out_dir, force=force)


class _FakeBrowser:
    cdp_url = "http://127.0.0.1:9222"
    seen_profiles: ClassVar[list[object]] = []

    def __init__(self, **kw: object) -> None:
        _FakeBrowser.seen_profiles.append(kw.get("profile_dir"))

    def __enter__(self) -> _FakeBrowser:
        return self

    def __exit__(self, *_exc: object) -> None:
        pass


class _FakeCdp(_FakeEvaluator):
    queued: ClassVar[list[list[object]]] = []

    def __init__(self, _ws_url: str) -> None:
        super().__init__(_FakeCdp.queued.pop(0))

    def __enter__(self) -> _FakeCdp:
        return self

    def __exit__(self, *_exc: object) -> None:
        pass


def test_cdp_chatgpt_client_adapter(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from tau.adapters import chatgpt_cdp
    from tau.adapters.chatgpt_cdp import CdpChatGptClient
    from tau.contracts.chatgpt import SessionConfig

    _FakeBrowser.seen_profiles = []

    list_calls: list[tuple[bool, int]] = []
    orig_list = chatgpt_cdp.list_conversations

    def _spy_list(
        cdp: object, token: str, *, archived: bool = False, limit: int = 50
    ) -> list[object]:
        list_calls.append((archived, limit))
        return orig_list(cdp, token, archived=archived, limit=limit)  # type: ignore[arg-type,return-value]

    fetched_cids: list[str] = []
    orig_fetch = chatgpt_cdp.fetch_conversation_raw

    def _spy_fetch(cdp: object, token: str, cid: str) -> dict[str, object]:
        fetched_cids.append(cid)
        return orig_fetch(cdp, token, cid)  # type: ignore[arg-type]

    p1 = _minimal_payload()
    p2 = {**_minimal_payload(), "id": "22222222-3333-4444-5555-666677778888", "title": "Second"}
    _FakeCdp.queued = [
        [{"accessToken": "tok"}],
        [
            {"accessToken": "tok"},
            {
                "status": 200,
                "text": json.dumps({"items": [{"id": "c1", "title": "A"}], "total": 1}),
            },
            {
                "status": 200,
                "text": json.dumps({"items": [{"id": "c2", "title": "B"}], "total": 1}),
            },
        ],
        [
            {"accessToken": "tok"},
            {"status": 200, "text": json.dumps(p1)},
            {"status": 200, "text": json.dumps(p2)},
        ],
    ]

    def _resolve(url: str) -> str:
        return f"ws://{url}"

    monkeypatch.setattr(chatgpt_cdp, "BrowserSession", _FakeBrowser)
    monkeypatch.setattr(chatgpt_cdp, "resolve_page_ws_url", _resolve)
    monkeypatch.setattr(chatgpt_cdp, "CdpClient", _FakeCdp)
    monkeypatch.setattr(chatgpt_cdp, "list_conversations", _spy_list)
    monkeypatch.setattr(chatgpt_cdp, "fetch_conversation_raw", _spy_fetch)

    prof = tmp_path / "prof"
    spy_store = _SpyBundleStore(tmp_path)
    client = CdpChatGptClient()
    session = SessionConfig(interactive=False, profile_dir=prof)
    assert client.login(session) is True
    listed = client.list_conversations(session, archived=True, limit=10)
    assert [c.id for c in listed] == ["c1", "c2"]
    assert list_calls == [(False, 10), (True, 10)]

    cids = ("11112222-3333-4444-5555-666677778888", "22222222-3333-4444-5555-666677778888")
    exported = client.export_conversations(
        session,
        cids,
        tmp_path / "exp",
        spy_store,  # pyright: ignore[reportArgumentType]
        force=True,
    )
    assert len(exported) == 2
    assert fetched_cids == list(cids)
    assert spy_store.forces == [True, True]
    assert spy_store.fetcher_counts == [1, 1]
    assert _FakeBrowser.seen_profiles == [prof, prof, prof]
