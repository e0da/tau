"""Red-Green BDD tests for Walking Skeleton completeness and maturity metadata (#551 Parts 1-3)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tau.composition import actions
from tau.domain.maturity import (
    ComponentEvidence,
    build_report,
    computed_confidence,
    computed_level,
)
from tau.entrypoints.cli import main

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA = REPO_ROOT / "schemas" / "maturity.cue"


def _write_manifest(tmp_path: Path, components: list[dict[str, object]]) -> Path:
    manifest = tmp_path / "manifest.cue"
    payload = {"system": "maturity-and-spine-gate", "components": components}
    manifest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return manifest


def _raw_comp(comp_id: str, node_path: str, **overrides: object) -> dict[str, object]:
    item: dict[str, object] = {
        "id": comp_id,
        "system": "maturity-and-spine-gate",
        "node_path": node_path,
        "has_model": True,
        "has_spec": True,
        "has_tests": False,
        "has_traces": False,
        "mutation_score": 0,
        "ci_green_runs": 0,
        "evidence_fresh": False,
    }
    item.update(overrides)
    return item


def _entry(comp_id: str, **overrides: object) -> ComponentEvidence:
    defaults: dict[str, object] = {
        "id": comp_id,
        "system": "maturity-and-spine-gate",
        "node_path": "py/tau/domain/maturity.py",
        "has_model": False,
        "has_spec": False,
        "has_tests": False,
        "has_traces": False,
        "mutation_score": 0,
        "ci_green_runs": 0,
        "evidence_fresh": False,
    }
    defaults.update(overrides)
    return ComponentEvidence(**defaults)  # type: ignore[arg-type]


def test_computed_level_and_confidence_for_tested_component() -> None:
    entry = _entry(
        "report",
        has_model=True,
        has_spec=True,
        has_tests=True,
        has_traces=False,
        mutation_score=0,
        ci_green_runs=1,
        evidence_fresh=True,
    )
    assert computed_level(entry) == "tested"
    assert computed_confidence(entry) == 65


def test_computed_level_and_confidence_for_proven_component() -> None:
    entry = _entry(
        "gate",
        has_model=True,
        has_spec=True,
        has_tests=True,
        has_traces=True,
        mutation_score=85,
        ci_green_runs=2,
        evidence_fresh=True,
    )
    assert computed_level(entry) == "proven"
    assert computed_confidence(entry) == 100


def test_confidence_monotonicity_when_adding_evidence() -> None:
    stages = [
        _entry("comp"),
        _entry("comp", has_model=True, has_spec=True),
        _entry("comp", has_model=True, has_spec=True, has_tests=True),
        _entry("comp", has_model=True, has_spec=True, has_tests=True, has_traces=True),
        _entry(
            "comp",
            has_model=True,
            has_spec=True,
            has_tests=True,
            has_traces=True,
            mutation_score=50,
        ),
        _entry(
            "comp",
            has_model=True,
            has_spec=True,
            has_tests=True,
            has_traces=True,
            mutation_score=80,
            ci_green_runs=1,
        ),
        _entry(
            "comp",
            has_model=True,
            has_spec=True,
            has_tests=True,
            has_traces=True,
            mutation_score=80,
            ci_green_runs=2,
            evidence_fresh=True,
        ),
    ]
    scores = [computed_confidence(stage) for stage in stages]
    assert scores == [0, 25, 50, 65, 73, 85, 100]
    assert computed_level(stages[0]) == "stub"
    assert computed_level(stages[1]) == "modeled"
    assert computed_level(stages[2]) == "tested"
    assert computed_level(stages[5]) == "proven"


def test_report_sorts_by_lowest_confidence_first() -> None:
    entries = [
        _entry(
            "gate",
            has_model=True,
            has_spec=True,
            has_tests=True,
            has_traces=True,
            mutation_score=85,
            ci_green_runs=2,
            evidence_fresh=True,
        ),
        _entry(
            "report",
            has_model=True,
            has_spec=True,
            has_tests=True,
            ci_green_runs=1,
            evidence_fresh=True,
        ),
        _entry("completeness", has_model=True, has_spec=True),
        _entry("manifest"),
    ]
    report = build_report(entries)
    assert [item.id for item in report] == ["manifest", "completeness", "report", "gate"]
    assert [item.confidence for item in report] == [0, 25, 65, 100]


def test_completeness_passes_when_all_nodes_exist(tmp_path: Path) -> None:
    for name in ("completeness.py", "manifest.py", "report.py", "gate.py"):
        (tmp_path / name).write_text("# stub\n", encoding="utf-8")
    manifest = _write_manifest(
        tmp_path,
        [
            _raw_comp("completeness", "completeness.py"),
            _raw_comp("manifest", "manifest.py"),
            _raw_comp("report", "report.py"),
            _raw_comp("gate", "gate.py"),
        ],
    )
    result = actions.maturity_check(tmp_path, manifest_path=manifest, schema_path=SCHEMA)
    assert result.ok
    assert result.errors == ()
    assert len(result.components) == 4


def test_completeness_fails_when_node_path_missing(tmp_path: Path) -> None:
    for name in ("completeness.py", "manifest.py", "report.py"):
        (tmp_path / name).write_text("# stub\n", encoding="utf-8")
    manifest = _write_manifest(
        tmp_path,
        [
            _raw_comp("completeness", "completeness.py"),
            _raw_comp("manifest", "manifest.py"),
            _raw_comp("report", "report.py"),
            _raw_comp("gate", "gate.py"),
        ],
    )
    result = actions.maturity_check(tmp_path, manifest_path=manifest, schema_path=SCHEMA)
    assert not result.ok
    assert any("gate" in err and "gate.py" in err for err in result.errors)


def test_cue_schema_rejects_hand_entered_level_or_confidence(tmp_path: Path) -> None:
    (tmp_path / "manifest.py").write_text("# stub\n", encoding="utf-8")
    manifest = _write_manifest(
        tmp_path,
        [
            _raw_comp(
                "manifest",
                "manifest.py",
                has_model=False,
                has_spec=False,
                level="proven",
                confidence=100,
            ),
        ],
    )
    result = actions.maturity_check(tmp_path, manifest_path=manifest, schema_path=SCHEMA)
    assert not result.ok
    assert any(
        "level" in err or "confidence" in err or "not allowed" in err for err in result.errors
    )


def test_cli_maturity_report_json_sorts_lowest_confidence_first(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("completeness.py", "manifest.py", "report.py", "gate.py"):
        (tmp_path / name).write_text("# stub\n", encoding="utf-8")
    manifest = _write_manifest(
        tmp_path,
        [
            _raw_comp(
                "gate",
                "gate.py",
                has_tests=True,
                has_traces=True,
                mutation_score=85,
                ci_green_runs=2,
                evidence_fresh=True,
            ),
            _raw_comp(
                "report",
                "report.py",
                has_tests=True,
                ci_green_runs=1,
                evidence_fresh=True,
            ),
            _raw_comp("completeness", "completeness.py"),
            _raw_comp("manifest", "manifest.py", has_model=False, has_spec=False),
        ],
    )
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "maturity",
                "report",
                "--root",
                str(tmp_path),
                "--manifest",
                str(manifest),
                "--schema",
                str(SCHEMA),
                "--format",
                "json",
            ]
        )
    assert exc.value.code == 0
    payload = json.loads(capsys.readouterr().out)
    assert [c["id"] for c in payload["components"]] == [
        "manifest",
        "completeness",
        "report",
        "gate",
    ]
    assert [c["confidence"] for c in payload["components"]] == [0, 25, 65, 100]


def test_repo_canonical_maturity_manifest_passes_check() -> None:
    with pytest.raises(SystemExit) as exc:
        main(["maturity", "check", "--root", str(REPO_ROOT)])
    assert exc.value.code == 0


def test_schema_component_missing_production_instances_fails(tmp_path: Path) -> None:
    (tmp_path / "schemas").mkdir()
    (tmp_path / "schemas" / "demo.cue").write_text("package schemas\n", encoding="utf-8")
    manifest = _write_manifest(
        tmp_path,
        [_raw_comp("demo_schema", "schemas/demo.cue")],
    )
    result = actions.maturity_check(tmp_path, manifest_path=manifest, schema_path=SCHEMA)
    assert not result.ok
    assert any("production_instances" in err for err in result.errors)


def test_schema_component_test_path_production_instance_fails(tmp_path: Path) -> None:
    (tmp_path / "schemas").mkdir()
    (tmp_path / "schemas" / "demo.cue").write_text("package schemas\n", encoding="utf-8")
    (tmp_path / "py" / "tests").mkdir(parents=True)
    (tmp_path / "py" / "tests" / "fixture.cue").write_text('name: "x"\n', encoding="utf-8")
    manifest = _write_manifest(
        tmp_path,
        [
            _raw_comp(
                "demo_schema",
                "schemas/demo.cue",
                production_instances=["py/tests/fixture.cue"],
            )
        ],
    )
    result = actions.maturity_check(tmp_path, manifest_path=manifest, schema_path=SCHEMA)
    assert not result.ok
    assert any("must not be a test path" in err for err in result.errors)


def test_schema_component_valid_production_instance_passes(tmp_path: Path) -> None:
    (tmp_path / "schemas").mkdir()
    (tmp_path / "schemas" / "demo.cue").write_text("package schemas\n", encoding="utf-8")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "demo.cue").write_text('name: "x"\n', encoding="utf-8")
    (tmp_path / "py" / "tau").mkdir(parents=True)
    (tmp_path / "py" / "tau" / "loader.py").write_text(
        'DEFAULT_PATH = "config/demo.cue"\n', encoding="utf-8"
    )
    manifest = _write_manifest(
        tmp_path,
        [
            _raw_comp(
                "demo_schema",
                "schemas/demo.cue",
                production_instances=["config/demo.cue"],
            )
        ],
    )
    result = actions.maturity_check(tmp_path, manifest_path=manifest, schema_path=SCHEMA)
    assert result.ok
    assert result.errors == ()


def test_schema_component_unreferenced_production_instance_fails(tmp_path: Path) -> None:
    """RED when a registered production_instances path has no non-test runtime loader (#591)."""
    (tmp_path / "schemas").mkdir()
    (tmp_path / "schemas" / "demo.cue").write_text("package schemas\n", encoding="utf-8")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "orphan.cue").write_text('name: "orphan"\n', encoding="utf-8")
    manifest = _write_manifest(
        tmp_path,
        [
            _raw_comp(
                "demo_schema",
                "schemas/demo.cue",
                production_instances=["config/orphan.cue"],
            )
        ],
    )
    result = actions.maturity_check(tmp_path, manifest_path=manifest, schema_path=SCHEMA)
    assert not result.ok
    assert any("no non-test runtime loader reference" in err for err in result.errors)


