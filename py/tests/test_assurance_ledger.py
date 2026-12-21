"""Unit, crash-recovery, and CLI tests for the assurance JSONL ledger (e0da/tau#633)."""

from __future__ import annotations

import ast
import json
import math
from pathlib import Path
from typing import cast

import pytest

from tau import composition
from tau.adapters.assurance_ledger_jsonl import JsonlAssuranceLedger
from tau.app.assurance import status as assurance_status_action
from tau.contracts.assurance import (
    AssuranceLedgerError,
    GateEvaluationRecord,
    GateMode,
    K3Verdict,
    TruthLabelEvent,
    TruthLabelKind,
)
from tau.entrypoints.cli import main as cli_main


def _make_label(  # noqa: PLR0913
    *,
    event_id: str = "evt-1",
    subject_id: str = "e0da/tau#100",
    kind: TruthLabelKind = TruthLabelKind.REVERT,
    recorded_at: str = "2026-12-21T00:00:00Z",
    is_defect: bool = True,
    propensity: float = 1.0,
    source_ref: str = "commit:abc123",
) -> TruthLabelEvent:
    return TruthLabelEvent(
        event_id=event_id,
        subject_id=subject_id,
        kind=kind,
        recorded_at=recorded_at,
        is_defect=is_defect,
        propensity=propensity,
        source_ref=source_ref,
    )


def _unsafe_label(**overrides: object) -> TruthLabelEvent:
    """Construct a TruthLabelEvent bypassing __post_init__ to test adapter pre-write checks."""
    defaults: dict[str, object] = {
        "event_id": "evt-1",
        "subject_id": "e0da/tau#1",
        "kind": TruthLabelKind.REVERT,
        "recorded_at": "2026-12-21T00:00:00Z",
        "is_defect": True,
        "propensity": 1.0,
        "source_ref": "",
    }
    defaults.update(overrides)
    obj = object.__new__(TruthLabelEvent)
    for key, value in defaults.items():
        object.__setattr__(obj, key, value)
    return obj


def _unsafe_eval(**overrides: object) -> GateEvaluationRecord:
    """Construct a GateEvaluationRecord bypassing __post_init__ to test adapter pre-write checks."""
    defaults: dict[str, object] = {
        "subject_id": "e0da/tau#1",
        "verdict": K3Verdict.FAIL,
        "actual_defect": True,
    }
    defaults.update(overrides)
    obj = object.__new__(GateEvaluationRecord)
    for key, value in defaults.items():
        object.__setattr__(obj, key, value)
    return obj


