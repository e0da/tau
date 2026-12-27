"""Unit tests and golden conformance suite for py/tau/domain/release_rollout.py (#780)."""

from __future__ import annotations

import json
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
    build_release_artifact,
    compare_release_versions,
    parse_release_version,
    plan_rollout_wave,
    plan_target_reconcile,
    render_rollout_summary,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_PATH = REPO_ROOT / "schemas" / "conformance" / "release_rollout" / "cases.json"


def _load_fixture_document() -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(FIXTURE_PATH.read_text(encoding="utf-8")))


def _build_policy(raw: dict[str, Any]) -> RolloutPolicySpec:
    targets: dict[str, RolloutTargetSpec] = {}
    for tid, tspec in cast(dict[str, dict[str, Any]], raw["targets"]).items():
        targets[tid] = RolloutTargetSpec(
            id=tid,
            description=str(tspec["description"]),
            kind=cast(RolloutStageKind, tspec["kind"]),
            stage=int(tspec["stage"]),
            channel=cast(RolloutChannel, tspec["channel"]),
            artifact_kind=cast(RolloutArtifactKind, tspec["artifact_kind"]),
            trust_boundary=str(tspec["trust_boundary"]),
            health_probe=str(tspec["health_probe"]),
            require_attestation=bool(tspec.get("require_attestation", True)),
        )
    return RolloutPolicySpec(
        id=str(raw["id"]),
        description=str(raw["description"]),
        trust_boundary=str(raw["trust_boundary"]),
        targets=targets,
        require_monotonic_semver=bool(raw.get("require_monotonic_semver", True)),
        auto_rollback_on_failure=bool(raw.get("auto_rollback_on_failure", True)),
        quarantine_failed_release=bool(raw.get("quarantine_failed_release", True)),
        require_prior_stage_healthy=bool(raw.get("require_prior_stage_healthy", True)),
    )


def _build_artifact(raw: dict[str, Any]) -> ReleaseArtifact:
    semver_raw = cast(list[int], raw["semver"])
    return ReleaseArtifact(
        version=str(raw["version"]),
        semver=(int(semver_raw[0]), int(semver_raw[1]), int(semver_raw[2])),
        prerelease=bool(raw["prerelease"]),
        attested=bool(raw["attested"]),
        digest=str(raw["digest"]),
    )


def _build_state(target_id: str, raw: dict[str, Any]) -> TargetRolloutState:
    return TargetRolloutState(
        target_id=target_id,
        current_release=str(raw["current_release"]),
        last_known_good=str(raw["last_known_good"]),
        healthy=bool(raw["healthy"]),
        quarantined_releases=frozenset(
            str(v) for v in cast(list[str], raw.get("quarantined_releases", []))
        ),
    )


def _assert_state_matches(actual: TargetRolloutState, expected: dict[str, Any]) -> None:
    assert actual.current_release == expected["current_release"]
    assert actual.last_known_good == expected["last_known_good"]
    assert actual.healthy is expected["healthy"]
    assert actual.quarantined_releases == frozenset(expected["quarantined_releases"])


_DOC = _load_fixture_document()
_DEFAULT_POLICY = _build_policy(cast(dict[str, Any], _DOC["default_policy"]))
_CASES = cast(list[dict[str, Any]], _DOC["cases"])


def test_conformance_fixture_has_at_least_20_cases() -> None:
    assert len(_CASES) >= 20
    ids = [str(case["id"]) for case in _CASES]
    assert len(ids) == len(set(ids)), "duplicate conformance case IDs"


