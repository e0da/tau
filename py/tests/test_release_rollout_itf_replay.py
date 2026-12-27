"""Behavioral Quint ITF trace-replay driver binding Model 0027 to release_rollout.py (#780)."""

from __future__ import annotations

import copy
import subprocess
import tempfile
from pathlib import Path
from typing import Any, cast

import pytest

from tau.contracts.system_model import (
    RolloutArtifactKind,
    RolloutChannel,
    RolloutPolicySpec,
    RolloutStageKind,
    RolloutTargetSpec,
)
from tau.domain.release_rollout import (
    ReleaseArtifact,
    TargetRolloutState,
    apply_probe_outcome,
    plan_rollout_wave,
    plan_target_reconcile,
)
from tau.testing.itf_replay import ItfTrace, load_itf_trace, run_quint_itf

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_FILE = REPO_ROOT / "models" / "release_rollout" / "release_rollout.qnt"
QUINT_WARMUP_SPECS = (MODEL_FILE,)

_TARGET_META: dict[str, tuple[RolloutStageKind, RolloutArtifactKind, str]] = {
    "target.control_plane_journal": (
        "control_plane",
        "container_image",
        "http_ready_and_journal_migrations_ok",
    ),
    "target.fleet_workstation_cli": (
        "fleet_host",
        "cli_bundle",
        "cli_self_check_and_control_plane_ping_ok",
    ),
    "target.downstream_overlay_pin": (
        "overlay_pin",
        "overlay_pin_pr",
        "overlay_ci_and_smoke_probe_ok",
    ),
}


def _version_str(ver: int, releases: dict[int, dict[str, Any]]) -> str:
    rec = releases[ver]
    if str(rec["channel"]) == "prerelease":
        return f"1.{ver}.0-rc.1"
    return f"1.{ver}.0"


def _artifact_from_model(ver: int, releases: dict[int, dict[str, Any]]) -> ReleaseArtifact:
    rec = releases[ver]
    prerelease = str(rec["channel"]) == "prerelease"
    return ReleaseArtifact(
        version=_version_str(ver, releases),
        semver=(1, ver, 0),
        prerelease=prerelease,
        attested=bool(rec["attested"]),
        digest=f"sha256:model0027-v{ver}",
    )


def _policy_from_targets(targets: dict[str, dict[str, Any]]) -> RolloutPolicySpec:
    specs: dict[str, RolloutTargetSpec] = {}
    for tid, t in targets.items():
        kind, artifact_kind, probe = _TARGET_META[tid]
        specs[tid] = RolloutTargetSpec(
            id=tid,
            description=f"Model 0027 target {tid}",
            kind=kind,
            stage=int(t["stage"]),
            channel=cast(RolloutChannel, str(t["channel"])),
            artifact_kind=artifact_kind,
            trust_boundary="boundary.primary",
            health_probe=probe,
            require_attestation=bool(t["require_attestation"]),
        )
    return RolloutPolicySpec(
        id="rollout_policy.model_0027",
        description="Model 0027 3-stage pull-reconciled fleet rollout policy",
        trust_boundary="boundary.primary",
        targets=specs,
        require_monotonic_semver=True,
        auto_rollback_on_failure=True,
        quarantine_failed_release=True,
        require_prior_stage_healthy=True,
    )


def _states_from_model(
    targets: dict[str, dict[str, Any]],
    releases: dict[int, dict[str, Any]],
) -> dict[str, TargetRolloutState]:
    result: dict[str, TargetRolloutState] = {}
    for tid, t in targets.items():
        active_ver = int(t["active_version"])
        lkg_ver = int(t["lkg_version"])
        quarantined_vers = [int(v) for v in cast(list[int], t["quarantined"])]
        result[tid] = TargetRolloutState(
            target_id=tid,
            current_release=_version_str(active_ver, releases),
            last_known_good=_version_str(lkg_ver, releases),
            healthy=bool(t["healthy"]),
            quarantined_releases=frozenset(_version_str(v, releases) for v in quarantined_vers),
        )
    return result


def _model_prior_stages_healthy(
    targets: dict[str, dict[str, Any]],
    my_stage: int,
    ver: int,
) -> bool:
    return all(
        int(other["lkg_version"]) >= ver
        and ver not in {int(q) for q in cast(list[int], other["quarantined"])}
        for other in targets.values()
        if int(other["stage"]) < my_stage
    )


