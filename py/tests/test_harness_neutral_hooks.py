"""Deterministic tests for harness-neutral lefthook bridge and regression guards."""

from __future__ import annotations

import ast
import io
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from tau.adapters.harness import get_harness
from tau.app.harness_hook import run as run_hook
from tau.contracts.process import Exit, Running
from tau.entrypoints.cli import main as cli_main

REPO_ROOT = Path(__file__).resolve().parents[2]
HARNESS_NAMES = ("antigravity", "claude", "codex")


class _FakeProcess:
    def __init__(self, status: int, *, stdout: str = "", stderr: str = "") -> None:
        self._status = status
        self._stdout = stdout.encode()
        self._stderr = stderr.encode()
        self.calls: list[tuple[tuple[str, ...], bytes]] = []

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        stdin: bytes = b"",
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> Exit:
        del cwd, env, timeout
        self.calls.append((tuple(argv), stdin))
        return Exit(argv=tuple(argv), status=self._status, stdout=self._stdout, stderr=self._stderr)

    def tee(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
    ) -> Exit:
        return self.run(argv, cwd=cwd, env=env)

    def start(self, argv: Sequence[str]) -> Running:
        raise NotImplementedError


@pytest.mark.parametrize(
    ("harness_kind", "raw_event", "canonical_event"),
    [
        ("antigravity", "PreToolUse", "pre-tool-use"),
        ("antigravity", "SessionStart", "session-start"),
        ("antigravity", "pre-tool-use", "pre-tool-use"),
        ("codex", "PreToolUse", "pre-tool-use"),
        ("codex", "SessionStart", "session-start"),
        ("codex", "pre_tool_use", "pre-tool-use"),
        ("claude", "PreToolUse", "pre-tool-use"),
        ("claude", "SessionStart", "session-start"),
        ("claude", "pre-tool-use", "pre-tool-use"),
    ],
)
def test_harness_event_normalization_and_event_named_invocation(
    harness_kind: str,
    raw_event: str,
    canonical_event: str,
) -> None:
    harness = get_harness(harness_kind)
    assert harness.normalize_hook_event(raw_event) == canonical_event

    proc = _FakeProcess(0, stdout='{"ok": true}')
    result = run_hook(raw_event, b"{}", harness=harness, process=proc)
    assert result.exit_code == 0
    assert result.stdout == '{"ok": true}'
    assert proc.calls == [(("lefthook", "run", canonical_event), b"{}")]


@pytest.mark.parametrize(
    ("harness_kind", "expected_block_exit"),
    [
        ("antigravity", 1),
        ("codex", 1),
        ("claude", 2),
    ],
)
def test_harness_specific_block_exit_code(harness_kind: str, expected_block_exit: int) -> None:
    harness = get_harness(harness_kind)
    proc = _FakeProcess(1, stderr="blocked by gate")
    result = run_hook("PreToolUse", b"{}", harness=harness, process=proc)
    assert result.exit_code == expected_block_exit
    assert result.stdout == ""
    assert "blocked by gate" in result.stderr
    assert proc.calls[0][0] == ("lefthook", "run", "pre-tool-use")


@pytest.mark.parametrize("harness_kind", HARNESS_NAMES)
def test_harness_fail_open_when_hook_missing(harness_kind: str) -> None:
    harness = get_harness(harness_kind)
    proc = _FakeProcess(1, stderr="Error: hook pre-tool-use doesn't exist in the config")
    result = run_hook("PreToolUse", b"{}", harness=harness, process=proc)
    assert result.exit_code == 0
    assert result.stdout == ""
    assert "doesn't exist in the config" in result.stderr


def test_get_harness_rejects_unknown_name() -> None:
    with pytest.raises(ValueError, match="unknown-harness"):
        get_harness("unknown-harness")


def test_cli_requires_harness_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli_main(["harness-hook", "run", "pre-tool-use"])
    assert exc_info.value.code == 2
    assert "--harness" in capsys.readouterr().err


def test_cli_rejects_unknown_harness(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"{}")))
    with pytest.raises(SystemExit) as exc_info:
        cli_main(["harness-hook", "run", "pre-tool-use", "--harness", "unknown-harness"])
    assert exc_info.value.code == 2
    assert "unknown-harness" in capsys.readouterr().err


def test_lefthook_configs_have_no_harness_named_groups() -> None:
    top_level_key = re.compile(r"^([A-Za-z0-9_-]+):\s*$")
    for name in ("lefthook-tau.yml", "lefthook.yml"):
        path = REPO_ROOT / name
        if not path.exists():
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            match = top_level_key.match(line)
            if match is None:
                continue
            group = match.group(1).lower()
            for harness_name in HARNESS_NAMES:
                assert harness_name not in group, (
                    f"{name}:{lineno} defines harness-named group {group!r}"
                )


def test_domain_hook_module_is_harness_neutral() -> None:
    hook_path = REPO_ROOT / "py" / "tau" / "domain" / "hook.py"
    source = hook_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(hook_path))

    for harness_name in HARNESS_NAMES:
        assert harness_name not in source.lower(), (
            f"py/tau/domain/hook.py references harness {harness_name!r}"
        )

    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.append(node.name)
        elif isinstance(node, ast.Name):
            names.append(node.id)
        elif isinstance(node, ast.arg):
            names.append(node.arg)
        for symbol in names:
            lowered = symbol.lower()
            for harness_name in HARNESS_NAMES:
                assert harness_name not in lowered, (
                    f"py/tau/domain/hook.py defines harness-specific symbol {symbol!r}"
                )
            assert symbol not in {"DEFAULT_HARNESS", "CLAUDE_BLOCK_EXIT"}
