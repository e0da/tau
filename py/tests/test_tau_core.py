"""Behavioral, property-based, and live-socket tests for tau-core."""

from __future__ import annotations

import asyncio
import io
import json
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Mapping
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


def test_config_store_derived_resolvers_cycles_and_subscriptions() -> None:
    def _doubled(s: ConfigStore) -> int:
        return int(str(s.get("base"))) * 2

    def _get_b(s: ConfigStore) -> object:
        return s.get("b")

    def _get_a(s: ConfigStore) -> object:
        return s.get("a")

    events: list[str] = []
    store = ConfigStore({"base": 10, "doubled": _doubled})
    unsub = store.subscribe(lambda: events.append("reloaded"))
    assert store.get("doubled") == 20
    with store.scope({"base": 25}):
        assert store.get("doubled") == 50
    store.replace_layers({"base": 3, "doubled": _doubled})
    assert store.get("doubled") == 6
    assert events == ["reloaded"]
    unsub()
    store.replace_layers({"base": 4})
    assert events == ["reloaded"]

    cyclic = ConfigStore({"a": _get_b, "b": _get_a})
    with pytest.raises(ValueError, match="Cycle detected"):
        cyclic.get("a")


def test_config_adapter_precedence_overrides_over_env_over_defaults(tmp_path: Path) -> None:
    missing = tmp_path / "absent.toml"
    with env.scope(
        {
            "CHATGPT_EXPORT_OUT": "/env/out",
            "GITHUB_RUN_ID": "999",
            "GITHUB_EVENT_NAME": "push",
            "XDG_DATA_HOME": None,
        }
    ):
        cfg = config_adapter.load_config({"chatgpt": {"out_dir": "/cli/out"}}, config_file=missing)
        assert cfg.get("chatgpt.out_dir") == Path("/cli/out")
        assert cfg.get("paths.config_file") == missing
        assert cfg.get("ci.run.id") == "999"
        assert cfg.get("ci.run.tier") == "main"
        assert cfg.get("paths.data_dir") == Path.home() / ".local" / "share"
        env_only = config_adapter.load_config(config_file=missing)
        assert env_only.get("chatgpt.out_dir") == Path("/env/out")
        sub = config_adapter.subprocess_env({"NO_COLOR": "1"})
        assert sub["NO_COLOR"] == "1"
        assert sub["GITHUB_RUN_ID"] == "999"

        bad_tier = config_adapter.load_config(
            {"ci": {"run": {"tier": "staging"}}}, config_file=missing
        )
        with pytest.raises(ValueError, match=r"Invalid ci\.run\.tier"):
            bad_tier.get("ci.run.tier")


def test_config_import_performs_no_disk_io_and_fails_loud_on_first_read(tmp_path: Path) -> None:
    bad_cfg = tmp_path / "tau" / "config.toml"
    bad_cfg.parent.mkdir(parents=True)
    bad_cfg.write_text("[chatgpt\nout_dir = broken\n", encoding="utf-8")
    sub_env = config_adapter.subprocess_env({"XDG_CONFIG_HOME": str(tmp_path)})
    sub_env.pop("CHATGPT_EXPORT_OUT", None)

    imported = subprocess.run(
        [sys.executable, "-c", "import tau.adapters.config"],
        env=sub_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert imported.returncode == 0, imported.stderr

    read = subprocess.run(
        [
            sys.executable,
            "-c",
            "from tau.adapters.config import config; config.get('chatgpt.out_dir')",
        ],
        env=sub_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert read.returncode != 0
    assert "TOMLDecodeError" in read.stderr

    bad_cfg.write_text('[chatgpt]\nout_dir = "/lazy-v1"\n', encoding="utf-8")
    cached_check = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from pathlib import Path; "
                "from tau.adapters.config import config; "
                "first = config.get('chatgpt.out_dir'); "
                f"Path({str(bad_cfg)!r}).write_text('[chatgpt]\\nout_dir = \"/lazy-v2\"\\n'); "
                "second = config.get('chatgpt.out_dir'); "
                "assert first == second == Path('/lazy-v1'), (first, second)"
            ),
        ],
        env=sub_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert cached_check.returncode == 0, cached_check.stderr


