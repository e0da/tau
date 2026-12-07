"""Behavioral, property-based, and live-socket tests for tau-core."""

from __future__ import annotations

import asyncio
import io
import json
import tempfile
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tau.adapters import config as config_adapter
from tau.adapters import control_socket, env, telemetry
from tau.domain.channels import ChannelStore
from tau.domain.config import ConfigStore


def test_env_scope_overrides_and_restores() -> None:
    assert env.get_env("TAU_TEST_UNSET_KEY") is None
    with env.scope({"TAU_TEST_UNSET_KEY": "outer"}):
        assert env.get_env("TAU_TEST_UNSET_KEY") == "outer"
        assert env.snapshot()["TAU_TEST_UNSET_KEY"] == "outer"
        with env.scope({"TAU_TEST_UNSET_KEY": None}):
            assert env.get_env("TAU_TEST_UNSET_KEY") is None
            assert "TAU_TEST_UNSET_KEY" not in env.snapshot()
        with env.scope({"TAU_TEST_UNSET_KEY": "inner"}):
            assert env.get_env("TAU_TEST_UNSET_KEY") == "inner"
        assert env.get_env("TAU_TEST_UNSET_KEY") == "outer"
    assert env.get_env("TAU_TEST_UNSET_KEY") is None


def test_config_store_precedence_and_context_scope() -> None:
    store = ConfigStore({"db": {"host": "cli.local"}}, {"db": {"host": "default", "port": 5432}})
    assert store.get("db.host") == "cli.local"
    assert store.get("db.port") == 5432
    with store.scope({"db": {"host": "ctx.local"}}):
        assert store.get("db.host") == "ctx.local"
        assert store.get("db.port") == 5432
    assert store.get("db.host") == "cli.local"
    with pytest.raises(KeyError, match=r"missing\.key"):
        store.get("missing.key")


def test_config_adapter_precedence_overrides_over_env_over_defaults() -> None:
    with env.scope({"CHATGPT_EXPORT_OUT": "/env/out", "GITHUB_RUN_ID": "999"}):
        cfg = config_adapter.load_config({"chatgpt": {"out_dir": "/cli/out"}})
        assert cfg.get("chatgpt.out_dir") == "/cli/out"
        assert cfg.get("ci.github.run_id") == "999"
        env_only = config_adapter.load_config()
        assert env_only.get("chatgpt.out_dir") == "/env/out"
        sub = config_adapter.subprocess_env({"NO_COLOR": "1"})
        assert sub["NO_COLOR"] == "1"
        assert sub["GITHUB_RUN_ID"] == "999"


def test_store_context_isolation_across_instances() -> None:
    cfg_a = ConfigStore({"db": {"host": "a"}})
    cfg_b = ConfigStore({"db": {"host": "b"}})
    with cfg_a.scope({"db": {"host": "override"}}):
        assert cfg_a.get("db.host") == "override"
        assert cfg_b.get("db.host") == "b"

    ch_a = ChannelStore(stable={"f": False}, channels={"canary": ("stable", {"f": True})})
    ch_b = ChannelStore(stable={"f": False})
    with ch_a.scope(channel="canary"):
        assert ch_a.enabled("f") is True
        assert ch_b.enabled("f") is False


@given(
    stable_val=st.booleans(),
    beta_val=st.booleans(),
    alpha_val=st.booleans(),
    ctx_val=st.booleans(),
)
def test_channel_store_precedence_property(
    stable_val: bool, beta_val: bool, alpha_val: bool, ctx_val: bool
) -> None:
    store = ChannelStore(
        stable={"feat": stable_val},
        channels={"beta": ("stable", {"feat": beta_val}), "alpha": ("beta", {"feat": alpha_val})},
    )
    assert store.enabled("feat") is stable_val
    with store.scope(channel="beta"):
        assert store.enabled("feat") is beta_val
        with store.scope(channel="alpha"):
            assert store.enabled("feat") is alpha_val
            with store.scope(flags={"feat": ctx_val}):
                assert store.enabled("feat") is ctx_val


def test_channel_store_live_switching_subscribers_and_validation() -> None:
    seen: list[str] = []
    store = ChannelStore(
        stable={"gpu": False, "fast": True},
        channels={"beta": ("stable", {"gpu": True}), "alpha": ("beta", {})},
    )
    unsub = store.subscribe(seen.append)
    store.switch_channel("beta")
    assert store.active_channel == "beta"
    assert store.enabled("gpu") is True
    assert store.enabled("fast") is True
    assert seen == ["beta"]
    unsub()
    store.switch_channel("alpha")
    assert seen == ["beta"]

    with pytest.raises(ValueError, match="Cycle detected"):
        ChannelStore(stable={"a": True}, channels={"x": ("y", {}), "y": ("x", {})})
    with pytest.raises(ValueError, match="Unknown parent"):
        ChannelStore(stable={"a": True}, channels={"x": ("missing", {})})
    with pytest.raises(ValueError, match="Unknown channel"):
        ChannelStore(stable={"a": True}, active_channel="missing")
    with pytest.raises(ValueError, match="Unknown channel"):
        store.switch_channel("missing")
    with pytest.raises(ValueError, match="Unknown channel"), store.scope(channel="missing"):
        pass
    with pytest.raises(KeyError, match="Unknown feature flag"):
        store.enabled("missing")


def test_telemetry_emits_jsonl_with_scoped_context() -> None:
    buf = io.StringIO()
    with telemetry.scope({"channel": "beta", "trace_id": "abc"}):
        telemetry.emit("request.done", fields={"status": 200}, stream=buf)
    parsed = json.loads(buf.getvalue())
    assert parsed["event"] == "request.done"
    assert parsed["channel"] == "beta"
    assert parsed["status"] == 200


def test_control_socket_round_trip() -> None:
    async def _run() -> None:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="tau-") as tmp:
            sock = Path(tmp) / "c.sock"
            server = control_socket.ControlSocketServer(
                sock, {"ping": lambda params: {"pong": params.get("v", 1)}}
            )
            await server.start()
            try:
                ok = await control_socket.send_control_request(sock, "ping", {"v": 42})
                assert ok == {"ok": True, "result": {"pong": 42}}
                err = await control_socket.send_control_request(sock, "nope")
                assert err["ok"] is False
            finally:
                await server.stop()

    asyncio.run(_run())