@pytest.mark.parametrize("case", _CASES, ids=[str(c["id"]) for c in _CASES])
def test_release_rollout_golden_conformance(case: dict[str, Any]) -> None:
    policy = _build_policy(case["policy"]) if "policy" in case else _DEFAULT_POLICY
    kind = str(case["kind"])
    expected = cast(dict[str, Any], case["expected"])

    if kind == "wave":
        release = _build_artifact(cast(dict[str, Any], case["release"]))
        states = {
            tid: _build_state(tid, raw_state)
            for tid, raw_state in cast(dict[str, dict[str, Any]], case["states"]).items()
        }
        plan = plan_rollout_wave(policy, release, states)
        assert list(plan.blocked_stages) == expected["blocked_stages"]
        actual_actions = {d.target_id: d.action for d in plan.decisions}
        assert actual_actions == expected["actions"]
        for tid, exp_state in cast(
            dict[str, dict[str, Any]], expected.get("next_states", {})
        ).items():
            decision = next(d for d in plan.decisions if d.target_id == tid)
            _assert_state_matches(decision.next_state, exp_state)
        assert plan.summary == render_rollout_summary(plan)
    elif kind == "target":
        release = _build_artifact(cast(dict[str, Any], case["release"]))
        states = {
            tid: _build_state(tid, raw_state)
            for tid, raw_state in cast(dict[str, dict[str, Any]], case["states"]).items()
        }
        decision = plan_target_reconcile(policy, str(case["target_id"]), release, states)
        assert decision.action == expected["action"]
        assert decision.target_release == expected["target_release"]
        assert decision.reasons
    elif kind == "probe":
        target_id = str(case["target_id"])
        state = _build_state(target_id, cast(dict[str, Any], case["state"]))
        decision = apply_probe_outcome(
            target_id,
            str(case["attempted_release"]),
            state,
            probe_passed=bool(case["probe_passed"]),
        )
        assert decision.action == expected["action"]
        assert decision.target_release == expected["target_release"]
        _assert_state_matches(decision.next_state, cast(dict[str, Any], expected["next_state"]))
    else:  # pragma: no cover
        pytest.fail(f"unknown conformance case kind: {kind}")


def test_parse_and_compare_release_versions() -> None:
    p1 = parse_release_version("1.2.3")
    assert p1.version == "1.2.3"
    assert p1.semver == (1, 2, 3)
    assert p1.prerelease is False

    p2 = parse_release_version("v1.2.3-rc.1")
    assert p2.version == "1.2.3-rc.1"
    assert p2.semver == (1, 2, 3)
    assert p2.prerelease is True
    assert p2.prerelease_identifiers == ("rc", "1")

    p3 = parse_release_version("tau/v1.2.3-rc.2")
    assert p3.version == "1.2.3-rc.2"
    assert p3.prerelease is True

    # SemVer ordering: major/minor/patch, prerelease < stable, numeric < alpha, length
    assert compare_release_versions(p1, parse_release_version("1.2.3")) == 0
    assert compare_release_versions(parse_release_version("1.2.0"), p1) == -1
    assert compare_release_versions(p1, parse_release_version("1.2.0")) == 1
    assert compare_release_versions(p2, p1) == -1
    assert compare_release_versions(p1, p2) == 1
    assert compare_release_versions(p2, p3) == -1
    assert compare_release_versions(p3, p2) == 1
    assert (
        compare_release_versions(
            parse_release_version("1.2.3-rc.2"),
            parse_release_version("1.2.3-rc.10"),
        )
        < 0
    )
    assert (
        compare_release_versions(
            parse_release_version("1.2.3-rc.10"),
            parse_release_version("1.2.3-rc.2"),
        )
        > 0
    )
    assert compare_release_versions(p2, parse_release_version("1.2.3-rc.1")) == 0
    assert (
        compare_release_versions(
            parse_release_version("1.2.3-1"),
            parse_release_version("1.2.3-alpha"),
        )
        == -1
    )
    assert (
        compare_release_versions(
            parse_release_version("1.2.3-alpha"),
            parse_release_version("1.2.3-1"),
        )
        == 1
    )
    assert (
        compare_release_versions(
            parse_release_version("1.2.3-alpha"),
            parse_release_version("1.2.3-beta"),
        )
        == -1
    )
    assert (
        compare_release_versions(
            parse_release_version("1.2.3-beta"),
            parse_release_version("1.2.3-alpha"),
        )
        == 1
    )
    assert (
        compare_release_versions(
            parse_release_version("1.2.3-rc.1"),
            parse_release_version("1.2.3-rc.1.0"),
        )
        == -1
    )
    assert (
        compare_release_versions(
            parse_release_version("1.2.3-rc.1.0"),
            parse_release_version("1.2.3-rc.1"),
        )
        == 1
    )


