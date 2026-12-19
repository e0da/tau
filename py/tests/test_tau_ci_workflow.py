"""The reusable CI runs each project's pinned tools, never a floating `@latest` override."""

import re
from pathlib import Path

_WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "tau-ci.yml"


def test_reusable_ci_never_overrides_a_projects_tool_pin_with_latest() -> None:
    # A project pins its tools in mise.toml (and uv in pyproject's required-version). `mise exec
    # tool@latest` skips that pin, so a new release broke every pinned project's CI (uv 0.14.0,
    # 2026-12-18). Pin a tool with an exact version here only when no project pins it.
    text = _WORKFLOW.read_text(encoding="utf-8")
    assert re.findall(r"mise exec [\w.-]+@latest", text) == []
