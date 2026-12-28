"""Executable pytest-bdd bindings for docs/specs/config-surface.feature."""
# pyright: reportUntypedFunctionDecorator=false, reportUnknownMemberType=false

from __future__ import annotations

import asyncio
import tomllib
from pathlib import Path
from typing import cast

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tau.adapters import env
from tau.adapters.config import config, load_config

REPO_ROOT = Path(__file__).resolve().parents[2]
scenarios(str(REPO_ROOT / "docs" / "specs" / "config-surface.feature"))


@pytest.fixture
def cfg_ctx(tmp_path: Path) -> dict[str, object]:
    return {
        "tmp_path": tmp_path,
        "toml_path": tmp_path / "config.toml",
        "results": {},
        "error": None,
        "task_results": None,
    }


@given(parsers.parse('a valid TOML config file setting chatgpt.out_dir to "{val}"'))
def _write_valid_toml(cfg_ctx: dict[str, object], val: str) -> None:
    toml_path = cfg_ctx["toml_path"]
    assert isinstance(toml_path, Path)
    toml_path.write_text(f'[chatgpt]\nout_dir = "{val}"\n', encoding="utf-8")


@given(parsers.parse('a sibling local.toml file setting chatgpt.out_dir to "{val}"'))
def _write_local_toml(cfg_ctx: dict[str, object], val: str) -> None:
    toml_path = cfg_ctx["toml_path"]
    assert isinstance(toml_path, Path)
    toml_path.with_name("local.toml").write_text(
        f'[chatgpt]\nout_dir = "{val}"\n', encoding="utf-8"
    )


@when(
    "I resolve chatgpt.out_dir across default, config.toml, local.toml, env, override, "
    "and context scope tiers"
)
def _resolve_6_tiers(cfg_ctx: dict[str, object]) -> None:
    toml_path = cfg_ctx["toml_path"]
    tmp_path = cfg_ctx["tmp_path"]
    assert isinstance(toml_path, Path) and isinstance(tmp_path, Path)
    missing = tmp_path / "absent" / "config.toml"
    config_only_dir = tmp_path / "config-only"
    config_only_dir.mkdir(exist_ok=True)
    config_only = config_only_dir / "config.toml"
    config_only.write_text(toml_path.read_text(encoding="utf-8"), encoding="utf-8")

    with env.scope({"CHATGPT_EXPORT_OUT": None}):
        default_val = load_config(config_file=missing).get("chatgpt.out_dir")
        file_val = load_config(config_file=config_only).get("chatgpt.out_dir")
        local_val = load_config(config_file=toml_path).get("chatgpt.out_dir")
    with env.scope({"CHATGPT_EXPORT_OUT": "/env/out"}):
        env_val = load_config(config_file=toml_path).get("chatgpt.out_dir")
        ovr_cfg = load_config({"chatgpt": {"out_dir": "/cli/out"}}, config_file=toml_path)
        ovr_val = ovr_cfg.get("chatgpt.out_dir")
        with ovr_cfg.scope({"chatgpt": {"out_dir": "/ctx/out"}}):
            ctx_val = ovr_cfg.get("chatgpt.out_dir")

    cfg_ctx["results"] = {
        "default": default_val,
        "file": file_val,
        "local": local_val,
        "env": env_val,
        "override": ovr_val,
        "context": ctx_val,
    }


@then("each higher tier shadows the lower tier in strict order")
def _assert_6_tiers(cfg_ctx: dict[str, object]) -> None:
    results = cfg_ctx["results"]
    assert isinstance(results, dict)
    assert results["default"] == Path.home() / "Documents" / "ChatGPT Exports"
    assert results["file"] == Path("/toml/out")
    assert results["local"] == Path("/local/out")
    assert results["env"] == Path("/env/out")
    assert results["override"] == Path("/cli/out")
    assert results["context"] == Path("/ctx/out")


@given("the shared contextual config surface")
def _shared_config() -> None:
    assert config is not None


@when(parsers.parse('I scope paths.data_dir to "{data_dir}"'))
def _scope_data_dir(cfg_ctx: dict[str, object], data_dir: str) -> None:
    with config.scope({"paths": {"data_dir": data_dir}}):
        derived = config.get("chatgpt.profile_dir")
        with config.scope({"chatgpt": {"profile_dir": "/explicit/profile"}}):
            explicit = config.get("chatgpt.profile_dir")
    cfg_ctx["results"] = {"derived": derived, "explicit": explicit}


@then(parsers.parse('chatgpt.profile_dir resolves to "{expected}"'))
def _assert_derived_profile(cfg_ctx: dict[str, object], expected: str) -> None:
    results = cfg_ctx["results"]
    assert isinstance(results, dict)
    assert results["derived"] == Path(expected)


@then("an explicit chatgpt.profile_dir override inside the scope wins over the derived path")
def _assert_explicit_profile(cfg_ctx: dict[str, object]) -> None:
    results = cfg_ctx["results"]
    assert isinstance(results, dict)
    assert results["explicit"] == Path("/explicit/profile")


@given("a malformed TOML config file at the configured config path")
def _write_bad_toml(cfg_ctx: dict[str, object]) -> None:
    toml_path = cfg_ctx["toml_path"]
    assert isinstance(toml_path, Path)
    toml_path.write_text("[chatgpt\nout_dir = broken\n", encoding="utf-8")


@when("I load config from that TOML file")
def _load_bad_toml(cfg_ctx: dict[str, object]) -> None:
    toml_path = cfg_ctx["toml_path"]
    assert isinstance(toml_path, Path)
    try:
        load_config(config_file=toml_path)
    except tomllib.TOMLDecodeError as err:
        cfg_ctx["error"] = err


@then("config loading raises a TOML decode error")
def _assert_toml_error(cfg_ctx: dict[str, object]) -> None:
    assert isinstance(cfg_ctx["error"], tomllib.TOMLDecodeError)


@when(
    parsers.parse('two concurrent asyncio tasks scope chatgpt.out_dir to "{val_a}" and "{val_b}"')
)
def _run_concurrent_tasks(cfg_ctx: dict[str, object], val_a: str, val_b: str) -> None:
    outer_before = config.get("chatgpt.out_dir")

    entered = asyncio.Event()
    overlapped = asyncio.Event()

    async def _worker(val: str, *, first_task: bool) -> tuple[Path, Path]:
        with config.scope({"chatgpt": {"out_dir": val}}):
            first = config.get("chatgpt.out_dir")
            if first_task:
                entered.set()
                await overlapped.wait()
            else:
                await entered.wait()
                overlapped.set()
            second = config.get("chatgpt.out_dir")
            return first, second

    async def _both() -> tuple[tuple[Path, Path], tuple[Path, Path]]:
        return await asyncio.gather(
            _worker(val_a, first_task=True), _worker(val_b, first_task=False)
        )

    res_a, res_b = asyncio.run(_both())
    outer_after = config.get("chatgpt.out_dir")
    cfg_ctx["task_results"] = (res_a, res_b, outer_before, outer_after, Path(val_a), Path(val_b))


@then("each task observes only its own scoped value and the outer value stays unchanged")
def _assert_task_isolation(cfg_ctx: dict[str, object]) -> None:
    tr = cast(
        tuple[tuple[Path, Path], tuple[Path, Path], Path, Path, Path, Path],
        cfg_ctx["task_results"],
    )
    res_a, res_b, outer_before, outer_after, expected_a, expected_b = tr
    assert res_a == (expected_a, expected_a)
    assert res_b == (expected_b, expected_b)
    assert outer_before == outer_after
