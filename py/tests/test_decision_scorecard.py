"""Unit and CLI tests for span-level decision scorecards and PR readiness gate (#730)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tau.domain.decision_scorecard import (
    DecisionScorecardError,
    detect_scorecard_format,
    evaluate_decision_scorecard,
    parse_decision_scorecard,
    render_decision_scorecard_json,
    render_decision_scorecard_text,
)
from tau.entrypoints.cli import main


def _valid_json_scorecard(*, include_unresolved: bool = False) -> str:
    decisions: list[dict[str, object]] = [
        {
            "id": "dec-001",
            "summary": "Enforce fail-closed parsing on malformed scorecard input",
            "kind": "requirement",
            "status": "resolved",
            "spans": [
                {
                    "path": "py/tau/domain/decision_scorecard.py",
                    "start_line": 10,
                    "end_line": 42,
                    "symbol": "parse_decision_scorecard",
                }
            ],
            "provenance": "https://github.com/e0da/tau/issues/730",
        },
        {
            "id": "dec-002",
            "summary": "Defer TOML streaming parser optimization to a later peel",
            "kind": "decision",
            "status": "waived",
            "spans": [
                {
                    "path": "py/tau/app/pr/__init__.py",
                    "start_line": 500,
                    "end_line": 540,
                }
            ],
            "waiver_reason": "Scorecard files are small metadata documents in Peel 1",
        },
    ]
    if include_unresolved:
        decisions.append(
            {
                "id": "dec-003",
                "summary": "Default confidence threshold for heuristic pre-classification",
                "kind": "assumption",
                "status": "unresolved",
                "spans": [
                    {
                        "path": "py/tau/domain/heuristic_classifier.py",
                        "start_line": 12,
                        "end_line": 25,
                    }
                ],
                "question": "Should heuristic spans below 0.85 auto-escalate?",
                "context": "WIP spike code remains on branch pending calibration",
            }
        )
    return json.dumps({"version": 1, "decisions": decisions})


def _valid_toml_scorecard() -> str:
    return """version = 1

[[decisions]]
id = "dec-toml-1"
summary = "Record provenance link for resolved decision"
kind = "requirement"
status = "resolved"
provenance = "e0da/tau#730"

