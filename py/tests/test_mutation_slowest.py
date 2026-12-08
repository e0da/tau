"""Tests for per-test durations in run JSONL and --slowest N ranking."""

from __future__ import annotations

from tau.domain.mutation import rank_slow_tests


def test_rank_slow_tests_orders_descending_and_suggests_scopes() -> None:
    durations = {"t_fast": 0.005, "t_mid": 0.12, "t_slow": 0.85}
    fixtures = {"t_fast": ("tmp_path",), "t_mid": ("db",), "t_slow": ("nats_cluster",)}
    ranked = rank_slow_tests(durations, fixtures, limit=2)
    assert [s.nodeid for s in ranked] == ["t_slow", "t_mid"]
    assert ranked[0].suggested_scope == "session"
    assert ranked[1].suggested_scope == "module"
