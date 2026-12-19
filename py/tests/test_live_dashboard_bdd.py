"""Stage 4 executable BDD contract verification for docs/specs/live-dashboard.feature (#543)."""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FEATURE_FILE = ROOT / "docs" / "specs" / "live-dashboard.feature"
SCHEMA_FILE = ROOT / "schemas" / "dashboard.cue"
MATURITY_FILE = ROOT / "docs" / "maturity" / "live-dashboard.cue"

CANONICAL_COMPONENTS = (
    "dashboard_schemas",
    "resolver_graph",
    "deck_validator",
    "generic_resolvers",
    "deck_channels",
    "attention_budget",
    "liveview_ui",
    "thin_cli",
)


def test_live_dashboard_feature_file_exists_and_has_scenarios() -> None:
    text = FEATURE_FILE.read_text(encoding="utf-8")
    assert "Feature: Live Dashboard and Attention Deck" in text
    assert text.count("Scenario:") >= 15


def test_dashboard_cue_schema_is_valid() -> None:
    assert SCHEMA_FILE.exists()
    res = subprocess.run(
        ["cue", "vet", "./schemas/"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr


def test_maturity_manifest_registers_all_eight_components() -> None:
    text = MATURITY_FILE.read_text(encoding="utf-8")
    for comp in CANONICAL_COMPONENTS:
        assert f'id:             "{comp}"' in text or f'id: "{comp}"' in text


def test_hexagonal_ex_modules_and_tests_exist() -> None:
    expected = [
        ROOT / "ex/lib/tau/contracts/dashboard.ex",
        ROOT / "ex/lib/tau/domain/dashboard.ex",
        ROOT / "ex/lib/tau/app/dashboard.ex",
        ROOT / "ex/lib/tau/adapters/dashboard/ledger_jsonl.ex",
        ROOT / "ex/lib/tau/adapters/dashboard/view_fs.ex",
        ROOT / "ex/lib/tau/adapters/dashboard/generic_forge.ex",
        ROOT / "ex/lib/tau/composition/dashboard.ex",
        ROOT / "ex/lib/tau/entrypoints/dashboard_web/endpoint.ex",
        ROOT / "ex/lib/tau/entrypoints/dashboard_web/router.ex",
        ROOT / "ex/lib/tau/entrypoints/dashboard_web/api_controller.ex",
        ROOT / "ex/lib/tau/entrypoints/dashboard_web/dashboard_live.ex",
        ROOT / "ex/test/tau/domain/dashboard_test.exs",
        ROOT / "ex/test/tau/app/dashboard_test.exs",
        ROOT / "ex/test/tau/adapters/dashboard_test.exs",
        ROOT / "ex/test/tau/entrypoints/dashboard_web_test.exs",
    ]
    for path in expected:
        assert path.exists(), f"Missing expected artifact: {path}"
