"""CLI argument parsing and wiring tests for `tau rollout` (#780)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tau import composition
from tau.contracts.rollout import TargetRolloutState
from tau.contracts.system_model import (
    ExtractedFact,
    RolloutPolicySpec,
    RolloutTargetSpec,
    SystemModel,
)
from tau.entrypoints.cli import build_parser, main

POLICY_ID = "rollout_policy.default_managed"
TARGET_ID = "target.control_plane_journal"


def test_rollout_cli_argument_parsing() -> None:
    parser = build_parser()

    status_args = parser.parse_args(["rollout", "status", "--json"])
    assert status_args.command == "rollout"
    assert status_args.rollout_cmd == "status"
    assert status_args.policy == POLICY_ID
    assert status_args.as_json is True

    seed_args = parser.parse_args(
        ["rollout", "create", "--target", TARGET_ID, "--version", "v1.0.0", "--json"]
    )
    assert seed_args.rollout_cmd == "create"
    assert seed_args.target == TARGET_ID
    assert seed_args.version == "v1.0.0"

    plan_args = parser.parse_args(
        [
            "rollout",
            "plan",
            "--version",
            "1.1.0",
            "--digest",
            "sha256:" + "a" * 64,
            "--no-attested",
            "--json",
        ]
    )
    assert plan_args.rollout_cmd == "plan"
    assert plan_args.attested is False

    rec_args = parser.parse_args(
        [
            "rollout",
            "sync",
            "--version",
            "1.1.0",
            "--digest",
            "sha256:" + "a" * 64,
            "--dry-run",
            "--json",
        ]
    )
    assert rec_args.rollout_cmd == "sync"
    assert rec_args.dry_run is True
    assert rec_args.attested is False

    attested_args = parser.parse_args(
        [
            "rollout",
            "plan",
            "--version",
            "1.1.0",
            "--digest",
            "sha256:" + "a" * 64,
            "--attested",
        ]
    )
    assert attested_args.attested is True


class _StubModelPort:
    def load_model(self, repo_root: Path | None = None) -> SystemModel:
        return SystemModel(
            rollout_policies={
                POLICY_ID: RolloutPolicySpec(
                    id=POLICY_ID,
                    description="Test policy",
                    trust_boundary="boundary.primary",
                    targets={
                        TARGET_ID: RolloutTargetSpec(
                            id=TARGET_ID,
                            description="Stage 1",
                            kind="control_plane",
                            stage=1,
                            channel="stable",
                            artifact_kind="container_image",
                            trust_boundary="boundary.primary",
                            health_probe="http_ready",
                            require_attestation=True,
                        )
                    },
                )
            }
        )

    def extract_facts(
        self,
        model: SystemModel,
        repo_root: Path | None = None,
    ) -> tuple[ExtractedFact, ...]:
        return ()


class _StubStore:
    def __init__(self) -> None:
        self.states: dict[str, TargetRolloutState] = {}

    def load_states(self, policy_id: str) -> dict[str, TargetRolloutState]:
        return dict(self.states)

    def save_state(self, policy_id: str, state: TargetRolloutState) -> None:
        self.states[state.target_id] = state


def test_rollout_cli_end_to_end_seed_status_plan_reconcile_dry_run(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    store = _StubStore()
    monkeypatch.setattr(composition, "system_model", lambda: _StubModelPort())
    monkeypatch.setattr(composition, "rollout_store", lambda: store)

    with pytest.raises(SystemExit) as exc_seed:
        main(["rollout", "create", "--target", TARGET_ID, "--version", "1.0.0", "--json"])
    assert exc_seed.value.code == 0
    assert json.loads(capsys.readouterr().out)["seeded"]["current_release"] == "1.0.0"

    with pytest.raises(SystemExit) as exc_status:
        main(["rollout", "status", "--json"])
    assert exc_status.value.code == 0
    assert json.loads(capsys.readouterr().out)["targets"][0]["state"]["last_known_good"] == "1.0.0"

    # Without explicit --attested, default is False (fail-closed -> reject on attested target)
    with pytest.raises(SystemExit) as exc_plan_unattested:
        main(
            [
                "rollout",
                "plan",
                "--version",
                "1.1.0",
                "--digest",
                "sha256:" + "a" * 64,
                "--json",
            ]
        )
    assert exc_plan_unattested.value.code == 0
    assert json.loads(capsys.readouterr().out)["decisions"][0]["action"] == "reject"

    with pytest.raises(SystemExit) as exc_plan:
        main(
            [
                "rollout",
                "plan",
                "--version",
                "1.1.0",
                "--digest",
                "sha256:" + "a" * 64,
                "--attested",
                "--json",
            ]
        )
    assert exc_plan.value.code == 0
    assert json.loads(capsys.readouterr().out)["decisions"][0]["action"] == "advance"

    with pytest.raises(SystemExit) as exc_rec:
        main(
            [
                "rollout",
                "sync",
                "--version",
                "1.1.0",
                "--digest",
                "sha256:" + "a" * 64,
                "--attested",
                "--dry-run",
                "--json",
            ]
        )
    assert exc_rec.value.code == 0
    assert json.loads(capsys.readouterr().out)["dry_run"] is True


def test_rollout_cli_sync_without_dry_run_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    store = _StubStore()
    store.save_state(
        POLICY_ID,
        TargetRolloutState(
            target_id=TARGET_ID,
            current_release="1.0.0",
            last_known_good="1.0.0",
            healthy=True,
        ),
    )
    monkeypatch.setattr(composition, "system_model", lambda: _StubModelPort())
    monkeypatch.setattr(composition, "rollout_store", lambda: store)

    with pytest.raises(SystemExit) as exc:
        main(
            [
                "rollout",
                "sync",
                "--version",
                "1.1.0",
                "--digest",
                "sha256:" + "a" * 64,
                "--attested",
                "--json",
            ]
        )
    assert exc.value.code == 1
    assert "Missing apply/probe/rollback" in capsys.readouterr().err


def test_rollout_cli_digest_without_version_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(composition, "system_model", lambda: _StubModelPort())
    monkeypatch.setattr(composition, "rollout_store", lambda: _StubStore())

    with pytest.raises(SystemExit) as exc:
        main(["rollout", "plan", "--digest", "sha256:" + "a" * 64])
    assert exc.value.code == 1
    assert "--digest requires --version" in capsys.readouterr().err


@pytest.mark.parametrize(
    "bad_digest",
    [
        "",
        "-bad",
        "sha256:short",
        "sha256:" + "A" * 64,
        "md5:" + "a" * 64,
    ],
)
def test_rollout_cli_malformed_digest_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    bad_digest: str,
) -> None:
    monkeypatch.setattr(composition, "system_model", lambda: _StubModelPort())
    monkeypatch.setattr(composition, "rollout_store", lambda: _StubStore())

    with pytest.raises(SystemExit) as exc:
        main(["rollout", "plan", "--version", "1.1.0", f"--digest={bad_digest}"])
    assert exc.value.code == 1
    assert "Invalid --digest" in capsys.readouterr().err
