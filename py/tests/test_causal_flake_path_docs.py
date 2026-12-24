"""Docs tests pinning the causal-code-path-before-flake-fix rule (#720)."""

from __future__ import annotations

import re
from pathlib import Path

from tau.domain.pr_gate import FLAKE_FIX_PROOF_TEMPLATE

REPO_ROOT = Path(__file__).resolve().parents[2]
GUIDE_PATH = REPO_ROOT / "docs" / "guides" / "pr-review.md"


def _causal_flake_section() -> str:
    text = GUIDE_PATH.read_text(encoding="utf-8")
    match = re.search(
        r"^## Causal Code Path Before Flake Fix\s*\n(.*?)(?=^## |\Z)",
        text,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert match is not None, (
        "Expected `## Causal Code Path Before Flake Fix` section in docs/guides/pr-review.md"
    )
    return match.group(1)


def test_pr_review_requires_naming_causal_code_path_before_first_flake_fix() -> None:
    section = _causal_flake_section().lower()
    assert "before writing the first flake fix" in section
    assert "causal code path" in section
    assert "file" in section and "symbol" in section and "interleaving" in section
    assert "why it races" in section


def test_pr_review_forbids_speculative_fixes_and_requires_deterministic_repro() -> None:
    section = _causal_flake_section().lower()
    assert "retries" in section
    assert "sleeps" in section
    assert "repeat-run" in section
    assert "forced-interleaving" in section
    assert "request_changes" in section and "blocker" in section


def test_pr_review_aligns_with_flake_fix_proof_template() -> None:
    section = _causal_flake_section()
    assert "FLAKE_FIX_PROOF_TEMPLATE" in section
    template = FLAKE_FIX_PROOF_TEMPLATE.lower()
    assert "classify the race" in template
    assert "name the causal code path" in template
    assert "force the interleaving" in template
    assert "run once" in template