def test_adapter_has_no_raw_os_or_posix_imports() -> None:
    adapter_path = (
        Path(__file__).resolve().parents[1] / "tau" / "adapters" / "assurance_ledger_jsonl.py"
    )
    tree = ast.parse(adapter_path.read_text(encoding="utf-8"))
    forbidden = {"os", "posix"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint(forbidden)


def test_contract_error_and_value_validation() -> None:
    err_no_line = AssuranceLedgerError("disk full")
    assert err_no_line.reason == "disk full"
    assert err_no_line.line_number is None
    assert str(err_no_line) == "assurance ledger error (disk full)"

    err_with_line = AssuranceLedgerError("bad json", line_number=3)
    assert err_with_line.line_number == 3
    assert str(err_with_line) == "assurance ledger error (line 3: bad json)"

    with pytest.raises(ValueError, match="is_defect must be a bool"):
        TruthLabelEvent(
            event_id="e1",
            subject_id="s1",
            kind=TruthLabelKind.REVERT,
            recorded_at="2026-12-21T00:00:00Z",
            is_defect=cast(bool, 1),
        )
    with pytest.raises(ValueError, match="propensity must be finite"):
        TruthLabelEvent(
            event_id="e1",
            subject_id="s1",
            kind=TruthLabelKind.REVERT,
            recorded_at="2026-12-21T00:00:00Z",
            propensity=cast(float, True),
        )
    with pytest.raises(ValueError, match="actual_defect must be a bool"):
        GateEvaluationRecord(
            subject_id="s1",
            verdict=K3Verdict.FAIL,
            actual_defect=cast(bool, 1),
        )


def test_jsonl_ledger_missing_file_returns_empty_without_lock(tmp_path: Path) -> None:
    ledger_path = tmp_path / "missing" / "assurance.jsonl"
    ledger = JsonlAssuranceLedger(ledger_path)
    assert ledger.path == ledger_path
    assert ledger.load_truth_labels() == ()
    assert ledger.load_evaluations() == ()
    assert not ledger_path.exists()
    assert not (tmp_path / "missing" / "assurance.jsonl.lock").exists()


def test_jsonl_ledger_append_fsync_and_restart_recovery(tmp_path: Path) -> None:
    fsync_fds: list[int] = []

    def _spy_fsync(fd: int) -> None:
        fsync_fds.append(fd)

    ledger_path = tmp_path / "state" / "assurance.jsonl"
    writer = JsonlAssuranceLedger(ledger_path, fsync=_spy_fsync)

    label_1 = _make_label(event_id="e1", subject_id="pr#1", kind=TruthLabelKind.REVERT)
    label_2 = _make_label(
        event_id="e2",
        subject_id="pr#2",
        kind=TruthLabelKind.FIX_PR,
        is_defect=False,
        propensity=0.25,
        source_ref="pr#99",
    )
    eval_1 = GateEvaluationRecord(subject_id="pr#1", verdict=K3Verdict.FAIL, actual_defect=True)
    eval_2 = GateEvaluationRecord(subject_id="pr#2", verdict=K3Verdict.PASS, actual_defect=False)

    writer.append_truth_label(label_1)
    writer.append_evaluation(eval_1)
    writer.append_truth_label(label_2)
    writer.append_evaluation(eval_2)

    assert len(fsync_fds) == 4

    # Simulated process restart with a fresh adapter instance.
    restarted = JsonlAssuranceLedger(ledger_path)
    assert restarted.load_truth_labels() == (label_1, label_2)
    assert restarted.load_evaluations() == (eval_1, eval_2)


@pytest.mark.parametrize(
    ("bad_event", "expected_fragment"),
    [
        (_unsafe_label(event_id="  "), "field 'event_id' must be a non-empty string"),
        (_unsafe_label(subject_id=""), "field 'subject_id' must be a non-empty string"),
        (_unsafe_label(kind="revert"), "invalid truth label kind"),
        (_unsafe_label(recorded_at=""), "field 'recorded_at' must be a non-empty string"),
        (_unsafe_label(is_defect=1), "field 'is_defect' must be a boolean"),
        (_unsafe_label(propensity=True), "field 'propensity' must be a finite number"),
        (_unsafe_label(propensity=False), "field 'propensity' must be a finite number"),
        (_unsafe_label(propensity=float("nan")), "field 'propensity' must be a finite number"),
        (_unsafe_label(propensity=float("inf")), "field 'propensity' must be a finite number"),
        (_unsafe_label(propensity=0.0), "field 'propensity' must be a finite number"),
        (_unsafe_label(propensity=1.5), "field 'propensity' must be a finite number"),
        (_unsafe_label(source_ref=123), "field 'source_ref' must be a string"),
    ],
)
def test_jsonl_ledger_rejects_invalid_truth_label_before_disk_write(
    tmp_path: Path,
    bad_event: TruthLabelEvent,
    expected_fragment: str,
) -> None:
    ledger_path = tmp_path / "assurance.jsonl"
    ledger = JsonlAssuranceLedger(ledger_path)
    with pytest.raises(AssuranceLedgerError, match=expected_fragment):
        ledger.append_truth_label(bad_event)
    assert not ledger_path.exists()
    assert not (tmp_path / "assurance.jsonl.lock").exists()


@pytest.mark.parametrize(
    ("bad_eval", "expected_fragment"),
    [
        (_unsafe_eval(subject_id=" "), "field 'subject_id' must be a non-empty string"),
        (_unsafe_eval(verdict="pass"), "invalid K3 verdict"),
        (_unsafe_eval(actual_defect=0), "field 'actual_defect' must be a boolean"),
    ],
)
def test_jsonl_ledger_rejects_invalid_evaluation_before_disk_write(
    tmp_path: Path,
    bad_eval: GateEvaluationRecord,
    expected_fragment: str,
) -> None:
    ledger_path = tmp_path / "assurance.jsonl"
    ledger = JsonlAssuranceLedger(ledger_path)
    with pytest.raises(AssuranceLedgerError, match=expected_fragment):
        ledger.append_evaluation(bad_eval)
    assert not ledger_path.exists()
    assert not (tmp_path / "assurance.jsonl.lock").exists()


def test_jsonl_ledger_rejects_directory_target_before_lock_creation(tmp_path: Path) -> None:
    target_dir = tmp_path / "dir_ledger"
    target_dir.mkdir()
    ledger = JsonlAssuranceLedger(target_dir)

    with pytest.raises(AssuranceLedgerError, match="not a file"):
        ledger.append_truth_label(_make_label())
    with pytest.raises(AssuranceLedgerError, match="not a file"):
        ledger.append_evaluation(GateEvaluationRecord("pr#1", K3Verdict.PASS, False))
    with pytest.raises(AssuranceLedgerError, match="not a file"):
        ledger.load_truth_labels()
    with pytest.raises(AssuranceLedgerError, match="not a file"):
        ledger.load_evaluations()
    assert not (tmp_path / "dir_ledger.lock").exists()


def test_jsonl_ledger_wraps_os_error_on_append_and_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger_path = tmp_path / "io_error.jsonl"

    def _fail_fsync(_fd: int) -> None:
        raise OSError("simulated disk failure")

    writer = JsonlAssuranceLedger(ledger_path, fsync=_fail_fsync)
    with pytest.raises(AssuranceLedgerError, match="failed to append ledger"):
        writer.append_truth_label(_make_label())

    def _fail_read_bytes(self: Path) -> bytes:
        raise OSError("simulated read failure")

    monkeypatch.setattr(Path, "read_bytes", _fail_read_bytes)
    with pytest.raises(AssuranceLedgerError, match="failed to read ledger"):
        writer.load_truth_labels()


def test_jsonl_ledger_fail_closed_on_truncated_line(tmp_path: Path) -> None:
    ledger_path = tmp_path / "truncated.jsonl"
    ledger = JsonlAssuranceLedger(ledger_path)
    ledger.append_truth_label(_make_label())
    # Simulate mid-write crash: partial JSON record without trailing newline on line 2.
    with ledger_path.open("ab") as fh:
        fh.write(b'{"actual_defect":true,"record_type":"evaluation","subject_id":"pr#2"')

    for loader in (ledger.load_truth_labels, ledger.load_evaluations):
        with pytest.raises(AssuranceLedgerError, match="line 2: truncated line") as exc_info:
            loader()
        assert exc_info.value.line_number == 2


@pytest.mark.parametrize(
    ("bad_bytes", "expected_fragment"),
    [
        (b"{not-json\n", "malformed JSON"),
        (b"\xff\xfe\n", "invalid UTF-8"),
        (b"\n", "empty ledger line"),
        (b"[1,2,3]\n", "must be a JSON object"),
        (b'{"record_type":"unknown"}\n', "unknown record_type 'unknown'"),
        (
            b'{"event_id":"","is_defect":true,"kind":"revert","propensity":1.0,'
            b'"record_type":"truth_label","recorded_at":"2026-12-21T00:00:00Z",'
            b'"source_ref":"","subject_id":"pr#2"}\n',
            "field 'event_id' must be a non-empty string",
        ),
        (
            b'{"event_id":"e2","is_defect":true,"kind":"bogus","propensity":1.0,'
            b'"record_type":"truth_label","recorded_at":"2026-12-21T00:00:00Z",'
            b'"source_ref":"","subject_id":"pr#2"}\n',
            "unknown truth label kind 'bogus'",
        ),
        (
            b'{"event_id":"e2","is_defect":1,"kind":"revert","propensity":1.0,'
            b'"record_type":"truth_label","recorded_at":"2026-12-21T00:00:00Z",'
            b'"source_ref":"","subject_id":"pr#2"}\n',
            "field 'is_defect' must be a boolean",
        ),
        (
            b'{"event_id":"e2","is_defect":true,"kind":"revert","propensity":true,'
            b'"record_type":"truth_label","recorded_at":"2026-12-21T00:00:00Z",'
            b'"source_ref":"","subject_id":"pr#2"}\n',
            "field 'propensity' must be a finite number",
        ),
        (
            b'{"event_id":"e2","is_defect":true,"kind":"revert","propensity":NaN,'
            b'"record_type":"truth_label","recorded_at":"2026-12-21T00:00:00Z",'
            b'"source_ref":"","subject_id":"pr#2"}\n',
            "non-finite JSON constant 'NaN'",
        ),
        (
            b'{"event_id":"e2","is_defect":true,"kind":"revert","propensity":0.0,'
            b'"record_type":"truth_label","recorded_at":"2026-12-21T00:00:00Z",'
            b'"source_ref":"","subject_id":"pr#2"}\n',
            "field 'propensity' must be a finite number",
        ),
        (
            b'{"event_id":"e2","is_defect":true,"kind":"revert","propensity":1.0,'
            b'"record_type":"truth_label","recorded_at":"2026-12-21T00:00:00Z",'
            b'"source_ref":42,"subject_id":"pr#2"}\n',
            "field 'source_ref' must be a string",
        ),
        (
            b'{"actual_defect":true,"record_type":"evaluation","subject_id":"pr#2",'
            b'"verdict":"maybe"}\n',
            "unknown K3 verdict 'maybe'",
        ),
        (
            b'{"actual_defect":1,"record_type":"evaluation","subject_id":"pr#2",'
            b'"verdict":"fail"}\n',
            "field 'actual_defect' must be a boolean",
        ),
    ],
)
def test_jsonl_ledger_fail_closed_on_corrupted_lines_with_line_numbers(
    tmp_path: Path,
    bad_bytes: bytes,
    expected_fragment: str,
) -> None:
    ledger_path = tmp_path / "corrupt.jsonl"
    ledger = JsonlAssuranceLedger(ledger_path)
    ledger.append_truth_label(_make_label())
    with ledger_path.open("ab") as fh:
        fh.write(bad_bytes)

    with pytest.raises(AssuranceLedgerError, match=f"line 2: .*{expected_fragment}") as exc_info:
        ledger.load_truth_labels()
    assert exc_info.value.line_number == 2


def test_app_assurance_status_and_composition_provider(tmp_path: Path) -> None:
    assert composition.default_assurance_ledger_path().name == "assurance_ledger.jsonl"

    ledger_path = tmp_path / "status.jsonl"
    ledger = composition.assurance_ledger(ledger_path)

    # Empty ledger starts in advisory mode with all graduation blockers reported.
    empty_status = assurance_status_action(ledger=ledger)
    assert empty_status.truth_label_count == 0
    assert empty_status.evaluation_count == 0
    assert empty_status.decision.graduated is False
    assert empty_status.decision.recommended_mode is GateMode.ADVISORY
    assert "missing_config_hash" in empty_status.decision.blocking_reasons
    assert "missing_truth_label_sources" in empty_status.decision.blocking_reasons
    assert "out_of_time_not_verified" in empty_status.decision.blocking_reasons

    # Populate 10 positive defects (with a duplicate truth label) + 2 clean subjects.
    for idx in range(10):
        subject = f"e0da/tau#{idx + 1}"
        ledger.append_truth_label(
            _make_label(
                event_id=f"evt-{idx}",
                subject_id=subject,
                kind=TruthLabelKind.REVERT if idx % 2 == 0 else TruthLabelKind.PROD_BUG,
            )
        )
        ledger.append_evaluation(
            GateEvaluationRecord(subject_id=subject, verdict=K3Verdict.FAIL, actual_defect=True)
        )
    # Append exact duplicate truth label to verify deduplication count.
    ledger.append_truth_label(
        _make_label(event_id="evt-0", subject_id="e0da/tau#1", kind=TruthLabelKind.REVERT)
    )
    ledger.append_evaluation(
        GateEvaluationRecord(subject_id="e0da/tau#100", verdict=K3Verdict.PASS, actual_defect=False)
    )
    ledger.append_evaluation(
        GateEvaluationRecord(
            subject_id="e0da/tau#101", verdict=K3Verdict.ABSTAIN, actual_defect=False
        )
    )

    graduated = assurance_status_action(
        ledger=ledger,
        config_hash="sha256:abc123",
        out_of_time_verified=True,
        min_positive_samples=9,
    )
    assert graduated.raw_truth_label_count == 11
    assert graduated.truth_label_count == 10
    assert graduated.duplicate_truth_label_count == 1
    assert graduated.truth_label_kinds == ("prod_bug", "revert")
    assert graduated.evaluation_count == 12
    assert graduated.metrics.positive_count == 10
    assert graduated.metrics.true_positives == 10
    assert graduated.metrics.false_negatives == 0
    assert math.isclose(graduated.metrics.precision, 1.0)
    assert graduated.decision.graduated is True
    assert graduated.decision.recommended_mode is GateMode.ENFORCING
    assert graduated.decision.blocking_reasons == ()


def test_cli_assurance_status_text_json_and_error_paths(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ledger_path = tmp_path / "cli_assurance.jsonl"

    # 1. Missing ledger succeeds in advisory mode.
    with pytest.raises(SystemExit) as exc_empty:
        cli_main(["assurance", "status", "--ledger", str(ledger_path)])
    assert exc_empty.value.code == 0
    out_empty = capsys.readouterr().out
    assert "mode=advisory graduated=false" in out_empty
    assert "truth_labels=0" in out_empty

    # 2. Populate ledger to graduate with --min-positive-samples 9.
    ledger = JsonlAssuranceLedger(ledger_path)
    for idx in range(9):
        subj = f"e0da/tau#{idx + 1}"
        ledger.append_truth_label(_make_label(event_id=f"e-{idx}", subject_id=subj))
        ledger.append_evaluation(GateEvaluationRecord(subj, K3Verdict.FAIL, True))

    with pytest.raises(SystemExit) as exc_grad:
        cli_main(
            [
                "assurance",
                "status",
                "--ledger",
                str(ledger_path),
                "--config-hash",
                "sha256:pre-registered",
                "--out-of-time-verified",
                "--min-positive-samples",
                "9",
                "--json",
            ]
        )
    assert exc_grad.value.code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["decision"]["graduated"] is True
    assert payload["decision"]["recommended_mode"] == "enforcing"
    assert payload["metrics"]["positive_count"] == 9
    assert payload["truth_label_count"] == 9

    # 3. Invalid threshold (below floor 9) exits 2 with stderr message.
    with pytest.raises(SystemExit) as exc_bad_floor:
        cli_main(
            [
                "assurance",
                "status",
                "--ledger",
                str(ledger_path),
                "--min-positive-samples",
                "3",
            ]
        )
    assert exc_bad_floor.value.code == 2
    assert "min_positive_samples" in capsys.readouterr().err

    # 4. Duplicate evaluation subject_id exits 2 with stderr message.
    dup_path = tmp_path / "dup_eval.jsonl"
    dup_ledger = JsonlAssuranceLedger(dup_path)
    dup_ledger.append_evaluation(GateEvaluationRecord("e0da/tau#1", K3Verdict.FAIL, True))
    dup_ledger.append_evaluation(GateEvaluationRecord("e0da/tau#1", K3Verdict.PASS, False))
    with pytest.raises(SystemExit) as exc_dup:
        cli_main(["assurance", "status", "--ledger", str(dup_path)])
    assert exc_dup.value.code == 2
    assert "Duplicate subject_id" in capsys.readouterr().err

    # 5. Corrupted ledger exits 2 with line number on stderr.
    with ledger_path.open("ab") as fh:
        fh.write(b"{corrupt\n")
    with pytest.raises(SystemExit) as exc_corrupt:
        cli_main(["assurance", "status", "--ledger", str(ledger_path)])
    assert exc_corrupt.value.code == 2
    assert "line 19:" in capsys.readouterr().err
