"""CI doc-tests for README.md: generated section freshness and executable CLI examples."""

from __future__ import annotations

import re
import shlex
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from tau.app import docs as docs_app
from tau.domain.docs import (
    README_CLI_MARKER,
    README_DOCS_MARKER,
    GovernedDoc,
    check_generated_section,
    render_readme_cli_section,
    render_readme_docs_section,
    update_generated_section,
)
from tau.entrypoints.cli import cli_command_summary

REPO_ROOT = Path(__file__).resolve().parents[2]
README_PATH = REPO_ROOT / "README.md"
_DOCTEST_BLOCK_RE = re.compile(r"```sh doctest\n(.*?)\n```", re.DOTALL)


def _extract_doctest_commands(markdown: str) -> list[str]:
    commands: list[str] = []
    for block in _DOCTEST_BLOCK_RE.findall(markdown):
        for raw_line in block.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            commands.append(line)
    return commands


def test_update_and_check_generated_section_round_trip() -> None:
    template = (
        "Intro\n\n"
        f"<!-- BEGIN GENERATED: {README_CLI_MARKER} -->\n"
        "stale\n"
        f"<!-- END GENERATED: {README_CLI_MARKER} -->\n"
    )
    body = render_readme_cli_section([("z", "Last cmd"), ("a", "First   cmd")])
    updated = update_generated_section(template, README_CLI_MARKER, body)
    assert "| `tau a` | First cmd |" in updated
    assert updated.index("`tau a`") < updated.index("`tau z`")
    assert check_generated_section(updated, README_CLI_MARKER, body)
    assert not check_generated_section(template, README_CLI_MARKER, body)


def test_update_generated_section_rejects_missing_markers() -> None:
    with pytest.raises(ValueError, match="missing marker"):
        update_generated_section("no markers here", README_CLI_MARKER, "body")
    only_begin = f"<!-- BEGIN GENERATED: {README_CLI_MARKER} -->\n"
    with pytest.raises(ValueError, match="missing marker"):
        update_generated_section(only_begin, README_CLI_MARKER, "body")
    assert not check_generated_section("no markers", README_CLI_MARKER, "body")


def test_render_readme_docs_section_skips_shelved_and_empty_groups() -> None:
    docs = [
        GovernedDoc(
            id="tep-10",
            kind="tep",
            status="active",
            title="Ten TEP",
            path="docs/teps/10.md",
        ),
        GovernedDoc(
            id="tep-2",
            kind="tep",
            status="active",
            title="Two TEP",
            path="docs/teps/2.md",
        ),
        GovernedDoc(
            id="tep-346",
            kind="tep",
            status="active",
            title="Three Four Six TEP",
            path="docs/teps/346.md",
        ),
        GovernedDoc(
            id="tep-1",
            kind="tep",
            status="active",
            title="Active TEP",
            path="docs/teps/1.md",
        ),
        GovernedDoc(
            id="tep-6",
            kind="tep",
            status="shelved",
            title="Shelved TEP",
            path="docs/teps/6.md",
        ),
    ]
    rendered = render_readme_docs_section(docs)
    assert "### TEPs" in rendered
    assert "Active TEP" in rendered
    assert "Shelved TEP" not in rendered
    assert "### Guides" not in rendered
    assert (
        rendered.index("`tep-1`")
        < rendered.index("`tep-2`")
        < rendered.index("`tep-10`")
        < rendered.index("`tep-346`")
    )


def test_readme_generated_sections_are_fresh() -> None:
    text = README_PATH.read_text(encoding="utf-8")
    assert f"<!-- BEGIN GENERATED: {README_CLI_MARKER} -->" in text
    assert f"<!-- BEGIN GENERATED: {README_DOCS_MARKER} -->" in text
    result = docs_app.check(REPO_ROOT, cli_commands=cli_command_summary())
    assert result.ok, (
        f"README/docs check failed: errors={result.errors}, "
        f"stale={result.stale}, glossary={result.glossary_errors}, "
        f"readme={result.readme_errors}"
    )


def test_readme_doctest_commands_succeed() -> None:
    commands = _extract_doctest_commands(README_PATH.read_text(encoding="utf-8"))
    assert commands, "README.md must contain at least one ```sh doctest block"

    def run_cmd(cmd: str) -> tuple[str, subprocess.CompletedProcess[str]]:
        return cmd, subprocess.run(
            shlex.split(cmd),
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    with ThreadPoolExecutor(max_workers=len(commands)) as pool:
        results = list(pool.map(run_cmd, commands))
    for cmd, proc in results:
        assert proc.returncode == 0, (
            f"README doctest failed: `{cmd}` (exit {proc.returncode})\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        )
