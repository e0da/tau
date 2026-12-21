"""Unit tests for `tau.domain.cue_errors` and `build_model_slice` (#680)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tau.composition import system_model as build_system_model
from tau.domain.cue_errors import format_cue_error
from tau.domain.system_model import build_model_slice
from tau.entrypoints.cli import build_parser, main

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_format_cue_error_empty_input() -> None:
    assert "empty stderr" in format_cue_error("   \n")


def test_format_cue_error_compresses_real_cue_disjunction_stderr(tmp_path: Path) -> None:
    bad_cue = tmp_path / "bad.cue"
    bad_cue.write_text(
        'package t\n#S: { kind: "a" | "b" | "c" | "d" | "e" }\ns: #S & { kind: "z" }\n',
        encoding="utf-8",
    )
    proc = subprocess.run(
        ["cue", "vet", "-c", str(bad_cue)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    formatted = format_cue_error(proc.stderr, max_lines=6)
    lines = formatted.splitlines()
    assert len(lines) == 3
    assert lines[0].startswith("Failed: s.kind: 5 errors in empty disjunction:")
    assert "bad.cue:" in lines[1]
    assert "+5 more allowed values" in lines[2]


def test_format_cue_error_simple_multiple_conflicts() -> None:
    raw = (
        "assurance.mode: conflicting values\n"
        "assurance.graduation: incomplete value\n"
        "    ./schemas/assurance.cue:60:2\n"
    )
    formatted = format_cue_error(raw, max_lines=4)
    lines = formatted.splitlines()
    assert len(lines) == 4
    assert "Failed: assurance.mode: conflicting values" in formatted
    assert "also: assurance.graduation: incomplete value" in formatted
    assert "Rule:   ./schemas/assurance.cue:60:2" in formatted
    assert "cue vet -c ./schemas" in formatted


def test_build_model_slice_by_path_and_id_and_budget() -> None:
    model = build_system_model().load_model()

    by_path = build_model_slice(model, "ex/lib/tau/adapters/github_app/vault.ex", token_budget=2000)
    assert "store.github_app_vault" in by_path["included_ids"]
    assert "backing.host_vault" in by_path["included_ids"]
    assert by_path["estimated_tokens"] <= 2000
    assert by_path["truncated"] is False

    by_id = build_model_slice(model, "principal.integrator_app", token_budget=2000)
    assert "principal.integrator_app" in by_id["included_ids"]
    assert "boundary.primary" in by_id["included_ids"]
    assert "repo_binding.primary_managed" in by_id["included_ids"]

    by_boundary = build_model_slice(model, "boundary.primary", token_budget=2000)
    assert "repo_binding.primary_managed" in by_boundary["included_ids"]

    by_binding = build_model_slice(model, "repo_binding.primary_managed", token_budget=2000)
    assert "repo_binding.primary_managed" in by_binding["included_ids"]
    assert "principal.human_sovereign" in by_binding["included_ids"]

    tight = build_model_slice(model, "store.github_app_vault", token_budget=10)
    assert tight["truncated"] is True
    assert len(tight["included_ids"]) == 1


def test_build_model_slice_edge_cases() -> None:
    model = build_system_model().load_model()

    with pytest.raises(ValueError, match="budget must be positive"):
        build_model_slice(model, "store.github_app_vault", token_budget=0)

    with pytest.raises(ValueError, match="budget must be positive"):
        build_model_slice(model, "store.github_app_vault", token_budget=-5)

    for empty_target in ("", ".", "./", "   "):
        empty_slice = build_model_slice(model, empty_target, token_budget=500)
        assert empty_slice["included_ids"] == []
        assert empty_slice["elements"] == {}
        assert empty_slice["truncated"] is False

    unknown = build_model_slice(model, "nonexistent.spine.id", token_budget=500)
    assert unknown["included_ids"] == []
    assert unknown["elements"] == {}


def test_cli_model_get_slice_and_invalid_budget(capsys: pytest.CaptureFixture[str]) -> None:
    args = build_parser().parse_args(
        ["model", "get", "--slice", "principal.integrator_app", "--budget", "2000"]
    )
    assert args.slice_target == "principal.integrator_app"
    assert args.budget == 2000

    with pytest.raises(SystemExit) as exc_ok:
        main(["model", "get", "--slice", "principal.integrator_app", "--budget", "2000"])
    assert exc_ok.value.code == 0
    payload = json.loads(capsys.readouterr().out)
    assert "principal.integrator_app" in payload["included_ids"]

    with pytest.raises(SystemExit) as exc_bad:
        main(["model", "get", "--slice", "principal.integrator_app", "--budget", "0"])
    assert exc_bad.value.code == 2
    assert "budget must be positive" in capsys.readouterr().err


def test_format_cue_error_handles_comma_formatted_line_numbers() -> None:
    """cue v0.18.0 formats line numbers >= 1,000 with thousands commas."""
    raw = """system_model.stores.store.x.hosted_by: 2 errors in empty disjunction:
system_model.stores.store.x.hosted_by: conflicting values "backing.bad" and "backing.local_fs":
    ./schemas/system_model.cue:1,045:22
    ./schemas/system_model_defs.cue:146:19
system_model.stores.store.x.hosted_by: conflicting values "backing.bad" and "backing.postgres":
    ./schemas/system_model.cue:1,045:22
    ./schemas/system_model_defs.cue:146:19
"""
    rendered = format_cue_error(raw)
    assert (
        "Failed: system_model.stores.store.x.hosted_by: 2 errors in empty disjunction:" in rendered
    )
    assert "Rule:   ./schemas/system_model.cue:1,045:22" in rendered
    assert "Hint:   (+2 more allowed values;" in rendered
    assert "also:" not in rendered
