"""Fake-port unit tests for tau.app.ci and tau.app.docs (zero gh or cue subprocesses)."""

from __future__ import annotations

from pathlib import Path

from tau.app import ci, docs
from tau.contracts.ci import TelemetryRecord
from tau.contracts.docs import GovernedDocRecord


class FakeTelemetry:
    def __init__(self, records: list[TelemetryRecord] | None = None) -> None:
        self.records = records or []
        self.fetched: list[tuple[str, int]] = []
        self.emitted: list[tuple[int, Path]] = []

    def fetch_recent_telemetry(self, repo: str, limit: int) -> list[TelemetryRecord]:
        self.fetched.append((repo, limit))
        return list(self.records)

    def emit_telemetry_event(self, root: Path, start_ms: int, output_path: Path) -> Path:
        self.emitted.append((start_ms, output_path))
        return output_path


class FakeDocsStore:
    def __init__(
        self,
        records: list[GovernedDocRecord] | None = None,
        errors: list[str] | None = None,
    ) -> None:
        self.records = records or []
        self.errors = errors or []

    def load_governed_docs(
        self, root: Path, schema_file: Path
    ) -> tuple[list[GovernedDocRecord], list[str]]:
        return list(self.records), list(self.errors)


def test_ci_stats_and_emit_forward_args_and_outcomes(tmp_path: Path) -> None:
    fake = FakeTelemetry(
        records=[
            TelemetryRecord(
                run_id="1",
                workflow="CI",
                job="check",
                tier="pr",
                outcome="success",
                duration_ms=5000,
                timestamp="2026-12-08T00:00:00Z",
            ),
            TelemetryRecord(
                run_id="2",
                workflow="CI",
                job="check",
                tier="pr",
                outcome="failure",
                duration_ms=7000,
                timestamp="2026-12-08T01:00:00Z",
            ),
        ]
    )
    table = ci.stats(fake, repo="org/custom", limit=7)
    assert fake.fetched == [("org/custom", 7)]
    assert "check" in table
    assert "50.0%" in table

    out = ci.emit(fake, tmp_path, start_ms=12345, output=".tau-cache/out.jsonl")
    assert out == tmp_path / ".tau-cache/out.jsonl"
    assert fake.emitted == [(12345, tmp_path / ".tau-cache/out.jsonl")]


def test_docs_check_validates_graph_and_index_freshness(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    doc = GovernedDocRecord(
        id="adr-0001",
        kind="adr",
        status="accepted",
        title="Test ADR",
        path="docs/adr/0001-test.md",
    )
    store = FakeDocsStore(records=[doc])

    stale_res = docs.check(store, tmp_path)
    assert stale_res.stale is True
    assert stale_res.ok is False

    idx_res = docs.index(store, tmp_path)
    assert idx_res.ok is True
    assert (tmp_path / "docs" / "INDEX.md").is_file()

    fresh_res = docs.check(store, tmp_path)
    assert fresh_res.ok is True
    assert fresh_res.stale is False

    bad_dep = GovernedDocRecord(
        id="adr-0002",
        kind="adr",
        status="accepted",
        title="Broken Dep",
        path="docs/adr/0002-bad.md",
        depends_on=("missing-dep",),
        supersedes=("missing-sup",),
    )
    graph_err = docs.check(FakeDocsStore(records=[doc, bad_dep]), tmp_path)
    assert graph_err.ok is False
    assert any("missing-dep" in e for e in graph_err.errors)
    assert any("missing-sup" in e for e in graph_err.errors)
    assert docs.index(FakeDocsStore(records=[doc, bad_dep]), tmp_path).ok is False
