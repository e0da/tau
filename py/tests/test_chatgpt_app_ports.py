"""Fake-port unit tests for tau.app.chatgpt (auth & conversation) with zero IO/browser."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from tau.app.chatgpt import auth, conversation
from tau.contracts.chatgpt import (
    AmbiguousMatchError,
    BundleStore,
    ConversationSummary,
    ExportRequest,
    ExportResult,
    FileDigest,
    Manifest,
    ResourceRecord,
    ResourceRef,
    SessionConfig,
)


def _summary(cid: str, title: str, *, is_archived: bool = False) -> ConversationSummary:
    return ConversationSummary(
        id=cid,
        title=title,
        create_time=None,
        update_time=None,
        is_archived=is_archived,
        url=f"https://chatgpt.com/c/{cid}",
    )


def _dummy_result(cid: str, out_dir: Path) -> ExportResult:
    digest = FileDigest(path="f", sha256="0" * 64, bytes=1)
    manifest = Manifest(
        schema_version="1.0.0",
        tool_version="0.1.0",
        exported_at="2026-12-08T00:00:00Z",
        conversation=_summary(cid, f"Title {cid}"),
        completeness_status="complete",
        active_branch_messages=1,
        total_mapping_nodes=1,
        alternate_branches=0,
        resource_coverage="none_referenced",
        warnings=(),
        capture_json=digest,
        transcript_md=digest,
        resources=(),
    )
    return ExportResult(bundle_path=out_dir / cid, manifest=manifest)


@dataclass
class FakeBundleStore:
    default_dir: Path
    bundled_captures: list[tuple[Path, Path, bool]] = field(default_factory=list)

    def default_output_dir(self) -> Path:
        return self.default_dir

    def write_bundle(
        self,
        payload: dict[str, Any],
        out_dir: Path,
        *,
        force: bool = False,
        resource_fetcher: Callable[[tuple[ResourceRef, ...], Path], tuple[ResourceRecord, ...]]
        | None = None,
    ) -> ExportResult:
        del force, resource_fetcher
        return _dummy_result(str(payload.get("id", "x")), out_dir)

    def bundle_from_capture(
        self, capture_json: Path, out_dir: Path, *, force: bool = False
    ) -> ExportResult:
        self.bundled_captures.append((capture_json, out_dir, force))
        return _dummy_result(capture_json.stem, out_dir)


@dataclass
class FakeChatGptClient:
    items: list[ConversationSummary] = field(default_factory=list)
    logins: list[SessionConfig] = field(default_factory=list)
    exported: list[tuple[tuple[str, ...], Path, bool]] = field(default_factory=list)

    def login(self, session: SessionConfig) -> bool:
        self.logins.append(session)
        return True

    def list_conversations(
        self, session: SessionConfig, *, archived: bool = False, limit: int = 50
    ) -> list[ConversationSummary]:
        del session, limit
        return [i for i in self.items if archived or not i.is_archived]

    def export_conversations(
        self,
        session: SessionConfig,
        conversation_ids: tuple[str, ...],
        out_dir: Path,
        store: BundleStore,
        *,
        force: bool = False,
    ) -> tuple[ExportResult, ...]:
        del session, store
        self.exported.append((conversation_ids, out_dir, force))
        return tuple(_dummy_result(cid, out_dir) for cid in conversation_ids)


def test_auth_login_and_conversation_list_search_via_fake_ports() -> None:
    client = FakeChatGptClient(
        items=[
            _summary("11111111-1111-1111-1111-111111111111", "Alpha Notes"),
            _summary("22222222-2222-2222-2222-222222222222", "Beta Archived", is_archived=True),
        ]
    )
    assert auth.login(client=client) is True
    assert len(client.logins) == 1
    assert len(conversation.list(client=client)) == 1
    assert len(conversation.list(client=client, archived=True)) == 2
    found = conversation.search(None, "alpha", client=client)
    assert [c.id for c in found] == ["11111111-1111-1111-1111-111111111111"]
    assert conversation.search(None, "beta", archived=False, client=client) == ()
    found_archived = conversation.search(None, "beta", archived=True, client=client)
    assert [c.id for c in found_archived] == ["22222222-2222-2222-2222-222222222222"]


def test_conversation_export_and_bundle_via_fake_ports(tmp_path: Path) -> None:
    c1 = "11111111-1111-1111-1111-111111111111"
    c2 = "22222222-2222-2222-2222-222222222222"
    c3 = "33333333-3333-3333-3333-333333333333"
    client = FakeChatGptClient(
        items=[
            _summary(c1, "Project Plan"),
            _summary(c2, "Project Retro"),
            _summary(c3, "Archived Spec", is_archived=True),
        ]
    )
    store = FakeBundleStore(default_dir=tmp_path / "default_out")

    with pytest.raises(ValueError, match="Provide at least one"):
        conversation.export(ExportRequest(targets=()), client=client, store=store)

    with pytest.raises(LookupError, match="No conversations matched"):
        conversation.export(ExportRequest(targets=(), query="nope"), client=client, store=store)

    with pytest.raises(AmbiguousMatchError):
        conversation.export(ExportRequest(targets=(), query="project"), client=client, store=store)

    res = conversation.export(
        ExportRequest(targets=(), query="project", force=True),
        client=client,
        store=store,
        selector=lambda matches: [matches[1].id],
    )
    assert [r.bundle_path for r in res] == [tmp_path / "default_out" / c2]
    assert client.exported[-1] == ((c2,), tmp_path / "default_out", True)

    with pytest.raises(LookupError, match="No conversations matched"):
        conversation.export(
            ExportRequest(targets=(), query="archived spec", archived=False),
            client=client,
            store=store,
        )
    res_arch = conversation.export(
        ExportRequest(targets=(), query="archived spec", archived=True),
        client=client,
        store=store,
    )
    assert [r.bundle_path for r in res_arch] == [tmp_path / "default_out" / c3]

    b = conversation.bundle(Path("~/cap.json"), out_dir=Path("~/out"), store=store, force=True)
    assert b.bundle_path == Path("~/out").expanduser() / "cap"
    assert store.bundled_captures == [
        (Path("~/cap.json").expanduser(), Path("~/out").expanduser(), True)
    ]
