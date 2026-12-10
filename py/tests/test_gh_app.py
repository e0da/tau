from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tau.adapters.config import reload_config
from tau.adapters.gh_app import app_token


def _token_argv(tmp_path: Path, command: str) -> list[list[str]]:
    toml_file = tmp_path / "config.toml"
    toml_file.write_text(f"[pr]\nreview_token_command = {command!r}\n", encoding="utf-8")
    calls: list[list[str]] = []

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout="tok\n", stderr="")

    reload_config(config_file=toml_file)
    try:
        app_token(run)
    finally:
        reload_config()
    return calls


@pytest.mark.parametrize(
    ("command", "argv"),
    [
        ("./mint-token", ["./mint-token"]),
        ("mint --url https://example.com/token", ["mint", "--url", "https://example.com/token"]),
        ("ssh host ~/bin/token", ["ssh", "host", "~/bin/token"]),
    ],
)
def test_the_token_command_runs_its_arguments_verbatim(
    tmp_path: Path, command: str, argv: list[str]
) -> None:
    assert _token_argv(tmp_path, command) == [argv]


def test_a_home_relative_program_expands_to_the_local_home(tmp_path: Path) -> None:
    assert _token_argv(tmp_path, "~/bin/token --app review") == [
        [str(Path.home() / "bin/token"), "--app", "review"]
    ]


def test_a_whitespace_only_command_runs_nothing(tmp_path: Path) -> None:
    assert _token_argv(tmp_path, "   ") == []