@pytest.mark.parametrize(
    "bad_version",
    [
        "",
        "1.2",
        "01.2.3",
        "1.2.3+build.1",
        "1.2.3-",
        "1.2.3-rc.",
        "1.2.3-rc.01",
        " 1.2.3",
        "vv1.2.3",
        "tau/1.2.3",
        "1.2.3\n",
        "tau/v1.2.3\n",
        "1.2.3-rc.1\n",
    ],
)
def test_parse_release_version_rejects_malformed(bad_version: str) -> None:
    with pytest.raises(ValueError):
        parse_release_version(bad_version)


def test_build_release_artifact_helper() -> None:
    artifact = build_release_artifact("tau/v2.0.0-rc.1", attested=True, digest="sha256:abc")
    assert artifact == ReleaseArtifact(
        version="2.0.0-rc.1",
        semver=(2, 0, 0),
        prerelease=True,
        attested=True,
        digest="sha256:abc",
    )


def test_release_artifact_validation_edge_cases() -> None:
    states = {
        "target.control_plane_journal": TargetRolloutState(
            target_id="target.control_plane_journal",
            current_release="1.0.0",
            last_known_good="1.0.0",
            healthy=True,
            quarantined_releases=frozenset({"corrupt-entry"}),
        )
    }

    bad_semver = ReleaseArtifact("1.1.0", (9, 9, 9), False, True, "sha256:1")
    d1 = plan_target_reconcile(_DEFAULT_POLICY, "target.control_plane_journal", bad_semver, states)
    assert d1.action == "reject"
    assert "semver mismatch" in d1.reasons[0]

    bad_pre = ReleaseArtifact("1.1.0", (1, 1, 0), True, True, "sha256:1")
    d2 = plan_target_reconcile(_DEFAULT_POLICY, "target.control_plane_journal", bad_pre, states)
    assert d2.action == "reject"
    assert "prerelease flag mismatch" in d2.reasons[0]

    # Invalid version inside target state fails closed.
    bad_state = {
        "target.control_plane_journal": TargetRolloutState(
            target_id="target.control_plane_journal",
            current_release="bad",
            last_known_good="1.0.0",
            healthy=True,
        )
    }
    good_rel = build_release_artifact("1.1.0", attested=True, digest="sha256:1")
    d3 = plan_target_reconcile(_DEFAULT_POLICY, "target.control_plane_journal", good_rel, bad_state)
    assert d3.action == "reject"
    assert "invalid rollout state version" in d3.reasons[0]

    # Non-semver entry in quarantined_releases is preserved without crashing.
    d4 = plan_target_reconcile(_DEFAULT_POLICY, "target.control_plane_journal", good_rel, states)
    assert d4.action == "advance"
    assert "corrupt-entry" in d4.next_state.quarantined_releases

    # Trailing newline in release version cannot bypass quarantine.
    quarantined_states = {
        "target.control_plane_journal": TargetRolloutState(
            target_id="target.control_plane_journal",
            current_release="1.0.0",
            last_known_good="1.0.0",
            healthy=True,
            quarantined_releases=frozenset({"1.1.0"}),
        )
    }
    newline_rel = ReleaseArtifact("1.1.0\n", (1, 1, 0), False, True, "sha256:1")
    d5 = plan_target_reconcile(
        _DEFAULT_POLICY, "target.control_plane_journal", newline_rel, quarantined_states
    )
    assert d5.action == "reject"
    assert "malformed SemVer" in d5.reasons[0]

    # Mismatched TargetRolloutState.target_id vs dict key fails closed with reject.
    mismatched_state = {
        "target.control_plane_journal": TargetRolloutState(
            target_id="target.other",
            current_release="1.0.0",
            last_known_good="1.0.0",
            healthy=True,
        )
    }
    d6 = plan_target_reconcile(
        _DEFAULT_POLICY, "target.control_plane_journal", good_rel, mismatched_state
    )
    assert d6.action == "reject"
    assert "does not match" in d6.reasons[0]


