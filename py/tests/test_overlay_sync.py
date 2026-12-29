"""`tau overlay sync` generates the user-level config from the chain; `--check` finds drift."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from tau.adapters.config import load_config
from tau.adapters.overlay_fs import FsOverlay
from tau.app.overlay import sync
from tau.contracts.overlay import OverlayConflict
from tau.domain.overlay import GENERATED_HEADER, parse_contribution, render_config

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
    assert "# override: This machine joins the shared hub." in written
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


def test_render_puts_top_level_keys_before_any_table() -> None:
    assert tomllib.loads(render_config({"a.x": 1, "z": 2}, {})) == {"a": {"x": 1}, "z": 2}


def test_render_round_trips_astral_unicode_and_control_characters() -> None:
    value = "😀 line1\nline2\\path \x7f \x1b"
    assert tomllib.loads(render_config({"bus.url": value}, {}))["bus"]["url"] == value


def test_unquoted_dotted_keys_in_declarations_are_flattened() -> None:
    table = tomllib.loads(
        '[bus]\nurl = "x"\n[overrides]\nbus.url = "why"\n[guarantees]\nbus.url = "g"\n'
    )
    contribution = parse_contribution("ov", table)
    assert contribution.overrides == {"bus.url": "why"}
    assert contribution.guarantees == {"bus.url": "g"}


def test_a_declaration_that_is_not_a_reason_is_refused() -> None:
    with pytest.raises(OverlayConflict, match="reason"):
        parse_contribution("ov", tomllib.loads('[overrides]\n"bus.url" = 3\n'))
    with pytest.raises(OverlayConflict, match="table"):
        parse_contribution("ov", {"overrides": "bus.url"})


def test_sync_check_writes_drift_error_to_stderr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, target = overlay(tmp_path)
    store = FsOverlay(repo, target)
    assert sync(check=True, store=store) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "generated config differs" in captured.err


def test_a_host_override_with_a_reason_is_kept_and_check_accepts_it(tmp_path: Path) -> None:
    repo, target = overlay(tmp_path)
    host = target.with_name("host.toml")
    host.parent.mkdir(parents=True)
    host.write_text(
        '[bus]\nurl = "nats://localhost:4222"\n'
        '[overrides]\n"bus.url" = "This host runs its own hub."\n',
        encoding="utf-8",
    )
    store = FsOverlay(repo, target)
    assert sync(store=store) == 0
    written = target.read_text(encoding="utf-8")
    assert tomllib.loads(written)["bus"] == {"url": "nats://localhost:4222"}
    assert "This host runs its own hub." in written
    assert sync(check=True, store=store) == 0


def test_a_host_value_without_a_declared_override_is_refused(tmp_path: Path) -> None:
    repo, target = overlay(tmp_path)
    host = target.with_name("host.toml")
    host.parent.mkdir(parents=True)
    host.write_text('[bus]\nurl = "nats://localhost:4222"\n', encoding="utf-8")
    assert sync(store=FsOverlay(repo, target)) == 4
    assert not target.exists()


def test_the_host_layer_may_not_override_a_guarantee(tmp_path: Path) -> None:
    repo, target = overlay(tmp_path, '[team]\nsize = 3\n[guarantees]\n"team.size" = "charter"\n')
    host = target.with_name("host.toml")
    host.parent.mkdir(parents=True)
    host.write_text(
        '[team]\nsize = 9\n[overrides]\n"team.size" = "bigger here"\n', encoding="utf-8"
    )
    assert sync(store=FsOverlay(repo, target)) == 4
    assert not target.exists()


def test_validate_judges_the_chain_without_this_host(tmp_path: Path) -> None:
    repo, target = overlay(tmp_path)
    host = target.with_name("host.toml")
    host.parent.mkdir(parents=True)
    host.write_text('[bus]\nurl = "x"\n', encoding="utf-8")
    assert sync(validate=True, store=FsOverlay(repo, target)) == 0


def test_overlay_sync_leaves_local_toml_untouched_and_load_config_merges_broker_credentials(
    tmp_path: Path,
) -> None:
    repo, target = overlay(
        tmp_path,
        '[pr]\nreview_principal = "principal.custom_review"\n'
        '[overrides]\n"pr.review_principal" = "Use the review app."\n',
    )
    local_file = target.with_name("local.toml")
    local_file.parent.mkdir(parents=True)
    local_content = (
        '[broker]\nurl = "https://broker.example"\n'
        'bearer_token = "host-tok"\n'
        'review_bearer_token = "host-rev"\n'
    )
    local_file.write_text(local_content, encoding="utf-8")

    store = FsOverlay(repo, target)
    assert sync(store=store) == 0
    assert sync(check=True, store=store) == 0
    assert local_file.read_text(encoding="utf-8") == local_content

    cfg = load_config(config_file=target)
    assert cfg.get("pr.review_principal") == "principal.custom_review"
    assert cfg.get("broker.url") == "https://broker.example"
    assert cfg.get("broker.bearer_token") == "host-tok"
    assert cfg.get("broker.review_bearer_token") == "host-rev"
