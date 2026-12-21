"""Unit tests for TEP-12 Assurance Control Loop pure domain core (e0da/tau#633)."""

from __future__ import annotations

import math
from typing import cast

import pytest

from tau.domain.assurance_loop import (
    ABSTAIN,
    DIAGNOSTIC_LABEL_KINDS,
    FAIL,
    PASS,
    TRUTH_LABEL_KINDS,
    CalibrationMetrics,
    GateEvaluationRecord,
    GateMode,
    GraduationCriteria,
    K3Verdict,
    TruthLabelEvent,
    TruthLabelKind,
    compute_calibration_metrics,
    evaluate_graduation,
    ingest_truth_labels,
    k3_and,
    k3_not,
    k3_or,
)


class TestK3Logic:
    """Full truth-table and algebraic verification of Kleene K3 gating."""

    @pytest.mark.parametrize(
        ("verdict", "expected"),
        [
            (PASS, FAIL),
            (FAIL, PASS),
            (ABSTAIN, ABSTAIN),
        ],
    )
    def test_k3_not_truth_table(self, verdict: K3Verdict, expected: K3Verdict) -> None:
        assert k3_not(verdict) is expected
        assert k3_not(k3_not(verdict)) is verdict

    @pytest.mark.parametrize(
        ("left", "right", "expected"),
        [
            (PASS, PASS, PASS),
            (PASS, FAIL, FAIL),
            (PASS, ABSTAIN, ABSTAIN),
            (FAIL, PASS, FAIL),
            (FAIL, FAIL, FAIL),
            (FAIL, ABSTAIN, FAIL),
            (ABSTAIN, PASS, ABSTAIN),
            (ABSTAIN, FAIL, FAIL),
            (ABSTAIN, ABSTAIN, ABSTAIN),
        ],
    )
    def test_k3_and_full_truth_table(
        self, left: K3Verdict, right: K3Verdict, expected: K3Verdict
    ) -> None:
        assert k3_and(left, right) is expected
        assert k3_and(right, left) is expected

    @pytest.mark.parametrize(
        ("left", "right", "expected"),
        [
            (PASS, PASS, PASS),
            (PASS, FAIL, PASS),
            (PASS, ABSTAIN, PASS),
            (FAIL, PASS, PASS),
            (FAIL, FAIL, FAIL),
            (FAIL, ABSTAIN, ABSTAIN),
            (ABSTAIN, PASS, PASS),
            (ABSTAIN, FAIL, ABSTAIN),
            (ABSTAIN, ABSTAIN, ABSTAIN),
        ],
    )
    def test_k3_or_full_truth_table(
        self, left: K3Verdict, right: K3Verdict, expected: K3Verdict
    ) -> None:
        assert k3_or(left, right) is expected
        assert k3_or(right, left) is expected

    def test_k3_de_morgan_laws(self) -> None:
        for a in (PASS, FAIL, ABSTAIN):
            for b in (PASS, FAIL, ABSTAIN):
                assert k3_not(k3_and(a, b)) is k3_or(k3_not(a), k3_not(b))
                assert k3_not(k3_or(a, b)) is k3_and(k3_not(a), k3_not(b))

    def test_k3_empty_and_nary_composition(self) -> None:
        # Empty evidence is never silently treated as PASS.
        assert k3_and() is ABSTAIN
        assert k3_or() is ABSTAIN
        assert k3_and(PASS, PASS, PASS) is PASS
        assert k3_and(PASS, ABSTAIN, PASS) is ABSTAIN
        assert k3_and(PASS, ABSTAIN, FAIL) is FAIL
        assert k3_or(FAIL, FAIL, FAIL) is FAIL
        assert k3_or(FAIL, ABSTAIN, FAIL) is ABSTAIN
        assert k3_or(FAIL, ABSTAIN, PASS) is PASS

    def test_k3_string_coercion_and_invalid_verdict(self) -> None:
        assert k3_not(cast("K3Verdict", "pass")) is FAIL
        assert k3_and(cast("K3Verdict", "pass"), cast("K3Verdict", "abstain")) is ABSTAIN
        with pytest.raises(ValueError, match="Invalid K3 verdict"):
            k3_not(cast("K3Verdict", "unknown"))
        with pytest.raises(ValueError, match="Invalid K3 verdict"):
            k3_and(PASS, cast("K3Verdict", "maybe"))
        with pytest.raises(ValueError, match="Invalid K3 verdict"):
            k3_or(FAIL, cast("K3Verdict", "maybe"))


