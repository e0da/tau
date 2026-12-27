"""Tests for rollout application use cases, CommandRolloutExecutor, and GhReleaseSource (#780)."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from tau.adapters.rollout_runner import (
    CallbackRolloutExecutor,
    CommandRolloutExecutor,
    DryRunRolloutExecutor,
    GhReleaseSource,
)
from tau.app.rollout import (
    create as rollout_seed,
)
from tau.app.rollout import (
    plan as rollout_plan,
)
from tau.app.rollout import (
    status as rollout_status,
)
from tau.app.rollout import (
    sync as rollout_reconcile,
)
from tau.contracts.rollout import ExecutionOutcome, RolloutError, TargetRolloutState
from tau.contracts.system_model import (
    ExtractedFact,
    RolloutPolicySpec,
    RolloutTargetSpec,
    SystemModel,
)
from tau.domain.release_rollout import build_release_artifact

POLICY_ID = "rollout_policy.default_managed"
T_STAGE1 = "target.control_plane_journal"
T_STAGE2 = "target.fleet_workstation_cli"
T_STAGE3 = "target.downstream_overlay_pin"


def _sample_policy() -> RolloutPolicySpec:
    return RolloutPolicySpec(
        id=POLICY_ID,
        description="Default staged rollout policy",
        trust_boundary="boundary.primary",
        require_monotonic_semver=True,
        auto_rollback_on_failure=True,
        quarantine_failed_release=True,
        require_prior_stage_healthy=True,
        targets={
            T_STAGE1: RolloutTargetSpec(
                id=T_STAGE1,
                description="Stage 1 control plane",
                kind="control_plane",
                stage=1,
                channel="stable",
                artifact_kind="container_image",
                trust_boundary="boundary.primary",
                health_probe="http_ready",
                require_attestation=True,
            ),
            T_STAGE2: RolloutTargetSpec(
                id=T_STAGE2,
                description="Stage 2 fleet CLI",
                kind="fleet_host",
                stage=2,
                channel="stable",
                artifact_kind="cli_bundle",
                trust_boundary="boundary.primary",
                health_probe="cli_doctor",
                require_attestation=True,
            ),
            T_STAGE3: RolloutTargetSpec(
                id=T_STAGE3,
                description="Stage 3 overlay pin",
                kind="overlay_pin",
                stage=3,
                channel="stable",
                artifact_kind="overlay_pin_pr",
                trust_boundary="boundary.primary",
                health_probe="overlay_check",
                require_attestation=True,
            ),
        },
    )


class _FakeSystemModelPort:
    def __init__(self, policy: RolloutPolicySpec | None = None) -> None:
        self._model = SystemModel(
            rollout_policies={policy.id: policy} if policy is not None else {}
        )

    def load_model(self, repo_root: Path | None = None) -> SystemModel:
        return self._model

    def extract_facts(
        self,
        model: SystemModel,
        repo_root: Path | None = None,
    ) -> tuple[ExtractedFact, ...]:
        return ()


class _InMemoryRolloutStore:
    def __init__(self) -> None:
        self.states: dict[str, dict[str, TargetRolloutState]] = {}
        self.save_count = 0

    def load_states(self, policy_id: str) -> dict[str, TargetRolloutState]:
        return dict(self.states.get(policy_id, {}))

    def save_state(self, policy_id: str, state: TargetRolloutState) -> None:
        self.states.setdefault(policy_id, {})[state.target_id] = state
        self.save_count += 1


def _seed_all(model_port: _FakeSystemModelPort, store: _InMemoryRolloutStore, version: str) -> None:
    for target_id in (T_STAGE1, T_STAGE2, T_STAGE3):
        rc = rollout_seed(POLICY_ID, target_id, version, system_model=model_port, store=store)
        assert rc == 0


def test_seed_status_and_plan(capsys: pytest.CaptureFixture[str]) -> None:
    model_port = _FakeSystemModelPort(_sample_policy())
    store = _InMemoryRolloutStore()

    assert (
        rollout_seed(
            POLICY_ID, T_STAGE1, "v1.0.0", system_model=model_port, store=store, as_json=True
        )
        == 0
    )
    seeded_out = json.loads(capsys.readouterr().out)
    assert seeded_out["seeded"]["current_release"] == "1.0.0"
    assert seeded_out["seeded"]["healthy"] is True

    # Unknown target and malformed SemVer fail closed
    assert (
        rollout_seed(POLICY_ID, "target.nope", "1.0.0", system_model=model_port, store=store) == 1
    )
    assert (
        rollout_seed(POLICY_ID, T_STAGE1, "not-semver", system_model=model_port, store=store) == 1
    )
    assert (
        rollout_seed("policy.unknown", T_STAGE1, "1.0.0", system_model=model_port, store=store) == 1
    )
    capsys.readouterr()

    assert rollout_status(POLICY_ID, system_model=model_port, store=store, as_json=True) == 0
    status_out = json.loads(capsys.readouterr().out)
    assert [row["target_id"] for row in status_out["targets"]] == [T_STAGE1, T_STAGE2, T_STAGE3]
    assert status_out["targets"][0]["state"]["last_known_good"] == "1.0.0"
    assert status_out["targets"][1]["state"] is None

    release = build_release_artifact("1.1.0", attested=True, digest="sha256:" + "a" * 64)
    assert rollout_plan(POLICY_ID, release, system_model=model_port, store=store, as_json=True) == 0
    plan_out = json.loads(capsys.readouterr().out)
    assert plan_out["decisions"][0]["action"] == "advance"
    assert plan_out["decisions"][1]["action"] == "reject"  # unseeded


def test_reconcile_full_stage_1_2_3_convergence_and_noop_retry(
    capsys: pytest.CaptureFixture[str],
) -> None:
    model_port = _FakeSystemModelPort(_sample_policy())
    store = _InMemoryRolloutStore()
    _seed_all(model_port, store, "1.0.0")
    capsys.readouterr()

    executed: list[tuple[str, str, str]] = []

    def _apply(target: RolloutTargetSpec, rel: Any, prev: str) -> ExecutionOutcome:
        executed.append((target.id, rel.version, prev))
        return ExecutionOutcome(applied=True, probe_passed=True, detail="healthy")

    release = build_release_artifact("1.1.0", attested=True, digest="sha256:" + "b" * 64)
    rc = rollout_reconcile(
        POLICY_ID,
        release,
        system_model=model_port,
        store=store,
        executor=CallbackRolloutExecutor(_apply),
        as_json=True,
    )
    assert rc == 0
    assert executed == [
        (T_STAGE1, "1.1.0", "1.0.0"),
        (T_STAGE2, "1.1.0", "1.0.0"),
        (T_STAGE3, "1.1.0", "1.0.0"),
    ]
    out = json.loads(capsys.readouterr().out)
    assert [d["action"] for d in out["decisions"]] == ["advance", "advance", "advance"]

    # Second reconcile is idempotent noop with zero executor calls
    executed.clear()
    rc2 = rollout_reconcile(
        POLICY_ID,
        release,
        system_model=model_port,
        store=store,
        executor=CallbackRolloutExecutor(_apply),
        as_json=True,
    )
    assert rc2 == 0
    assert executed == []
    out2 = json.loads(capsys.readouterr().out)
    assert [d["action"] for d in out2["decisions"]] == ["noop", "noop", "noop"]


def test_reconcile_stage1_probe_failure_rolls_back_quarantines_and_holds_stages_2_3(
    capsys: pytest.CaptureFixture[str],
) -> None:
    model_port = _FakeSystemModelPort(_sample_policy())
    store = _InMemoryRolloutStore()
    _seed_all(model_port, store, "1.0.0")
    capsys.readouterr()

    calls: list[str] = []

    def _fail_stage1(target: RolloutTargetSpec, rel: Any, prev: str) -> ExecutionOutcome:
        calls.append(target.id)
        return ExecutionOutcome(applied=True, probe_passed=False, detail="http 503")

    bad_release = build_release_artifact("1.2.0", attested=True, digest="sha256:" + "c" * 64)
    rc = rollout_reconcile(
        POLICY_ID,
        bad_release,
        system_model=model_port,
        store=store,
        executor=CallbackRolloutExecutor(_fail_stage1),
        as_json=True,
    )
    assert rc == 1
    assert calls == [T_STAGE1]
    out = json.loads(capsys.readouterr().out)
    assert [d["action"] for d in out["decisions"]] == ["rollback", "hold", "hold"]

    persisted_s1 = store.load_states(POLICY_ID)[T_STAGE1]
    assert persisted_s1.current_release == "1.0.0"
    assert persisted_s1.last_known_good == "1.0.0"
    assert persisted_s1.healthy is True
    assert persisted_s1.quarantined_releases == frozenset({"1.2.0"})

    # Zero-thrash retry: quarantined release is skipped without invoking executor
    calls.clear()
    rc_retry = rollout_reconcile(
        POLICY_ID,
        bad_release,
        system_model=model_port,
        store=store,
        executor=CallbackRolloutExecutor(_fail_stage1),
        as_json=True,
    )
    assert rc_retry == 1
    assert calls == []
    out_retry = json.loads(capsys.readouterr().out)
    assert [d["action"] for d in out_retry["decisions"]] == ["skip_quarantined", "hold", "hold"]


def test_reconcile_dry_run_does_not_mutate_store() -> None:
    model_port = _FakeSystemModelPort(_sample_policy())
    store = _InMemoryRolloutStore()
    _seed_all(model_port, store, "1.0.0")
    saves_before = store.save_count

    release = build_release_artifact("1.1.0", attested=True, digest="sha256:" + "d" * 64)
    rc = rollout_reconcile(
        POLICY_ID,
        release,
        system_model=model_port,
        store=store,
        executor=DryRunRolloutExecutor(),
        dry_run=True,
    )
    assert rc == 0
    assert store.save_count == saves_before
    assert store.load_states(POLICY_ID)[T_STAGE1].current_release == "1.0.0"


def test_reconcile_unknown_policy_fails_closed() -> None:
    model_port = _FakeSystemModelPort(_sample_policy())
    store = _InMemoryRolloutStore()
    release = build_release_artifact("1.1.0", attested=True, digest="sha256:" + "e" * 64)
    rc = rollout_reconcile(
        "rollout_policy.missing",
        release,
        system_model=model_port,
        store=store,
        executor=DryRunRolloutExecutor(),
    )
    assert rc == 1


def test_command_executor_invokes_rollback_on_probe_failure_with_shell_false() -> None:
    invocations: list[tuple[list[str], bool]] = []

    def _fake_run(
        argv: Sequence[str],
        *,
        shell: bool = False,
        **kwargs: Any,
    ) -> subprocess.CompletedProcess[str]:
        cmd = list(argv)
        invocations.append((cmd, shell))
        assert shell is False
        assert kwargs.get("timeout") == 15.0
        if cmd[0] == "probe":
            return subprocess.CompletedProcess(cmd, 1, "", "probe failed")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    executor = CommandRolloutExecutor(
        apply_commands={T_STAGE1: ["apply", "{version}"]},
        probe_commands={T_STAGE1: ["probe", "{target_id}"]},
        rollback_commands={T_STAGE1: ["rollback", "{previous_good}"]},
        timeout_seconds=15.0,
        run=_fake_run,
    )
    target = _sample_policy().targets[T_STAGE1]
    release = build_release_artifact("1.2.0", attested=True, digest="sha256:" + "f" * 64)

    outcome = executor.apply_target(target, release, previous_good="1.0.0")
    assert outcome.applied is True
    assert outcome.probe_passed is False
    assert invocations == [
        (["apply", "1.2.0"], False),
        (["probe", T_STAGE1], False),
        (["rollback", "1.0.0"], False),
    ]


def test_command_executor_fails_closed_when_commands_missing() -> None:
    executor = CommandRolloutExecutor(
        apply_commands={},
        probe_commands={},
        rollback_commands={},
    )
    target = _sample_policy().targets[T_STAGE1]
    release = build_release_artifact("1.2.0", attested=True, digest="sha256:" + "f" * 64)
    with pytest.raises(RolloutError, match="Missing apply/probe/rollback"):
        executor.apply_target(target, release, previous_good="1.0.0")


def test_gh_release_source_fetches_attested_release_and_rejects_draft_or_prerelease() -> None:
    digest = "sha256:" + "1" * 64

    def _fake_gh(argv: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        endpoint = argv[2]
        if endpoint == "repos/e0da/tau/releases/tags/v1.3.0":
            payload = {
                "tag_name": "v1.3.0",
                "draft": False,
                "prerelease": False,
                "assets": [{"digest": digest}],
            }
            return subprocess.CompletedProcess(list(argv), 0, json.dumps(payload), "")
        if endpoint == f"repos/e0da/tau/attestations/{digest}":
            return subprocess.CompletedProcess(
                list(argv), 0, json.dumps({"attestations": [{"bundle": {}}]}), ""
            )
        if endpoint == "repos/e0da/tau/releases/tags/v1.4.0-rc.1":
            rc_payload: dict[str, Any] = {
                "tag_name": "v1.4.0-rc.1",
                "draft": False,
                "prerelease": True,
                "assets": [],
            }
            return subprocess.CompletedProcess(list(argv), 0, json.dumps(rc_payload), "")
        if endpoint == "repos/e0da/tau/releases/tags/v1.5.0":
            draft_payload: dict[str, Any] = {
                "tag_name": "v1.5.0",
                "draft": True,
                "prerelease": False,
                "assets": [],
            }
            return subprocess.CompletedProcess(list(argv), 0, json.dumps(draft_payload), "")
        raise AssertionError(f"Unexpected endpoint: {endpoint}")

    source = GhReleaseSource(run=_fake_gh)
    artifact = source.fetch_release("e0da/tau", version="v1.3.0")
    assert artifact.version == "1.3.0"
    assert artifact.semver == (1, 3, 0)
    assert artifact.prerelease is False
    assert artifact.attested is True
    assert artifact.digest == digest

    with pytest.raises(RolloutError, match="Refusing prerelease"):
        source.fetch_release("e0da/tau", version="v1.4.0-rc.1", include_prerelease=False)

    rc_artifact = source.fetch_release("e0da/tau", version="v1.4.0-rc.1", include_prerelease=True)
    assert rc_artifact.prerelease is True
    assert rc_artifact.attested is False

    with pytest.raises(RolloutError, match="Refusing draft"):
        source.fetch_release("e0da/tau", version="v1.5.0")

    with pytest.raises(RolloutError, match="Expected GitHub repository"):
        source.fetch_release("bad..repo")
