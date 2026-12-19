"""Conformance suite for ClassificationTelemetry drivers and fakes."""

from __future__ import annotations

from pathlib import Path

from tau.contracts.classification import CacheScope
from tau.contracts.classification_telemetry import (
    ClassificationRecord,
    ClassificationTelemetry,
    OutcomeRecord,
)


class ClassificationTelemetryConformance:
    def open(self, root: Path) -> ClassificationTelemetry:
        raise NotImplementedError

    def test_scope_isolation_for_records_and_outcomes(self, tmp_path: Path) -> None:
        store = self.open(tmp_path)
        pub = CacheScope("public")
        priv = CacheScope("private:demo")
        rec = ClassificationRecord(
            record_id="r1",
            recorded_at="2026-12-19T00:00:00Z",
            content_hash="abc",
            artifact_ref="repo#1:file.py",
            task_name="risk",
            question_kind="choice",
            model="test-model",
            model_version="v1",
            server_build="b1",
            debias=False,
            probabilities={"low": 0.9, "high": 0.1},
            predicted_label="low",
            raw_label="low",
            confidence=0.9,
            abstained=False,
            route="auto_accept",
            route_reasons=(),
            latency_ms=10,
            cache_scope=pub,
        )
        out = OutcomeRecord(
            outcome_id="o1",
            recorded_at="2026-12-19T00:01:00Z",
            content_hash="abc",
            artifact_ref="repo#1:file.py",
            task_name="risk",
            observed_label="low",
            source="manual_correction",
            provenance="test",
            cache_scope=pub,
        )
        store.append_classification(rec)
        store.append_outcome(out)
        assert store.read_classifications(pub) == (rec,)
        assert store.read_classifications(priv) == ()
        assert store.read_outcomes(pub) == (out,)
        assert store.read_outcomes(priv) == ()