def _model_can_pull(
    releases: dict[int, dict[str, Any]],
    targets: dict[str, dict[str, Any]],
    tid: str,
    ver: int,
) -> bool:
    t = targets[tid]
    rel = releases.get(ver)
    if rel is None:
        return False
    quarantined = {int(q) for q in cast(list[int], t["quarantined"])}
    channel_ok = str(t["channel"]) != "stable" or str(rel["channel"]) == "stable"
    attested_ok = not bool(t["require_attestation"]) or bool(rel["attested"])
    return (
        int(t["pending_version"]) == 0
        and bool(t["healthy"])
        and ver > int(t["lkg_version"])
        and ver not in quarantined
        and channel_ok
        and attested_ok
        and _model_prior_stages_healthy(targets, int(t["stage"]), ver)
    )


def _assert_state_eligibility_parity(
    state: dict[str, Any],
    step_idx: int,
) -> None:
    releases = {int(k): v for k, v in cast(dict[Any, dict[str, Any]], state["releases"]).items()}
    targets = cast(dict[str, dict[str, Any]], state["targets"])
    policy = _policy_from_targets(targets)
    py_states = _states_from_model(targets, releases)

    for ver in sorted(releases):
        artifact = _artifact_from_model(ver, releases)
        wave = plan_rollout_wave(policy, artifact, py_states)
        wave_by_tid = {d.target_id: d for d in wave.decisions}

        for tid in sorted(targets):
            expected_advance = _model_can_pull(releases, targets, tid, ver)
            decision = plan_target_reconcile(policy, tid, artifact, py_states)
            assert decision == wave_by_tid[tid], (
                f"step {step_idx} tid={tid} ver={ver}: wave and target reconcile diverged"
            )
            assert (decision.action == "advance") is expected_advance, (
                f"step {step_idx} tid={tid} ver={ver}: "
                f"model_can_pull={expected_advance}, python={decision.action} "
                f"reasons={decision.reasons}"
            )


def _assert_transition_parity(
    prev_state: dict[str, Any],
    curr_state: dict[str, Any],
    step_idx: int,
    stats: dict[str, int],
) -> None:
    prev_releases = {
        int(k): v for k, v in cast(dict[Any, dict[str, Any]], prev_state["releases"]).items()
    }
    curr_releases = {
        int(k): v for k, v in cast(dict[Any, dict[str, Any]], curr_state["releases"]).items()
    }
    prev_targets = cast(dict[str, dict[str, Any]], prev_state["targets"])
    curr_targets = cast(dict[str, dict[str, Any]], curr_state["targets"])

    policy = _policy_from_targets(prev_targets)
    prev_py = _states_from_model(prev_targets, prev_releases)
    curr_py = _states_from_model(curr_targets, curr_releases)

    if len(curr_releases) > len(prev_releases):
        stats["publishes"] += 1

    for tid in sorted(prev_targets):
        pt = prev_targets[tid]
        ct = curr_targets[tid]
        if pt == ct:
            continue

        prev_pending = int(pt["pending_version"])
        curr_pending = int(ct["pending_version"])

        if prev_pending == 0 and curr_pending > 0:
            stats["pulls"] += 1
            artifact = _artifact_from_model(curr_pending, prev_releases)
            decision = plan_target_reconcile(policy, tid, artifact, prev_py)
            assert decision.action == "advance", (
                f"step {step_idx} pull_switch_candidate({tid}, {curr_pending}) "
                f"disagreed: {decision}"
            )
            assert decision.next_state == curr_py[tid], (
                f"step {step_idx} pull_switch_candidate next_state mismatch: "
                f"python={decision.next_state} model={curr_py[tid]}"
            )
        elif prev_pending > 0 and curr_pending == 0:
            attempted = _version_str(prev_pending, prev_releases)
            if int(ct["lkg_version"]) == prev_pending:
                stats["commits"] += 1
                decision = apply_probe_outcome(tid, attempted, prev_py[tid], probe_passed=True)
                assert decision.action == "advance", (
                    f"step {step_idx} probe_pass_commit({tid}) disagreed: {decision}"
                )
                assert decision.next_state == curr_py[tid], (
                    f"step {step_idx} probe_pass_commit next_state mismatch: "
                    f"python={decision.next_state} model={curr_py[tid]}"
                )
            else:
                stats["rollbacks"] += 1
                decision = apply_probe_outcome(tid, attempted, prev_py[tid], probe_passed=False)
                assert decision.action == "rollback", (
                    f"step {step_idx} probe_fail_rollback({tid}) disagreed: {decision}"
                )
                assert decision.next_state == curr_py[tid], (
                    f"step {step_idx} probe_fail_rollback next_state mismatch: "
                    f"python={decision.next_state} model={curr_py[tid]}"
                )
        else:  # pragma: no cover
            pytest.fail(f"step {step_idx} unexpected target transition for {tid}: {pt} -> {ct}")


