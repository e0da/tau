"""Docs tests pinning the maintainer definition of a miss."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
GUIDE_PATH = REPO_ROOT / "docs" / "guides" / "git-and-github.md"


def _issue_filing_section() -> str:
    text = GUIDE_PATH.read_text(encoding="utf-8")
    match = re.search(
        r"^## Issue filing\s*\n(.*?)(?=^## |\Z)",
        text,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert match is not None, "Expected `## Issue filing` section in docs/guides/git-and-github.md"
    return match.group(1)


def test_miss_definition_covers_mistakes_and_missing_capabilities() -> None:
    section = _issue_filing_section().lower()
    assert "gap between what should have happened and what did" in section
    assert "mistake" in section
    assert "missing capability" in section or "missing capabilities" in section
    assert "capability" in section and "did not exist" in section


def test_miss_definition_requires_filing_when_noticed() -> None:
    section = _issue_filing_section().lower()
    assert "when noticed" in section


def test_miss_definition_requires_owning_layer_attribution_and_cross_linking() -> None:
    section = _issue_filing_section().lower()
    assert "owning layer" in section
    assert "generic mechanism" in section and "base repo" in section
    assert "overlay" in section and "config or data" in section
    assert "cross-linked" in section or "cross-link" in section
