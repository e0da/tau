"""Conformance tests for the generic anti-'smallest v0' holistic design-eval fixture."""

from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE = REPO_ROOT / "schemas" / "conformance" / "design_eval_anti_smallest_v0.json"


def test_anti_smallest_v0_design_eval_fixture_structure() -> None:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert data["schema_version"] == 1
    assert data["id"] == "design-eval-anti-smallest-v0"
    assert data["principle"] == "Holistic Target Design, Small Stacked Diffs"

    cases = data["cases"]
    assert len(cases) >= 4
    expected_verdicts = {case["expected"] for case in cases}
    assert expected_verdicts == {"pass", "fail"}
    assert len({case["id"] for case in cases}) == len(cases)
    for case in cases:
        assert case["proposal"].strip()
        assert case["rationale"].strip()