def replay_release_rollout_trace(states: tuple[dict[str, Any], ...]) -> dict[str, int]:
    """Replay every state and transition of a Model 0027 ITF trace against release_rollout.py."""
    stats = {"states": 0, "publishes": 0, "pulls": 0, "commits": 0, "rollbacks": 0}
    prev_state: dict[str, Any] | None = None

    for step_idx, state in enumerate(states):
        _assert_state_eligibility_parity(state, step_idx)
        if prev_state is not None:
            _assert_transition_parity(prev_state, state, step_idx, stats)
        prev_state = state
        stats["states"] += 1

    return stats


def _run_quint_witness_itf(invariant_expr: str, *, seed: int = 19) -> ItfTrace:
    """Run Quint to capture a live ITF witness trace violating ``invariant_expr``."""
    with tempfile.TemporaryDirectory(prefix="tau-0027-itf-") as tmpdir:
        out_path = Path(tmpdir) / "witness.itf.json"
        cmd = [
            "quint",
            "run",
            "--backend=rust",
            f"--out-itf={out_path}",
            "--max-samples=2000",
            "--max-steps=50",
            f"--seed={seed}",
            f"--invariant={invariant_expr}",
            str(MODEL_FILE),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        assert proc.returncode != 0 and out_path.is_file(), (
            f"expected Quint witness trace for {invariant_expr!r}, exit={proc.returncode}\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        )
        return load_itf_trace(out_path)


@pytest.mark.parametrize("seed", [3, 7, 11, 19, 29])
def test_release_rollout_seeded_itf_replay(seed: int) -> None:
    trace = run_quint_itf(MODEL_FILE, max_samples=1, max_steps=60, seed=seed)
    assert len(trace.states) > 1
    stats = replay_release_rollout_trace(trace.states)
    assert stats["states"] == len(trace.states)


@pytest.mark.parametrize(
    ("scenario_id", "witness_invariant"),
    [
        (
            "full_three_stage_convergence",
            'targets.get("target.downstream_overlay_pin").lkg_version < 2',
        ),
        (
            "stage1_rollback_and_quarantine",
            'targets.get("target.control_plane_journal").quarantined.size() == 0',
        ),
        (
            "quarantined_release_superseded_by_newer_commit",
            (
                'not(targets.get("target.control_plane_journal").quarantined.size() >= 1 '
                'and targets.get("target.control_plane_journal").lkg_version >= 3)'
            ),
        ),
        (
            "stage2_rollback_and_quarantine",
            'targets.get("target.fleet_workstation_cli").quarantined.size() == 0',
        ),
    ],
)
def test_release_rollout_witness_itf_replay(
    scenario_id: str,
    witness_invariant: str,
) -> None:
    trace = _run_quint_witness_itf(witness_invariant, seed=19)
    stats = replay_release_rollout_trace(trace.states)
    assert stats["pulls"] >= 1, f"[{scenario_id}] expected at least one pull_switch_candidate"
    if "rollback" in scenario_id or "quarantine" in scenario_id:
        assert stats["rollbacks"] >= 1, f"[{scenario_id}] expected at least one rollback"
    if "convergence" in scenario_id or "commit" in scenario_id:
        assert stats["commits"] >= 1, f"[{scenario_id}] expected at least one probe commit"


def test_release_rollout_itf_replay_fails_loudly_on_mutated_state() -> None:
    trace = _run_quint_witness_itf(
        'targets.get("target.fleet_workstation_cli").lkg_version < 2',
        seed=19,
    )
    mutated = [copy.deepcopy(s) for s in trace.states]
    # Corrupt stage 2 pull by rewinding stage 1 LKG to v1 while stage 2 advances.
    target_pair: tuple[dict[str, Any], dict[str, Any]] | None = None
    for idx in range(len(mutated) - 1):
        prev_f = mutated[idx]["targets"]["target.fleet_workstation_cli"]
        curr_f = mutated[idx + 1]["targets"]["target.fleet_workstation_cli"]
        if int(prev_f["pending_version"]) == 0 and int(curr_f["pending_version"]) > 0:
            for step in (mutated[idx], mutated[idx + 1]):
                step["targets"]["target.control_plane_journal"]["lkg_version"] = 1
                step["targets"]["target.control_plane_journal"]["active_version"] = 1
            target_pair = (mutated[idx], mutated[idx + 1])
            break
    assert target_pair is not None
    with pytest.raises(AssertionError):
        replay_release_rollout_trace(target_pair)
