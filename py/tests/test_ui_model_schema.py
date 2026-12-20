from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, cast

import pytest

from tau_dev.design_tokens import load_design_tokens, render_tokens_css
from tau_dev.design_tokens import main as design_tokens_main

REPO_ROOT = Path(__file__).resolve().parents[2]


def _export_cue(expr: str) -> dict[str, Any]:
    result = subprocess.run(
        ["cue", "export", "./schemas", "-e", expr, "--out", "json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    data: object = json.loads(result.stdout)
    assert isinstance(data, dict)
    return cast(dict[str, Any], data)


def _vet_candidate(tmp_path: Path, cue_snippet: str) -> subprocess.CompletedProcess[str]:
    candidate = tmp_path / "candidate.cue"
    candidate.write_text(f"package schemas\n\n{cue_snippet}\n", encoding="utf-8")
    schema_files = [
        str(REPO_ROOT / "schemas" / name)
        for name in (
            "vocabulary.cue",
            "architecture.cue",
            "models.cue",
            "design_tokens.cue",
            "ui.cue",
        )
    ]
    return subprocess.run(
        ["cue", "vet", "-c", *schema_files, str(candidate)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_cue_vet_schemas_passes() -> None:
    result = subprocess.run(
        ["cue", "vet", "./schemas"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"cue vet ./schemas failed:\n{result.stderr}"


def test_design_tokens_export_hides_primitives_and_renders_css(tmp_path: Path) -> None:
    tokens = load_design_tokens(REPO_ROOT)
    assert "_primitives" not in tokens
    assert "semantic" in tokens
    assert tokens["layout_primitives"]["max_nesting_depth"] == 3

    css = render_tokens_css(tokens)
    assert ":root {" in css
    assert "--space-inline:" in css
    assert "--space-card-pad:" in css
    assert "--surface-canvas:" in css
    assert "--status-pass:" in css
    assert "--status-fail:" in css
    assert "--status-abstain:" in css
    assert "--status-info:" in css
    assert "_primitives" not in css
    assert "neutral" not in css

    # Deterministic output and --check CLI round-trip
    assert css == render_tokens_css(tokens)
    out_css = tmp_path / "tokens.css"
    assert design_tokens_main(["--output", str(out_css)]) == 0
    assert design_tokens_main(["--check", "--output", str(out_css)]) == 0
    out_css.write_text("stale\n", encoding="utf-8")
    assert design_tokens_main(["--check", "--output", str(out_css)]) == 1


def test_render_tokens_css_rejects_non_mapping_group() -> None:
    with pytest.raises(ValueError, match="Expected mapping for semantic token group 'space'"):
        render_tokens_css({"semantic": {"space": "not-a-mapping"}})


def test_render_tokens_css_rejects_non_string_leaf_value() -> None:
    with pytest.raises(ValueError, match=r"Expected string for semantic token space\.'inline'"):
        render_tokens_css({"semantic": {"space": {"inline": 42}}})


def test_generated_tokens_css_in_sync_with_schema() -> None:
    tokens_css = REPO_ROOT / "ex" / "priv" / "static" / "tokens.css"
    assert tokens_css.is_file(), f"Missing generated tokens CSS at {tokens_css}"
    assert design_tokens_main(["--check", str(tokens_css)]) == 0


def test_ui_model_exports_apps_routes_and_nav_tables() -> None:
    ui = _export_cue("ui")
    assert set(ui["apps"]) == {
        "pr_provenance",
        "assurance_telemetry",
        "deck_triage",
        "journal",
        "model_room",
    }
    assert set(ui["layout_patterns"]) == {"index_detail", "timeline_inspector", "triage_queue"}

    routes = {view_id: view["route"] for view_id, view in ui["views"].items()}
    assert len(routes) == len(set(routes.values())), "View routes must be unique"
    assert all(route.startswith("/") for route in routes.values())

    nav_by_app: dict[str, list[str]] = {app_id: [] for app_id in ui["apps"]}
    for view_id, view in ui["views"].items():
        nav_by_app[view["app"]].append(view_id)
    for app_id, app_views in nav_by_app.items():
        assert app_views, f"App {app_id!r} must have at least one view"


@pytest.mark.parametrize(
    ("case_id", "snippet", "expected_error"),
    [
        (
            "nonexistent_object_attribute",
            """
            bad_view: #View & {
                app: "pr_provenance"
                route: "/pr-provenance/bad"
                layout_pattern: "index_detail"
                object: "PullRequest"
                slot_bindings: {
                    heading: "does_not_exist_on_pull_request"
                    summary: "merge_state"
                }
                affordances: []
            }
            """,
            "slot_bindings.heading",
        ),
        (
            "missing_required_slot",
            """
            bad_view: #View & {
                app: "pr_provenance"
                route: "/pr-provenance/missing-slot"
                layout_pattern: "index_detail"
                object: "PullRequest"
                slot_bindings: {}
                affordances: []
            }
            """,
            ("missing required field", "heading", "summary"),
        ),
        (
            "invalid_relation_target",
            """
            bad_object: #UiObject & {
                description: "Object with broken relation"
                attributes: {id: "string"}
                relations: {broken: "NonExistentObject"}
            }
            """,
            "relations.broken",
        ),
        (
            "unknown_slot_key",
            """
            bad_view: #View & {
                app: "pr_provenance"
                route: "/pr-provenance/unknown-slot"
                layout_pattern: "index_detail"
                object: "PullRequest"
                slot_bindings: {
                    heading: "title"
                    summary: "merge_state"
                    nonexistent_slot: "branch"
                }
                affordances: []
            }
            """,
            "nonexistent_slot",
        ),
        (
            "invalid_route_prefix",
            """
            bad_view: #View & {
                app: "pr_provenance"
                route: "/wrong-prefix/view"
                layout_pattern: "index_detail"
                object: "PullRequest"
                slot_bindings: {
                    heading: "title"
                    summary: "merge_state"
                }
                affordances: []
            }
            """,
            "bad_view.route",
        ),
        (
            "sibling_route_prefix_collision",
            """
            bad_view: #View & {
                app: "deck_triage"
                route: "/deckard"
                layout_pattern: "triage_queue"
                object: "DeckCard"
                slot_bindings: {
                    heading: "prompt"
                    priority: "priority"
                }
                affordances: []
            }
            """,
            "bad_view.route",
        ),
        (
            "nonexistent_concept_action",
            """
            bad_affordance: #Affordance & {
                label: "Broken Action"
                concept: "deck_dispatch"
                action: "not_a_real_action"
            }
            """,
            "bad_affordance.action",
        ),
        (
            "unregistered_model_id",
            """
            bad_concept: #Concept & {
                purpose: "Test invalid model binding"
                state: ["x"]
                actions: {do_thing: "Do a thing"}
                model_id: "9999-unregistered"
            }
            """,
            "bad_concept.model_id",
        ),
        (
            "max_nesting_depth_exceeds_policy",
            """
            bad_tokens: #DesignTokens & {
                layout_primitives: {
                    allowed: ["stack"]
                    max_nesting_depth: 5
                }
            }
            """,
            ("max_nesting_depth", "<=4"),
        ),
    ],
)
def test_cue_vet_rejects_invalid_ui_and_token_entries(
    tmp_path: Path, case_id: str, snippet: str, expected_error: str | tuple[str, ...]
) -> None:
    result = _vet_candidate(tmp_path, snippet)
    assert result.returncode != 0, f"cue vet unexpectedly accepted invalid case {case_id!r}"
    expected_substrings = (expected_error,) if isinstance(expected_error, str) else expected_error
    for substring in expected_substrings:
        assert substring in result.stderr, (
            f"Expected {substring!r} in stderr for {case_id!r}, got:\n{result.stderr}"
        )