def test_classifier_production_instance_zero_eval_cases_fails(tmp_path: Path) -> None:
    """RED when a registered classifier task/bundle has 0 eval_cases (#591)."""
    (tmp_path / "schemas").mkdir()
    (tmp_path / "schemas" / "classification.cue").write_text("package schemas\n", encoding="utf-8")
    (tmp_path / "config" / "classifiers").mkdir(parents=True)
    (tmp_path / "config" / "classifiers" / "empty_bundle.cue").write_text(
        'name: "b"\ntasks: [{name: "q1", kind: "noul"}]\n',
        encoding="utf-8",
    )
    (tmp_path / "config" / "classifiers" / "empty_task.cue").write_text(
        'name: "t1"\nkind: "choice"\n',
        encoding="utf-8",
    )
    (tmp_path / "py" / "tau").mkdir(parents=True)
    (tmp_path / "py" / "tau" / "loader.py").write_text(
        'A = "config/classifiers/empty_bundle.cue"\nB = "config/classifiers/empty_task.cue"\n',
        encoding="utf-8",
    )
    manifest = _write_manifest(
        tmp_path,
        [
            _raw_comp(
                "classification_schemas",
                "schemas/classification.cue",
                production_instances=[
                    "config/classifiers/empty_bundle.cue",
                    "config/classifiers/empty_task.cue",
                ],
            )
        ],
    )
    result = actions.maturity_check(tmp_path, manifest_path=manifest, schema_path=SCHEMA)
    assert not result.ok
    assert any(
        "empty_bundle.cue" in err and "q1" in err and "0 eval_cases" in err for err in result.errors
    )
    assert any(
        "empty_task.cue" in err and "t1" in err and "0 eval_cases" in err for err in result.errors
    )