def test_monotonic_equal_lkg_when_current_differs_and_non_monotonic_policy() -> None:
    # Target healthy on 1.2.0 with LKG 1.1.0: requesting 1.1.0 does not strictly advance LKG.
    states = {
        "target.control_plane_journal": TargetRolloutState(
            target_id="target.control_plane_journal",
            current_release="1.2.0",
            last_known_good="1.1.0",
            healthy=True,
        )
    }
    rel_110 = build_release_artifact("1.1.0", attested=True, digest="sha256:110")
    d_reject = plan_target_reconcile(
        _DEFAULT_POLICY, "target.control_plane_journal", rel_110, states
    )
    assert d_reject.action == "reject"
    assert "does not strictly advance" in d_reject.reasons[0]

    # With monotonic + prior-stage checks disabled, stage 2 can advance directly.
    relaxed = RolloutPolicySpec(
        id="rollout_policy.relaxed",
        description="Relaxed policy for branch coverage.",
        trust_boundary="boundary.primary",
        targets=_DEFAULT_POLICY.targets,
        require_monotonic_semver=False,
        require_prior_stage_healthy=False,
    )
    stage2_states = {
        "target.fleet_workstation_cli": TargetRolloutState(
            target_id="target.fleet_workstation_cli",
            current_release="1.2.0",
            last_known_good="1.2.0",
            healthy=True,
        )
    }
    d_adv = plan_target_reconcile(relaxed, "target.fleet_workstation_cli", rel_110, stage2_states)
    assert d_adv.action == "advance"


def test_prior_stage_missing_state_invalid_state_and_probing_newer_release() -> None:
    rel_110 = build_release_artifact("1.1.0", attested=True, digest="sha256:110")

    # Missing stage-1 state holds stage 2.
    only_stage2 = {
        "target.fleet_workstation_cli": TargetRolloutState(
            target_id="target.fleet_workstation_cli",
            current_release="1.0.0",
            last_known_good="1.0.0",
            healthy=True,
        )
    }
    d_missing = plan_target_reconcile(
        _DEFAULT_POLICY, "target.fleet_workstation_cli", rel_110, only_stage2
    )
    assert d_missing.action == "hold"
    assert "missing state" in d_missing.reasons[0]

    # Invalid version in stage-1 state holds stage 2.
    bad_stage1 = {
        "target.control_plane_journal": TargetRolloutState(
            target_id="target.control_plane_journal",
            current_release="oops",
            last_known_good="1.1.0",
            healthy=True,
        ),
        "target.fleet_workstation_cli": TargetRolloutState(
            target_id="target.fleet_workstation_cli",
            current_release="1.0.0",
            last_known_good="1.0.0",
            healthy=True,
        ),
    }
    d_invalid = plan_target_reconcile(
        _DEFAULT_POLICY, "target.fleet_workstation_cli", rel_110, bad_stage1
    )
    assert d_invalid.action == "hold"
    assert "invalid version state" in d_invalid.reasons[0]

    # Mismatched target_id in stage-1 state holds stage 2.
    mismatched_stage1 = {
        "target.control_plane_journal": TargetRolloutState(
            target_id="target.wrong",
            current_release="1.1.0",
            last_known_good="1.1.0",
            healthy=True,
        ),
        "target.fleet_workstation_cli": TargetRolloutState(
            target_id="target.fleet_workstation_cli",
            current_release="1.0.0",
            last_known_good="1.0.0",
            healthy=True,
        ),
    }
    d_mismatched_prior = plan_target_reconcile(
        _DEFAULT_POLICY, "target.fleet_workstation_cli", rel_110, mismatched_stage1
    )
    assert d_mismatched_prior.action == "hold"
    assert "mismatched state target_id" in d_mismatched_prior.reasons[0]

    # Stage 1 already committed 1.1.0 as LKG and is now probing 1.2.0 -> stage 2 may pull 1.1.0.
    probing_newer = {
        "target.control_plane_journal": TargetRolloutState(
            target_id="target.control_plane_journal",
            current_release="1.2.0",
            last_known_good="1.1.0",
            healthy=False,
        ),
        "target.fleet_workstation_cli": TargetRolloutState(
            target_id="target.fleet_workstation_cli",
            current_release="1.0.0",
            last_known_good="1.0.0",
            healthy=True,
        ),
    }
    d_allowed = plan_target_reconcile(
        _DEFAULT_POLICY, "target.fleet_workstation_cli", rel_110, probing_newer
    )
    assert d_allowed.action == "advance"