[[decisions.spans]]
path = "py/tau/domain/decision_scorecard.py"
start_line = 1
end_line = 20
"""


def test_parse_and_evaluate_ready_json_and_toml() -> None:
    sc_json = parse_decision_scorecard(_valid_json_scorecard(), fmt="json")
    summary = evaluate_decision_scorecard(sc_json)
    assert summary.ready is True
    assert summary.total == 2
    assert summary.resolved == 1
    assert summary.waived == 1
    assert summary.unresolved == 0
    assert summary.blocked_ids == ()

    sc_toml = parse_decision_scorecard(_valid_toml_scorecard(), fmt="toml")
    summary_toml = evaluate_decision_scorecard(sc_toml)
    assert summary_toml.ready is True
    assert summary_toml.total == 1
    assert summary_toml.resolved == 1


def test_unresolved_decision_blocks_readiness_and_path_filtering() -> None:
    sc = parse_decision_scorecard(_valid_json_scorecard(include_unresolved=True), fmt="json")

    all_summary = evaluate_decision_scorecard(sc)
    assert all_summary.ready is False
    assert all_summary.total == 3
    assert all_summary.unresolved == 1
    assert all_summary.blocked_ids == ("dec-003",)

    text = render_decision_scorecard_text(all_summary)
    assert "Decision Scorecard: BLOCKED" in text
    assert "dec-003" in text
    assert "Should heuristic spans below 0.85 auto-escalate?" in text

    parsed_json = json.loads(render_decision_scorecard_json(all_summary))
    assert parsed_json["ready"] is False
    assert parsed_json["blocked_ids"] == ["dec-003"]

    # Touching only resolved/waived paths passes readiness
    scoped_pass = evaluate_decision_scorecard(
        sc, touched_paths=["./py/tau/domain/decision_scorecard.py"]
    )
    assert scoped_pass.ready is True
    assert scoped_pass.total == 1
    assert scoped_pass.resolved == 1

    # Touching the unresolved path blocks readiness
    scoped_fail = evaluate_decision_scorecard(
        sc, touched_paths=["py/tau/domain/heuristic_classifier.py"]
    )
    assert scoped_fail.ready is False
    assert scoped_fail.blocked_ids == ("dec-003",)


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        (
            {
                "version": 1,
                "decisions": [
                    {
                        "id": "d1",
                        "summary": "Missing provenance",
                        "kind": "requirement",
                        "status": "resolved",
                        "spans": [{"path": "py/a.py"}],
                    }
                ],
            },
            "provenance",
        ),
        (
            {
                "version": 1,
                "decisions": [
                    {
                        "id": "d1",
                        "summary": "Missing waiver reason",
                        "kind": "decision",
                        "status": "waived",
                        "spans": [{"path": "py/a.py"}],
                    }
                ],
            },
            "waiver_reason",
        ),
        (
            {
                "version": 1,
                "decisions": [
                    {
                        "id": "d1",
                        "summary": "Traversal path",
                        "kind": "inference",
                        "status": "unresolved",
                        "spans": [{"path": "../secret.py"}],
                    }
                ],
            },
            r"\.\.",
        ),
        (
            {
                "version": 1,
                "decisions": [
                    {
                        "id": "d1",
                        "summary": "Absolute path",
                        "kind": "inference",
                        "status": "unresolved",
                        "spans": [{"path": "/etc/passwd"}],
                    }
                ],
            },
            "relative path",
        ),
        (
            {
                "version": 1,
                "decisions": [
                    {
                        "id": "dup",
                        "summary": "First",
                        "kind": "assumption",
                        "status": "unresolved",
                        "spans": [{"path": "py/a.py"}],
                    },
                    {
                        "id": "dup",
                        "summary": "Second",
                        "kind": "assumption",
                        "status": "unresolved",
                        "spans": [{"path": "py/b.py"}],
                    },
                ],
            },
            "duplicate decision id",
        ),
        (
            {
                "version": 1,
                "decisions": [
                    {
                        "id": "d1",
                        "summary": "Bad line range",
                        "kind": "decision",
                        "status": "unresolved",
                        "spans": [{"path": "py/a.py", "start_line": 20, "end_line": 10}],
                    }
                ],
            },
            "end_line",
        ),
        (
            {
                "version": 1,
                "decisions": [
                    {
                        "id": "d1",
                        "summary": "Empty spans",
                        "kind": "decision",
                        "status": "unresolved",
                        "spans": list[dict[str, object]](),
                    }
                ],
            },
            "non-empty list",
        ),
    ],
)
def test_fail_closed_validation(payload: dict[str, object], match: str) -> None:
    with pytest.raises(DecisionScorecardError, match=match):
        parse_decision_scorecard(json.dumps(payload), fmt="json")


def test_detect_scorecard_format_rejects_unknown_extension() -> None:
    assert detect_scorecard_format("scorecard.json") == "json"
    assert detect_scorecard_format("scorecard.TOML") == "toml"
    with pytest.raises(DecisionScorecardError, match="unsupported"):
        detect_scorecard_format("scorecard.yaml")


def _run_cli(argv: list[str]) -> int:
    with pytest.raises(SystemExit) as exc_info:
        main(argv)
    assert isinstance(exc_info.value.code, int)
    return exc_info.value.code


def test_cli_decision_scorecard_exit_codes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ready_file = tmp_path / "ready.json"
    ready_file.write_text(_valid_json_scorecard(include_unresolved=False), encoding="utf-8")

    blocked_file = tmp_path / "blocked.json"
    blocked_file.write_text(_valid_json_scorecard(include_unresolved=True), encoding="utf-8")

    corrupt_file = tmp_path / "corrupt.json"
    corrupt_file.write_text("{not-valid-json", encoding="utf-8")

    # Exit 0 when ready
    rc_ready = _run_cli(
        ["pr", "check", "--decision-scorecard", "--scorecard-file", str(ready_file)]
    )
    assert rc_ready == 0
    assert "Decision Scorecard: READY" in capsys.readouterr().out

    # Exit 1 when blocked by unresolved decision
    rc_blocked = _run_cli(
        [
            "pr",
            "check",
            "--decision-scorecard",
            "--scorecard-file",
            str(blocked_file),
            "--json",
        ]
    )
    assert rc_blocked == 1
    out_json = json.loads(capsys.readouterr().out)
    assert out_json["ready"] is False
    assert out_json["blocked_ids"] == ["dec-003"]

    # Exit 0 when --paths excludes the unresolved decision
    rc_scoped = _run_cli(
        [
            "pr",
            "check",
            "--decision-scorecard",
            "--scorecard-file",
            str(blocked_file),
            "--paths",
            "py/tau/domain/decision_scorecard.py",
        ]
    )
    assert rc_scoped == 0
    capsys.readouterr()

    # Exit 2 on corrupt file
    rc_corrupt = _run_cli(
        ["pr", "check", "--decision-scorecard", "--scorecard-file", str(corrupt_file)]
    )
    assert rc_corrupt == 2
    assert "invalid decision scorecard" in capsys.readouterr().err

    # Exit 2 on missing file
    rc_missing = _run_cli(
        [
            "pr",
            "check",
            "--decision-scorecard",
            "--scorecard-file",
            str(tmp_path / "missing.json"),
        ]
    )
    assert rc_missing == 2
    assert "not found" in capsys.readouterr().err

    # Exit 2 on missing --scorecard-file
    rc_no_file = _run_cli(["pr", "check", "--decision-scorecard"])
    assert rc_no_file == 2
    assert "--scorecard-file is required" in capsys.readouterr().err

    # Exit 2 on conflicting mode flags
    rc_conflict = _run_cli(
        [
            "pr",
            "check",
            "--decision-scorecard",
            "--readiness-table",
            "--scorecard-file",
            str(ready_file),
        ]
    )
    assert rc_conflict == 2
    assert "at most one mode flag" in capsys.readouterr().err