class TestTruthLabelIngestion:
    """Typed TruthLabelEvent validation and deduplication."""

    def test_truth_label_kinds_match_schema_contract(self) -> None:
        assert {
            "revert",
            "fix_pr",
            "miss_issue",
            "prod_bug",
            "human_uat",
            "review_defect_found",
        } == TRUTH_LABEL_KINDS
        assert TRUTH_LABEL_KINDS.isdisjoint(DIAGNOSTIC_LABEL_KINDS)

    def test_event_validation_rejects_invalid_fields(self) -> None:
        with pytest.raises(ValueError, match="event_id must be non-empty"):
            TruthLabelEvent("  ", "pr#1", TruthLabelKind.REVERT, "2026-12-20T00:00:00Z")
        with pytest.raises(ValueError, match="subject_id must be non-empty"):
            TruthLabelEvent("ev-1", "", TruthLabelKind.REVERT, "2026-12-20T00:00:00Z")
        with pytest.raises(ValueError, match="kind must be a TruthLabelKind"):
            TruthLabelEvent(
                "ev-1",
                "pr#1",
                cast("TruthLabelKind", "agreement_l3_l4"),
                "2026-12-20T00:00:00Z",
            )
        with pytest.raises(ValueError, match="recorded_at must be non-empty"):
            TruthLabelEvent("ev-1", "pr#1", TruthLabelKind.FIX_PR, "   ")
        for bad_propensity in (0.0, -0.1, 1.1, math.nan, math.inf):
            with pytest.raises(ValueError, match="propensity must be finite"):
                TruthLabelEvent(
                    "ev-1",
                    "pr#1",
                    TruthLabelKind.PROD_BUG,
                    "2026-12-20T00:00:00Z",
                    propensity=bad_propensity,
                )

    def test_ingest_deduplicates_incoming_and_existing_preserving_order(self) -> None:
        e1 = TruthLabelEvent("ev-1", "pr#10", TruthLabelKind.REVERT, "2026-12-20T01:00:00Z")
        e1_dup = TruthLabelEvent(
            "ev-1",
            "pr#10",
            TruthLabelKind.REVERT,
            "2026-12-20T02:00:00Z",
            source_ref="dup",
        )
        e2 = TruthLabelEvent("ev-2", "pr#10", TruthLabelKind.FIX_PR, "2026-12-20T03:00:00Z")
        e3 = TruthLabelEvent(
            "ev-3",
            "pr#11",
            TruthLabelKind.HUMAN_UAT,
            "2026-12-20T04:00:00Z",
            is_defect=False,
            propensity=0.25,
        )

        # Include a duplicate in existing as well to verify existing ledger normalization.
        result = ingest_truth_labels([e1_dup, e2, e2, e3], existing=[e1, e1_dup])
        assert result.accepted_count == 2
        assert result.duplicate_count == 2
        assert result.events == (e1, e2, e3)
        assert result.events[0].source_ref == ""


