"""Docs tests pinning the spike-trunk / thicken-peel / tail-pressure operating model."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
GUIDE_PATH = REPO_ROOT / "docs" / "guides" / "stacks.md"


def _section(heading: str) -> str:
    text = GUIDE_PATH.read_text(encoding="utf-8")
    pattern = rf"^## {re.escape(heading)}\s*\n(.*?)(?=^## |\Z)"
    match = re.search(pattern, text, flags=re.MULTILINE | re.DOTALL)
    assert match is not None, f"Expected `## {heading}` section in docs/guides/stacks.md"
    return match.group(1)


def test_operating_model_encodes_spike_trunk_and_peel_driven_tracking() -> None:
    section = _section("Operating Model").lower()
    assert "feature flag" in section
    assert "roi" in section
    assert "no up-front ticket grooming" in section
    assert "peeling drives issue tracking" in section
    assert "remaining-balance" in section
    assert "as a <who>, i can <what>, so that <why>." in section
    assert "retrospectively" in section
    assert "supersedes" in section


def test_continuous_loop_and_prioritization_axes() -> None:
    section = _section("Continuous Loop & Prioritization").lower()
    assert "can we peel anything?" in section
    assert "what should we thicken?" in section
    assert "where in the tail stack does this go?" in section
    assert "risk \u00d7 blast-radius" in section
    assert "unlock cone" in section


def test_tail_pressure_band_and_pinned_drafts() -> None:
    section = _section("Tail-Pressure Band & Pinned Drafts")
    lower = section.lower()
    assert "2\u20136" in section
    assert "**5**" in section
    assert "< 2" in section
    assert "> 6" in section
    assert "review slack" in lower
    assert "Pinned draft: <reason>" in section
    assert "above the tail pressure zone" in lower
    assert "do not count" in lower
    assert "must not repeatedly ask" in lower
    assert "uncapped" in lower
    assert "under-informed stacked work" in lower
    assert "watch reporting" in lower


def test_review_check_distinguishes_gating_from_loop_recommendations() -> None:
    section = _section("Review Check").lower()
    assert "fails review" in section
    assert "legacy granular ticket" in section
    assert "gate to peeling" in section
    assert "passes review" in section
    assert "spike trunk's diff" in section
    assert "tail-pressure band" in section