def test_local_toml_precedence_and_section_merge(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "tau"
    cfg_dir.mkdir(parents=True)
    config_file = cfg_dir / "config.toml"
    local_file = cfg_dir / "local.toml"
    config_file.write_text(
        '[pr]\nintegrator_principal = "principal.custom_integrator"\n\n'
        '[broker]\nurl = "https://config.example"\n'
        'bearer_token = "cfg-tok"\n'
        'review_bearer_token = "cfg-rev"\n',
        encoding="utf-8",
    )
    local_file.write_text('[broker]\nbearer_token = "local-tok"\n', encoding="utf-8")

    with env.scope({"TAU_BROKER_TOKEN": None, "TAU_BROKER_BEARER_TOKEN": None}):
        cfg = config_adapter.load_config(config_file=config_file)
        assert cfg.get("broker.bearer_token") == "local-tok"
        assert cfg.get("broker.url") == "https://config.example"
        assert cfg.get("broker.review_bearer_token") == "cfg-rev"
        assert cfg.get("pr.integrator_principal") == "principal.custom_integrator"
        assert cfg.get("pr.wip_cap") == 4
        assert cfg.get("paths.local_config_file") == local_file

    with env.scope({"TAU_BROKER_TOKEN": "env-tok"}):
        env_cfg = config_adapter.load_config(config_file=config_file)
        assert env_cfg.get("broker.bearer_token") == "env-tok"
        ovr_cfg = config_adapter.load_config(
            {"broker": {"bearer_token": "cli-tok"}}, config_file=config_file
        )
        assert ovr_cfg.get("broker.bearer_token") == "cli-tok"

    with env.scope(
        {
            "XDG_CONFIG_HOME": str(tmp_path),
            "TAU_BROKER_TOKEN": None,
            "TAU_BROKER_BEARER_TOKEN": None,
        }
    ):
        xdg_cfg = config_adapter.load_config()
        assert xdg_cfg.get("broker.bearer_token") == "local-tok"
        assert xdg_cfg.get("pr.integrator_principal") == "principal.custom_integrator"
        assert xdg_cfg.get("paths.local_config_file") == local_file


def test_malformed_local_toml_fails_loud(tmp_path: Path) -> None:
    config_file = tmp_path / "config.toml"
    config_file.write_text("[pr]\nwip_cap = 4\n", encoding="utf-8")
    (tmp_path / "local.toml").write_text("[broker\nbearer_token = broken\n", encoding="utf-8")

    with pytest.raises(tomllib.TOMLDecodeError):
        config_adapter.load_config(config_file=config_file)


def test_load_config_explicit_local_toml_omits_duplicate_layer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    local_file = tmp_path / "local.toml"
    local_file.write_text('[broker]\nbearer_token = "only-once"\n', encoding="utf-8")

    parse_calls = 0
    real_loads = tomllib.loads

    def _counting_loads(data: str) -> dict[str, object]:
        nonlocal parse_calls
        parse_calls += 1
        return real_loads(data)

    monkeypatch.setattr(tomllib, "loads", _counting_loads)

    with env.scope({"TAU_BROKER_TOKEN": None, "TAU_BROKER_BEARER_TOKEN": None}):
        cfg = config_adapter.load_config(config_file=local_file)
        assert cfg.get("broker.bearer_token") == "only-once"
        assert cfg.get("paths.config_file") == local_file
        assert cfg.get("paths.local_config_file") == local_file

    assert parse_calls == 1


def test_scoped_config_file_derives_sibling_local_config_file(tmp_path: Path) -> None:
    scoped_cfg = tmp_path / "custom" / "config.toml"
    with config_adapter.config.scope({"paths": {"config_file": scoped_cfg}}):
        assert config_adapter.config.get("paths.config_file") == scoped_cfg
        assert (
            config_adapter.config.get("paths.local_config_file")
            == tmp_path / "custom" / "local.toml"
        )


def test_lazy_file_defers_local_toml_until_first_read(tmp_path: Path) -> None:
    bad_local = tmp_path / "tau" / "local.toml"
    bad_local.parent.mkdir(parents=True)
    bad_local.write_text("[broker\nbearer_token = broken\n", encoding="utf-8")
    sub_env = config_adapter.subprocess_env({"XDG_CONFIG_HOME": str(tmp_path)})
    for key in ("TAU_BROKER_TOKEN", "TAU_BROKER_BEARER_TOKEN"):
        sub_env.pop(key, None)

    imported = subprocess.run(
        [sys.executable, "-c", "import tau.adapters.config"],
        env=sub_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert imported.returncode == 0, imported.stderr

    read = subprocess.run(
        [
            sys.executable,
            "-c",
            "from tau.adapters.config import config; config.get('broker.bearer_token')",
        ],
        env=sub_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert read.returncode != 0
    assert "TOMLDecodeError" in read.stderr

    bad_local.write_text('[broker]\nbearer_token = "lazy-v1"\n', encoding="utf-8")
    cached_check = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from pathlib import Path; "
                "from tau.adapters.config import config; "
                "first = config.get('broker.bearer_token'); "
                f"Path({str(bad_local)!r}).write_text('[broker]\\nbearer_token = \"lazy-v2\"\\n'); "
                "second = config.get('broker.bearer_token'); "
                "assert first == second == 'lazy-v1', (first, second)"
            ),
        ],
        env=sub_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert cached_check.returncode == 0, cached_check.stderr


def test_shared_config_reload_caches_reads_and_notifies_subscribers(tmp_path: Path) -> None:
    toml_file = tmp_path / "config.toml"
    toml_file.write_text('[chatgpt]\nout_dir = "/v1"\n', encoding="utf-8")
    events: list[str] = []
    unsub = config_adapter.config.subscribe(lambda: events.append("reloaded"))
    try:
        with env.scope({"CHATGPT_EXPORT_OUT": None}):
            config_adapter.reload_config(config_file=toml_file)
            assert config_adapter.config.get("chatgpt.out_dir") == Path("/v1")
            assert config_adapter.config.get("paths.config_file") == toml_file
            toml_file.write_text('[chatgpt]\nout_dir = "/v2"\n', encoding="utf-8")
            assert config_adapter.config.get("chatgpt.out_dir") == Path("/v1")
            config_adapter.reload_config(config_file=toml_file)
            assert config_adapter.config.get("chatgpt.out_dir") == Path("/v2")
    finally:
        unsub()
    assert events == ["reloaded", "reloaded"]


def test_managed_env_keys_are_isolated_by_test_harness() -> None:
    keys = config_adapter.MANAGED_ENV_KEYS
    for expected in (
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "CHATGPT_EXPORT_OUT",
        "GITHUB_EVENT_NAME",
        "GITHUB_RUN_ID",
        "JOB_STATUS",
    ):
        assert expected in keys
    for key in keys:
        if key != "XDG_CONFIG_HOME":
            assert env.get_env(key) is None, f"Host env leaked into tests: {key}"
    with pytest.raises(KeyError, match=r"ci\.run\.event_name"):
        config_adapter.config.get("ci.run.event_name")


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
    async def _async_echo(params: Mapping[str, object]) -> Mapping[str, object]:
        await asyncio.sleep(0)
        return {"echo": params.get("msg", "")}

    async def _run() -> None:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="tau-") as tmp:
            sock = Path(tmp) / "c.sock"
            server = control_socket.ControlSocketServer(
                sock,
                {
                    "ping": lambda params: {"pong": params.get("v", 1)},
                    "echo": _async_echo,
                },
            )
            await server.start()
            try:
                ok = await control_socket.send_control_request(sock, "ping", {"v": 42})
                assert ok == {"ok": True, "result": {"pong": 42}}
                async_ok = await control_socket.send_control_request(sock, "echo", {"msg": "hello"})
                assert async_ok == {"ok": True, "result": {"echo": "hello"}}
                err = await control_socket.send_control_request(sock, "nope")
                assert err["ok"] is False
            finally:
                await server.stop()

    asyncio.run(_run())