class TestCalibrationAndGraduation:
    """Calibration metrics (including zero-sample safety) and graduation gate."""

    def test_gate_evaluation_record_validation_and_string_coercion(self) -> None:
        rec = GateEvaluationRecord("pr#1", PASS, False)
        assert rec.verdict is PASS
        raw_fail = GateEvaluationRecord("pr#2", cast("K3Verdict", "fail"), True)
        raw_abstain = GateEvaluationRecord("pr#3", cast("K3Verdict", "abstain"), False)
        assert raw_fail.verdict is FAIL
        assert raw_abstain.verdict is ABSTAIN

        metrics = compute_calibration_metrics([rec, raw_fail, raw_abstain])
        assert metrics.true_positives == 1
        assert metrics.abstain_count == 1
        assert metrics.true_negatives == 1
        assert metrics.false_negatives == 0

        with pytest.raises(ValueError, match="subject_id must be non-empty"):
            GateEvaluationRecord(" ", PASS, False)
        with pytest.raises(ValueError, match="Invalid K3 verdict"):
            GateEvaluationRecord("pr#1", cast("K3Verdict", "bogus"), False)

    def test_compute_calibration_metrics_rejects_duplicate_subject_ids(self) -> None:
        records = [
            GateEvaluationRecord("pr#dup", FAIL, True),
            GateEvaluationRecord("pr#dup", FAIL, True),
        ]
        with pytest.raises(ValueError, match="Duplicate subject_id"):
            compute_calibration_metrics(records)

    def test_calibration_metrics_validation_rejects_negative_counts_and_bad_rates(self) -> None:
        with pytest.raises(ValueError, match="sample_count must be >= 0"):
            CalibrationMetrics(-1, 0, 0, 0, 0, 0, 0, 0.0, 0.0, 0.0, 0.0)
        with pytest.raises(ValueError, match="false_negative_rate must be finite"):
            CalibrationMetrics(10, 5, 5, 0, 5, 0, 0, math.nan, 0.0, 1.0, 1.0)
        with pytest.raises(ValueError, match="abstain_rate must be finite"):
            CalibrationMetrics(10, 5, 5, 0, 5, 0, 0, 0.0, 1.5, 1.0, 1.0)
        with pytest.raises(ValueError, match="precision must be finite"):
            CalibrationMetrics(10, 5, 5, 0, 5, 0, 0, 0.0, 0.0, -0.1, 1.0)
        with pytest.raises(ValueError, match="recall must be finite"):
            CalibrationMetrics(10, 5, 5, 0, 5, 0, 0, 0.0, 0.0, 1.0, math.inf)

    def test_zero_sample_metrics_are_division_by_zero_safe(self) -> None:
        metrics = compute_calibration_metrics([])
        assert metrics == CalibrationMetrics(
            sample_count=0,
            positive_count=0,
            true_positives=0,
            false_positives=0,
            true_negatives=0,
            false_negatives=0,
            abstain_count=0,
            false_negative_rate=0.0,
            abstain_rate=0.0,
            precision=0.0,
            recall=0.0,
        )

    def test_all_abstain_and_all_negative_division_safety(self) -> None:
        metrics = compute_calibration_metrics(
            [
                GateEvaluationRecord("pr#1", ABSTAIN, False),
                GateEvaluationRecord("pr#2", PASS, False),
            ]
        )
        assert metrics.sample_count == 2
        assert metrics.positive_count == 0
        assert metrics.abstain_count == 1
        assert metrics.true_negatives == 1
        assert metrics.false_negative_rate == 0.0
        assert metrics.abstain_rate == pytest.approx(0.5)
        assert metrics.precision == 0.0
        assert metrics.recall == 0.0

    def test_mixed_calibration_metrics(self) -> None:
        records = [
            GateEvaluationRecord("pr#1", FAIL, True),  # TP
            GateEvaluationRecord("pr#2", FAIL, True),  # TP
            GateEvaluationRecord("pr#3", FAIL, True),  # TP
            GateEvaluationRecord("pr#4", FAIL, False),  # FP
            GateEvaluationRecord("pr#5", PASS, False),  # TN
            GateEvaluationRecord("pr#6", PASS, False),  # TN
            GateEvaluationRecord("pr#7", PASS, True),  # FN
            GateEvaluationRecord("pr#8", ABSTAIN, True),  # ABSTAIN (defect)
            GateEvaluationRecord("pr#9", ABSTAIN, False),  # ABSTAIN (clean)
            GateEvaluationRecord("pr#10", PASS, False),  # TN
        ]
        metrics = compute_calibration_metrics(records)
        assert metrics.sample_count == 10
        assert metrics.positive_count == 5
        assert metrics.true_positives == 3
        assert metrics.false_positives == 1
        assert metrics.true_negatives == 3
        assert metrics.false_negatives == 1
        assert metrics.abstain_count == 2
        assert metrics.false_negative_rate == pytest.approx(1 / 5)
        assert metrics.abstain_rate == pytest.approx(2 / 10)
        assert metrics.precision == pytest.approx(3 / 4)
        assert metrics.recall == pytest.approx(3 / 5)

    def test_graduation_criteria_validation(self) -> None:
        with pytest.raises(ValueError, match="min_positive_samples must be >= 9"):
            GraduationCriteria(min_positive_samples=8)
        with pytest.raises(ValueError, match="max_false_negative_rate"):
            GraduationCriteria(max_false_negative_rate=-0.01)
        with pytest.raises(ValueError, match="max_abstain_rate"):
            GraduationCriteria(max_abstain_rate=0.0)
        with pytest.raises(ValueError, match="min_precision"):
            GraduationCriteria(min_precision=1.5)

    def test_advisory_stays_advisory_when_uncalibrated_or_missing_provenance(self) -> None:
        empty = compute_calibration_metrics([])
        decision = evaluate_graduation(empty)
        assert not decision.graduated
        assert decision.recommended_mode is GateMode.ADVISORY
        assert "missing_config_hash" in decision.blocking_reasons
        assert "missing_truth_label_sources" in decision.blocking_reasons
        assert "out_of_time_not_verified" in decision.blocking_reasons
        assert any(r.startswith("insufficient_positive_samples") for r in decision.blocking_reasons)
        assert any(r.startswith("precision_below_threshold") for r in decision.blocking_reasons)

    def test_evaluate_graduation_rejects_non_truth_label_kinds(self) -> None:
        empty = compute_calibration_metrics([])
        with pytest.raises(ValueError, match="truth_label_kinds must contain only TruthLabelKind"):
            evaluate_graduation(
                empty,
                config_hash="sha256:abc",
                truth_label_kinds=[
                    TruthLabelKind.REVERT,
                    cast("TruthLabelKind", "agreement_l3_l4"),
                ],
            )

    def test_graduation_succeeds_when_all_criteria_met(self) -> None:
        # 25 positives (23 TP, 2 FN -> FNR = 0.08 <= 0.10), 5 FP (precision = 23/28 = 0.821),
        # 60 TN, 10 ABSTAIN (abstain_rate = 10/100 = 0.10 <= 0.20).
        records: list[GateEvaluationRecord] = []
        records.extend(GateEvaluationRecord(f"tp-{i}", FAIL, True) for i in range(23))
        records.extend(GateEvaluationRecord(f"fn-{i}", PASS, True) for i in range(2))
        records.extend(GateEvaluationRecord(f"fp-{i}", FAIL, False) for i in range(5))
        records.extend(GateEvaluationRecord(f"tn-{i}", PASS, False) for i in range(60))
        records.extend(GateEvaluationRecord(f"ab-{i}", ABSTAIN, False) for i in range(10))

        metrics = compute_calibration_metrics(records)
        decision = evaluate_graduation(
            metrics,
            config_hash="sha256:deadbeef",
            out_of_time_verified=True,
            truth_label_kinds=[TruthLabelKind.REVERT, TruthLabelKind.PROD_BUG],
        )
        assert decision.graduated is True
        assert decision.recommended_mode is GateMode.ENFORCING
        assert decision.blocking_reasons == ()

    def test_graduation_blocks_on_fnr_and_abstain_rate_violations(self) -> None:
        # 10 positives (floor=9): 7 TP, 3 FN -> FNR = 0.30 > 0.10; 10 ABSTAIN / 20 -> 0.50 > 0.20
        records: list[GateEvaluationRecord] = []
        records.extend(GateEvaluationRecord(f"tp-{i}", FAIL, True) for i in range(7))
        records.extend(GateEvaluationRecord(f"fn-{i}", PASS, True) for i in range(3))
        records.extend(GateEvaluationRecord(f"ab-{i}", ABSTAIN, False) for i in range(10))

        metrics = compute_calibration_metrics(records)
        decision = evaluate_graduation(
            metrics,
            criteria=GraduationCriteria(min_positive_samples=9, require_out_of_time=False),
            config_hash="sha256:1234",
            truth_label_kinds=[TruthLabelKind.MISS_ISSUE],
        )
        assert decision.graduated is False
        assert decision.recommended_mode is GateMode.ADVISORY
        assert any(r.startswith("false_negative_rate_exceeded") for r in decision.blocking_reasons)
        assert any(r.startswith("abstain_rate_exceeded") for r in decision.blocking_reasons)
