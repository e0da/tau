"""Tests targeting real mutmut operator blind spots across tau.domain and tau.adapters."""

from __future__ import annotations

import asyncio
import io
import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from tau.adapters import control_socket, env, telemetry
from tau.domain.bus import Json, merge_patch, new_message_id, parse_member
from tau.domain.config import ConfigStore
from tau.domain.docs import GovernedDoc, extract_frontmatter, render_index


def test_merge_patch_nested_dict_preserves_unpatched_keys() -> None:
    """RFC 7396 nested merge must preserve untouched keys in nested dicts."""
    base: Json = {"a": {"keep": 1, "replace": 2}, "top": True}
    patch: Json = {"a": {"replace": 3, "add": 4}}
    assert merge_patch(base, patch) == {"a": {"keep": 1, "replace": 3, "add": 4}, "top": True}


def test_env_snapshot_removes_keys_unset_by_nested_scope() -> None:
    """env.snapshot() must omit os.environ keys set to None in an active env.scope()."""
    assert "PATH" in env.snapshot()
    with env.scope({"PATH": None}):
        assert "PATH" not in env.snapshot()


def test_telemetry_emit_uses_utc_and_defaults_to_stdout(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """telemetry.emit() passes UTC to datetime.now() and writes to sys.stdout when stream=None."""
    seen_tz: list[object] = []

    class _SpyDatetime(datetime):
        @classmethod
        def now(cls, tz: object = None) -> datetime:  # type: ignore[override]
            seen_tz.append(tz)
            return datetime(2026, 12, 9, 0, 0, 0, tzinfo=UTC)

    monkeypatch.setattr(telemetry, "datetime", _SpyDatetime)
    record = telemetry.emit("blindspot.utc", fields={"ok": True})
    assert seen_tz == [UTC]
    assert record["timestamp"] == "2026-12-09T00:00:00Z"

    out = capsys.readouterr().out
    parsed = json.loads(out)
    assert parsed["event"] == "blindspot.utc"
    assert parsed["ok"] is True

    buf = io.StringIO()
    telemetry.emit("blindspot.buf", stream=buf)
    assert json.loads(buf.getvalue())["event"] == "blindspot.buf"


def test_config_store_derived_chain_and_cycle_check_path() -> None:
    """ConfigStore.get passes path to _resolve_value so chains succeed and cycles name the key."""

    def _from_b(s: ConfigStore) -> str:
        return f"from-{s.get('b')}"

    def _leaf(_s: ConfigStore) -> str:
        return "leaf"

    def _loop(s: ConfigStore) -> object:
        return s.get("loop")

    def _from_cb(s: ConfigStore) -> str:
        return f"ctx-{s.get('cb')}"

    def _val(_s: ConfigStore) -> str:
        return "val"

    def _cloop(s: ConfigStore) -> object:
        return s.get("cloop")

    store = ConfigStore({"a": _from_b, "b": _leaf, "loop": _loop})
    assert store.get("a") == "from-leaf"
    with pytest.raises(ValueError, match="loop"):
        store.get("loop")

    with store.scope({"ca": _from_cb, "cb": _val, "cloop": _cloop}):
        assert store.get("ca") == "ctx-val"
        with pytest.raises(ValueError, match="cloop"):
            store.get("cloop")


def test_docs_render_index_empty_depends_on_renders_em_dash() -> None:
    """render_index renders '—' when a governed doc has no depends_on."""
    doc = GovernedDoc(
        id="adr-0099",
        kind="adr",
        status="accepted",
        title="Standalone",
        path="docs/adr/0099-standalone.md",
        depends_on=(),
    )
    rendered = render_index([doc])
    assert (
        "| `adr-0099` | `adr` | `accepted` | [Standalone](adr/0099-standalone.md) | — |" in rendered
    )


def test_docs_extract_frontmatter_ignores_horizontal_rule_in_body() -> None:
    """extract_frontmatter uses the first closing '---', not a later horizontal rule in the body."""
    md = "---\nid: doc-1\n---\n\nIntro paragraph.\n\n---\n\nSecond section.\n"
    assert extract_frontmatter(md, "docs/sample.md") == "id: doc-1\n"


def test_control_socket_non_dict_params_normalized_to_empty_dict() -> None:
    """ControlSocketServer normalizes non-dict JSON-RPC params to {}."""
    received: list[dict[str, object]] = []

    with tempfile.TemporaryDirectory(prefix="tau-cs-", dir="/tmp") as td:
        sock_path = Path(td) / "c.sock"

        async def scenario() -> dict[str, object]:
            server = control_socket.ControlSocketServer(
                sock_path,
                {"echo": lambda params: (received.append(dict(params)), {"got": params})[1]},
            )
            await server.start()
            try:
                reader, writer = await asyncio.open_unix_connection(str(sock_path))
                try:
                    writer.write(
                        (json.dumps({"method": "echo", "params": ["not-a-dict"]}) + "\n").encode()
                    )
                    await writer.drain()
                    line = await reader.readline()
                    return json.loads(line.decode("utf-8"))  # type: ignore[no-any-return]
                finally:
                    writer.close()
                    await writer.wait_closed()
            finally:
                await server.stop()

        resp = asyncio.run(scenario())
    assert resp == {"ok": True, "result": {"got": {}}}
    assert received == [{}]


def test_parse_member_rejects_multi_underscore_prefix() -> None:
    """parse_member rejects a multi-underscore prefix even with a valid base32 suffix."""
    suffix = new_message_id().split("_", 1)[1]
    assert parse_member(f"member_{suffix}") == f"member_{suffix}"
    with pytest.raises(ValueError, match="not a member id"):
        parse_member(f"member_extra_{suffix}")