def test_apply_probe_outcome_edge_cases() -> None:
    state = TargetRolloutState(
        target_id="target.control_plane_journal",
        current_release="1.0.0",
        last_known_good="1.0.0",
        healthy=True,
    )

    # Mismatched target_id fails closed.
    d_mismatch = apply_probe_outcome("target.other", "1.1.0", state, probe_passed=True)
    assert d_mismatch.action == "reject"

    # Malformed version fails closed.
    d_bad = apply_probe_outcome(
        "target.control_plane_journal", "not-semver", state, probe_passed=True
    )
    assert d_bad.action == "reject"

    # Already healthy on committed LKG -> noop.
    d_noop = apply_probe_outcome("target.control_plane_journal", "1.0.0", state, probe_passed=True)
    assert d_noop.action == "noop"

    # Prefixed current_release compares equal to normalized attempted_release -> noop.
    prefixed_state = TargetRolloutState(
        target_id="target.control_plane_journal",
        current_release="v1.0.0",
        last_known_good="1.0.0",
        healthy=True,
    )
    d_prefixed_noop = apply_probe_outcome(
        "target.control_plane_journal", "1.0.0", prefixed_state, probe_passed=True
    )
    assert d_prefixed_noop.action == "noop"

    # Malformed current_release in probe state fails closed.
    bad_current_state = TargetRolloutState(
        target_id="target.control_plane_journal",
        current_release="not-semver",
        last_known_good="1.0.0",
        healthy=True,
    )
    d_bad_current = apply_probe_outcome(
        "target.control_plane_journal", "1.1.0", bad_current_state, probe_passed=True
    )
    assert d_bad_current.action == "reject"

    # Failing probe on LKG itself rolls back without quarantining LKG or falsely claiming so.
    d_lkg_fail = apply_probe_outcome(
        "target.control_plane_journal", "1.0.0", state, probe_passed=False
    )
    assert d_lkg_fail.action == "rollback"
    assert "1.0.0" not in d_lkg_fail.next_state.quarantined_releases
    assert "without quarantining" in d_lkg_fail.reasons[0]
    assert "and quarantined" not in d_lkg_fail.reasons[0]


def test_plan_rollout_wave_empty_policy_summary() -> None:
    empty_policy = RolloutPolicySpec(
        id="rollout_policy.empty",
        description="Empty policy",
        trust_boundary="boundary.primary",
        targets={},
    )
    rel = build_release_artifact("1.1.0", attested=True, digest="sha256:1")
    plan = plan_rollout_wave(empty_policy, rel, {})
    assert plan.decisions == ()
    assert plan.blocked_stages == ()
    assert "no_targets" in plan.summary
