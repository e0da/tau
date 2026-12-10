"""`tau overlay sync` generates the user-level config from the chain; `--check` finds drift."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from tau.adapters.overlay_fs import FsOverlay
from tau.app.overlay import sync
from tau.domain.overlay import GENERATED_HEADER, render_config

OVERLAY_TOML = """\
[bus]
url = "nats://hub.example:4222"

[team]
size = 3

[overrides]
"bus.url" = "This machine joins the shared hub."
"""


def overlay(tmp_path: Path, text: str = OVERLAY_TOML) -> tuple[Path, Path]:
    repo = tmp_path / "overlay"
    (repo / "config").mkdir(parents=True)
    (repo / "config" / "tau.toml").write_text(text, encoding="utf-8")
    return repo, tmp_path / "home" / "config.toml"


def test_render_is_toml_with_a_generated_header() -> None:
    text = render_config({"bus.url": 'say "hi"', "team.size": 3}, {"bus.url": "why"})
    assert text.startswith(GENERATED_HEADER)
    assert tomllib.loads(text) == {"bus": {"url": 'say "hi"'}, "team": {"size": 3}}


def test_sync_writes_the_chain_config_and_a_second_sync_writes_nothing(tmp_path: Path) -> None:
    repo, target = overlay(tmp_path)
    store = FsOverlay(repo, target)
    assert sync(store=store) == 0
    written = target.read_text(encoding="utf-8")
    assert tomllib.loads(written)["bus"] == {"url": "nats://hub.example:4222"}
    assert "# override of tau's default: This machine joins the shared hub." in written
    mtime = target.stat().st_mtime_ns
    assert sync(store=store) == 0
    assert target.stat().st_mtime_ns == mtime


def test_check_passes_after_sync_and_fails_after_a_hand_edit(tmp_path: Path) -> None:
    repo, target = overlay(tmp_path)
    store = FsOverlay(repo, target)
    assert sync(check=True, store=store) == 1
    sync(store=store)
    assert sync(check=True, store=store) == 0
    target.write_text(target.read_text(encoding="utf-8") + "\n[extra]\nx = 1\n", encoding="utf-8")
    assert sync(check=True, store=store) == 1


def test_an_undeclared_override_is_refused_and_nothing_is_written(tmp_path: Path) -> None:
    repo, target = overlay(tmp_path, '[bus]\nurl = "x"\n')
    assert sync(store=FsOverlay(repo, target)) == 4
    assert not target.exists()


def test_sync_outside_an_overlay_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert sync() == 5


def test_a_guarantee_in_the_overlay_file_is_read(tmp_path: Path) -> None:
    repo, target = overlay(tmp_path, '[team]\nsize = 3\n[guarantees]\n"team.size" = "charter"\n')
    assert sync(store=FsOverlay(repo, target)) == 0
    assert tomllib.loads(target.read_text(encoding="utf-8")) == {"team": {"size": 3}}
