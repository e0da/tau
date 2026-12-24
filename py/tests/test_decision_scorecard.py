"""Unit and CLI tests for span-level decision scorecards and PR readiness gate (#730)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tau.domain.decision_scorecard import (
    DEFAULT_SCORECARD_RELATIVE_PATH,
    CodeSpan,
    DecisionScorecardError,
    detect_scorecard_format,
    empty_decision_scorecard,
    evaluate_decision_scorecard,
    parse_code_span_spec,
    parse_decision_scorecard,
    render_decision_scorecard_json,
    render_decision_scorecard_text,
    resolve_decision_record,
    serialize_decision_scorecard_json,
    upsert_decision_record,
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


_VALID_PR_BODY = """\
As a **maintainer**, I can **enforce decision scorecards**, so that **unresolved items block**.

Part of #730

## Summary

- Add auto-discovered decision scorecard gate and resolution CLI.

## Verification

- `uv --directory py run pytest tests/test_decision_scorecard.py`

## Defenses

- Fails closed on malformed or unresolved scorecards.

## Principles Cited

- Decision provenance transparency before merge
"""


def test_parse_code_span_spec_and_fail_closed() -> None:
    assert parse_code_span_spec("py/tau/app/pr/__init__.py") == CodeSpan(
        path="py/tau/app/pr/__init__.py"
    )
    assert parse_code_span_spec("py/tau/app/pr/__init__.py:42") == CodeSpan(
        path="py/tau/app/pr/__init__.py",
        start_line=42,
    )
    assert parse_code_span_spec("py/tau/app/pr/__init__.py:10-25@check") == CodeSpan(
        path="py/tau/app/pr/__init__.py",
        start_line=10,
        end_line=25,
        symbol="check",
    )
    assert parse_code_span_spec("py/tau/app/pr/__init__.py@check") == CodeSpan(
        path="py/tau/app/pr/__init__.py",
        symbol="check",
    )

    for bad in ("", "../escape.py", "/abs/path.py", "a.py:bad", "a.py:20-10", "a.py@"):
        with pytest.raises(DecisionScorecardError):
            parse_code_span_spec(bad)


def test_domain_upsert_resolve_and_roundtrip() -> None:
    card = empty_decision_scorecard()
    card = upsert_decision_record(
        card,
        decision_id="dec-1",
        summary="Auto-discover .tau/decision-scorecard.json",
        kind="decision",
        status="unresolved",
        spans=(CodeSpan(path="py/tau/app/pr/__init__.py", start_line=10, end_line=20),),
        question="Should missing scorecard be a no-op?",
    )
    assert len(card.decisions) == 1
    assert not evaluate_decision_scorecard(card).ready

    # Replace existing record via upsert
    card = upsert_decision_record(
        card,
        decision_id="dec-1",
        summary="Auto-discover .tau/decision-scorecard.json (updated)",
        kind="requirement",
        status="unresolved",
        spans=(CodeSpan(path="py/tau/app/pr/__init__.py", start_line=10, end_line=25),),
    )
    assert len(card.decisions) == 1
    assert card.decisions[0].kind == "requirement"

    # Fail closed when resolving without provenance
    with pytest.raises(DecisionScorecardError, match="provenance"):
        resolve_decision_record(card, decision_id="dec-1", status="resolved")

    # Fail closed when waiving without waiver_reason
    with pytest.raises(DecisionScorecardError, match="waiver_reason"):
        resolve_decision_record(card, decision_id="dec-1", status="waived")

    # Fail closed on unknown id
    with pytest.raises(DecisionScorecardError, match="not found"):
        resolve_decision_record(
            card,
            decision_id="dec-missing",
            status="resolved",
            provenance="issue:#730",
        )

    resolved = resolve_decision_record(
        card,
        decision_id="dec-1",
        status="resolved",
        provenance="issue:#730",
    )
    assert evaluate_decision_scorecard(resolved).ready

    serialized = serialize_decision_scorecard_json(resolved)
    reparsed = parse_decision_scorecard(serialized, fmt="json")
    assert reparsed == resolved


def test_pr_check_auto_discovers_repo_scorecard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)

    # Absent .tau/decision-scorecard.json -> no-op, stays green
    rc_absent = _run_cli(["pr", "check", "--body", _VALID_PR_BODY])
    assert rc_absent == 0
    capsys.readouterr()

    scorecard_path = tmp_path / DEFAULT_SCORECARD_RELATIVE_PATH
    scorecard_path.parent.mkdir(parents=True, exist_ok=True)

    # Present and unresolved -> fail closed (exit 1)
    scorecard_path.write_text(
        json.dumps(
            {
                "version": 1,
                "decisions": [
                    {
                        "id": "dec-auto-1",
                        "summary": "Unresolved assumption",
                        "kind": "assumption",
                        "status": "unresolved",
                        "spans": [{"path": "py/tau/app/pr/__init__.py"}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    rc_unresolved = _run_cli(["pr", "check", "--body", _VALID_PR_BODY])
    assert rc_unresolved == 1
    assert "dec-auto-1" in capsys.readouterr().err

    # Present and resolved -> exit 0
    scorecard_path.write_text(
        json.dumps(
            {
                "version": 1,
                "decisions": [
                    {
                        "id": "dec-auto-1",
                        "summary": "Resolved assumption",
                        "kind": "assumption",
                        "status": "resolved",
                        "provenance": "issue:#730",
                        "spans": [{"path": "py/tau/app/pr/__init__.py"}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    rc_resolved = _run_cli(["pr", "check", "--body", _VALID_PR_BODY])
    assert rc_resolved == 0
    capsys.readouterr()

    # Present and malformed -> fail closed (exit 2)
    scorecard_path.write_text("{not valid json", encoding="utf-8")
    rc_malformed = _run_cli(["pr", "check", "--body", _VALID_PR_BODY])
    assert rc_malformed == 2
    assert "invalid decision scorecard" in capsys.readouterr().err

    # Present as a directory -> fail closed (exit 2)
    scorecard_path.unlink()
    scorecard_path.mkdir()
    rc_dir = _run_cli(["pr", "check", "--body", _VALID_PR_BODY])
    assert rc_dir == 2
    assert "not a file" in capsys.readouterr().err


def test_cli_pr_decision_set_and_resolve_workflow(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)

    # Resolve fails closed when scorecard file does not exist
    rc_missing = _run_cli(["pr", "decision", "update", "dec-1", "--provenance", "issue:#730"])
    assert rc_missing == 2
    assert "not found" in capsys.readouterr().err

    # Set creates .tau/decision-scorecard.json with an unresolved decision
    rc_set = _run_cli(
        [
            "pr",
            "decision",
            "update",
            "dec-1",
            "--summary",
            "Default auto-discovery path",
            "--kind",
            "decision",
            "--status",
            "unresolved",
            "--span",
            "py/tau/app/pr/__init__.py:600-640@_check_body",
            "--question",
            "Should .tau/decision-scorecard.json be auto-discovered?",
            "--json",
        ]
    )
    assert rc_set == 0
    set_payload = json.loads(capsys.readouterr().out)
    assert set_payload["ready"] is False
    assert set_payload["blocked_ids"] == ["dec-1"]

    # Auto-discovered `tau pr check` now blocks on dec-1
    rc_blocked = _run_cli(["pr", "check", "--body", _VALID_PR_BODY])
    assert rc_blocked == 1
    assert "dec-1" in capsys.readouterr().err

    # Resolve without provenance fails closed
    rc_no_prov = _run_cli(["pr", "decision", "update", "dec-1", "--status", "resolved"])
    assert rc_no_prov == 2
    assert "provenance" in capsys.readouterr().err

    # Resolve with provenance succeeds and unblocks `tau pr check`
    rc_resolve = _run_cli(
        [
            "pr",
            "decision",
            "update",
            "dec-1",
            "--status",
            "resolved",
            "--provenance",
            "issue:#730",
            "--json",
        ]
    )
    assert rc_resolve == 0
    res_payload = json.loads(capsys.readouterr().out)
    assert res_payload["ready"] is True
    assert res_payload["resolved"] == 1

    rc_unblocked = _run_cli(["pr", "check", "--body", _VALID_PR_BODY])
    assert rc_unblocked == 0
    capsys.readouterr()

    # Non-JSON target path fails closed
    rc_toml = _run_cli(
        [
            "pr",
            "decision",
            "update",
            "dec-1",
            "--provenance",
            "issue:#730",
            "--scorecard-file",
            str(tmp_path / "scorecard.toml"),
        ]
    )
    assert rc_toml == 2
    assert ".json" in capsys.readouterr().err


def test_symlinks_fail_closed_in_pr_check_and_decision_update(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    scorecard_path = tmp_path / DEFAULT_SCORECARD_RELATIVE_PATH
    scorecard_path.parent.mkdir(parents=True, exist_ok=True)

    # Broken (dangling) symlink must fail closed in both `pr check` and `pr decision update`
    dangling_target = tmp_path / "does-not-exist.json"
    scorecard_path.symlink_to(dangling_target)

    rc_check_broken = _run_cli(["pr", "check", "--body", _VALID_PR_BODY])
    assert rc_check_broken == 2
    assert "symlink" in capsys.readouterr().err

    rc_update_broken = _run_cli(
        [
            "pr",
            "decision",
            "update",
            "dec-sym",
            "--summary",
            "Should not follow symlink",
            "--kind",
            "decision",
            "--status",
            "unresolved",
            "--span",
            "py/tau/app/pr/__init__.py",
        ]
    )
    assert rc_update_broken == 2
    assert "symlink" in capsys.readouterr().err
    assert not dangling_target.exists()

    # Live symlink pointing to a valid JSON scorecard must also fail closed
    live_target = tmp_path / "external.json"
    live_target.write_text(_valid_json_scorecard(include_unresolved=False), encoding="utf-8")
    scorecard_path.unlink()
    scorecard_path.symlink_to(live_target)

    rc_check_live = _run_cli(["pr", "check", "--body", _VALID_PR_BODY])
    assert rc_check_live == 2
    assert "symlink" in capsys.readouterr().err

    rc_update_live = _run_cli(
        ["pr", "decision", "update", "dec-1", "--status", "resolved", "--provenance", "issue:#730"]
    )
    assert rc_update_live == 2
    assert "symlink" in capsys.readouterr().err


def test_cli_pr_decision_update_waived_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    rc_seed = _run_cli(
        [
            "pr",
            "decision",
            "update",
            "dec-w",
            "--summary",
            "Temporary assumption",
            "--kind",
            "assumption",
            "--status",
            "unresolved",
            "--span",
            "py/tau/app/pr/decision.py",
        ]
    )
    assert rc_seed == 0
    capsys.readouterr()

    # Waiving without --waiver-reason fails closed (exit 2)
    rc_no_reason = _run_cli(["pr", "decision", "update", "dec-w", "--status", "waived"])
    assert rc_no_reason == 2
    assert "waiver_reason" in capsys.readouterr().err

    # Waiving with --waiver-reason succeeds (exit 0) and unblocks `pr check`
    rc_waived = _run_cli(
        [
            "pr",
            "decision",
            "update",
            "dec-w",
            "--status",
            "waived",
            "--waiver-reason",
            "Deferred to Peel 3",
            "--json",
        ]
    )
    assert rc_waived == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ready"] is True
    assert payload["waived"] == 1

    assert _run_cli(["pr", "check", "--body", _VALID_PR_BODY]) == 0
