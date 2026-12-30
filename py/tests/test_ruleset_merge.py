"""Unit tests for ruleset merging during `tau repo sync` (#761, Refs #665)."""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from typing import Any

import pytest

from tau.app.repo import sync as repo_ruleset_sync
from tau.domain.pr_gate import POLICY_CHECK_NAME, REVIEW_CHECK_NAME
from tau.domain.ruleset import (
    build_protect_main_ruleset,
    diff_ruleset,
    merge_ruleset,
    validate_ruleset_invariants,
)


class _FakeRulesets:
    def __init__(self, existing: list[dict[str, Any]] | None = None) -> None:
        self._existing = [copy.deepcopy(item) for item in (existing or [])]
        self.created: list[dict[str, Any]] = []
        self.updated: list[tuple[int, dict[str, Any]]] = []

    def list_rulesets(self, repo: str) -> list[dict[str, Any]]:
        return [{"id": r["id"], "name": r["name"]} for r in self._existing]

    def get_ruleset(self, repo: str, ruleset_id: int) -> dict[str, Any]:
        for r in self._existing:
            if r["id"] == ruleset_id:
                return copy.deepcopy(r)
        raise KeyError(ruleset_id)

    def create_ruleset(self, repo: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        rec = copy.deepcopy(dict(payload))
        rec["id"] = 99
        self._existing.append(copy.deepcopy(rec))
        self.created.append(rec)
        return rec

    def update_ruleset(
        self, repo: str, ruleset_id: int, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        rec = copy.deepcopy(dict(payload))
        rec["id"] = ruleset_id
        for idx, existing in enumerate(self._existing):
            if existing["id"] == ruleset_id:
                self._existing[idx] = copy.deepcopy(rec)
                break
        self.updated.append((ruleset_id, rec))
        return rec


def _existing_live_ruleset(
    *,
    review_entry: dict[str, Any] | None = None,
    ruleset_id: int = 77,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = [
        {"context": "Analyze (python)", "integration_id": 15368},
        {"context": "Analyze (actions)", "integration_id": 15368},
        {"context": "ci / tau CI", "integration_id": None},
    ]
    if review_entry is not None:
        checks.append(review_entry)
    return {
        "id": ruleset_id,
        "name": "protect-main",
        "target": "branch",
        "enforcement": "active",
        "bypass_actors": [],
        "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
        "rules": [
            {"type": "non_fast_forward"},
            {"type": "deletion"},
            {
                "type": "code_scanning",
                "parameters": {
                    "code_scanning_tools": [
                        {
                            "tool": "CodeQL",
                            "alerts_threshold": "errors",
                            "security_alerts_threshold": "high_or_higher",
                        }
                    ]
                },
            },
            {
                "type": "pull_request",
                "parameters": {
                    "required_approving_review_count": 1,
                    "dismiss_stale_reviews_on_push": True,
                    "required_review_thread_resolution": True,
                    "require_code_owner_review": False,
                    "require_last_push_approval": False,
                    "allowed_merge_methods": ["squash"],
                },
            },
            {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": False,
                    "do_not_enforce_on_create": False,
                    "required_status_checks": checks,
                },
            },
        ],
    }


def test_merge_ruleset_none_returns_deep_copy_of_desired() -> None:
    desired = build_protect_main_ruleset(review_app_id=424242)
    merged = merge_ruleset(None, desired)
    assert merged == desired
    assert merged is not desired
    assert merged["rules"] is not desired["rules"]
    assert validate_ruleset_invariants(merged) == []


def test_merge_ruleset_preserves_extra_rules_and_checks_deterministically() -> None:
    current = _existing_live_ruleset(
        review_entry={"context": REVIEW_CHECK_NAME, "integration_id": 111}
    )
    desired = build_protect_main_ruleset(
        review_app_id=424242,
        required_checks=("ci / tau CI", "ci / extra"),
    )

    merged = merge_ruleset(current, desired)
    assert validate_ruleset_invariants(merged) == []

    rule_types = [rule["type"] for rule in merged["rules"]]
    assert rule_types == [
        "code_scanning",
        "deletion",
        "non_fast_forward",
        "pull_request",
        "required_status_checks",
    ]
    assert merged["rules"][1] == {"type": "deletion"}
    assert merged["rules"][2] == {"type": "non_fast_forward"}
    assert merged["rules"][0]["parameters"]["code_scanning_tools"][0]["tool"] == "CodeQL"

    status_rule = next(r for r in merged["rules"] if r["type"] == "required_status_checks")
    assert status_rule["parameters"]["required_status_checks"] == [
        {"context": "Analyze (actions)", "integration_id": 15368},
        {"context": "Analyze (python)", "integration_id": 15368},
        {"context": "ci / extra"},
        {"context": "ci / tau CI"},
        {"context": REVIEW_CHECK_NAME, "integration_id": 424242},
    ]

    # Reversing existing rules order produces the exact same deterministic output.
    reordered = copy.deepcopy(current)
    reordered["rules"].reverse()
    assert merge_ruleset(reordered, desired) == merged


def test_repo_sync_updates_existing_ruleset_preserving_rules_and_checks() -> None:
    existing = _existing_live_ruleset(review_entry=None)
    fake = _FakeRulesets([existing])

    dry = repo_ruleset_sync(
        "e0da/tau",
        review_app_id=424242,
        required_checks=("ci / tau CI", "ci / extra"),
        apply=False,
        rulesets=fake,
    )
    assert dry["action"] == "update"
    assert dry["changed_keys"] == ["rules"]
    assert dry["applied"] is False
    assert fake.updated == []

    applied = repo_ruleset_sync(
        "e0da/tau",
        review_app_id=424242,
        required_checks=("ci / tau CI", "ci / extra"),
        apply=True,
        rulesets=fake,
    )
    assert applied["action"] == "update"
    assert applied["changed_keys"] == ["rules"]
    assert applied["applied"] is True
    assert applied["ruleset_id"] == 77
    assert len(fake.updated) == 1

    updated_id, updated_payload = fake.updated[0]
    assert updated_id == 77
    rule_types = [rule["type"] for rule in updated_payload["rules"]]
    assert rule_types == [
        "code_scanning",
        "deletion",
        "non_fast_forward",
        "pull_request",
        "required_status_checks",
    ]
    status_rule = next(r for r in updated_payload["rules"] if r["type"] == "required_status_checks")
    assert status_rule["parameters"]["required_status_checks"] == [
        {"context": "Analyze (actions)", "integration_id": 15368},
        {"context": "Analyze (python)", "integration_id": 15368},
        {"context": "ci / extra"},
        {"context": "ci / tau CI"},
        {"context": REVIEW_CHECK_NAME, "integration_id": 424242},
    ]


def test_repo_sync_updates_existing_review_check_integration_id() -> None:
    existing = _existing_live_ruleset(
        review_entry={"context": REVIEW_CHECK_NAME, "integration_id": 999}
    )
    fake = _FakeRulesets([existing])

    result = repo_ruleset_sync(
        "e0da/tau",
        review_app_id=424242,
        apply=True,
        rulesets=fake,
    )
    assert result["action"] == "update"
    assert result["applied"] is True
    _, updated_payload = fake.updated[0]
    status_rule = next(r for r in updated_payload["rules"] if r["type"] == "required_status_checks")
    review_checks = [
        c
        for c in status_rule["parameters"]["required_status_checks"]
        if c["context"] == REVIEW_CHECK_NAME
    ]
    assert review_checks == [{"context": REVIEW_CHECK_NAME, "integration_id": 424242}]


def test_repo_sync_creates_new_ruleset_when_none_exists() -> None:
    fake = _FakeRulesets()
    created = repo_ruleset_sync("e0da/tau", review_app_id=555, apply=True, rulesets=fake)
    assert created["action"] == "create"
    assert created["applied"] is True
    assert created["ruleset_id"] == 99
    assert len(fake.created) == 1
    assert [r["type"] for r in fake.created[0]["rules"]] == [
        "pull_request",
        "required_status_checks",
    ]


def test_repo_sync_is_idempotent_after_apply_with_server_fields() -> None:
    already_synced = _existing_live_ruleset(
        review_entry={"context": REVIEW_CHECK_NAME, "integration_id": 424242}
    )
    fake = _FakeRulesets([already_synced])

    # Domain diff directly reports noop.
    base_desired = build_protect_main_ruleset(review_app_id=424242)
    merged = merge_ruleset(already_synced, base_desired)
    assert diff_ruleset(already_synced, merged) == {"action": "noop", "changed_keys": []}

    # App-level sync reports noop and performs no writes even with apply=True.
    rerun = repo_ruleset_sync("e0da/tau", review_app_id=424242, apply=True, rulesets=fake)
    assert rerun["action"] == "noop"
    assert rerun["changed_keys"] == []
    assert rerun["applied"] is False
    assert fake.updated == []


def test_cli_repo_sync_check_flag_keeps_default_and_preserved_checks(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from tau import composition
    from tau.entrypoints.cli import main as cli_main

    fake = _FakeRulesets([_existing_live_ruleset(review_entry=None)])
    monkeypatch.setattr(composition, "rulesets", lambda: fake)
    with pytest.raises(SystemExit) as exc:
        cli_main(
            [
                "repo",
                "sync",
                "--repo",
                "e0da/tau",
                "--review-app-id",
                "424242",
                "--check",
                "ci / extra",
                "--apply",
                "--json",
            ]
        )
    assert exc.value.code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["action"] == "update"
    assert out["applied"] is True

    _, updated_payload = fake.updated[0]
    status_rule = next(r for r in updated_payload["rules"] if r["type"] == "required_status_checks")
    assert status_rule["parameters"]["required_status_checks"] == [
        {"context": "Analyze (actions)", "integration_id": 15368},
        {"context": "Analyze (python)", "integration_id": 15368},
        {"context": "ci / extra"},
        {"context": "ci / tau CI"},
        {"context": REVIEW_CHECK_NAME, "integration_id": 424242},
    ]


def test_merge_ruleset_preserves_pull_request_parameters_on_review_quorum_upgrade() -> None:
    current = _existing_live_ruleset(
        review_entry={"context": REVIEW_CHECK_NAME, "integration_id": 424242}
    )
    current_pr = next(r for r in current["rules"] if r["type"] == "pull_request")
    current_pr["parameters"]["allowed_merge_methods"] = ["merge", "squash", "rebase"]
    current_pr["parameters"]["require_extra_approval_for_unattributed_changes"] = True

    desired = build_protect_main_ruleset(
        review_app_id=424242,
        authority_mode="review_quorum",
        required_approvals=2,
    )
    merged = merge_ruleset(current, desired)
    assert (
        validate_ruleset_invariants(merged, authority_mode="review_quorum", required_approvals=2)
        == []
    )

    pr_rule = next(r for r in merged["rules"] if r["type"] == "pull_request")
    assert pr_rule["parameters"]["required_approving_review_count"] == 2
    assert pr_rule["parameters"]["allowed_merge_methods"] == ["merge", "squash", "rebase"]
    assert pr_rule["parameters"]["require_extra_approval_for_unattributed_changes"] is True

    status_rule = next(r for r in merged["rules"] if r["type"] == "required_status_checks")
    assert status_rule["parameters"]["required_status_checks"] == [
        {"context": "Analyze (actions)", "integration_id": 15368},
        {"context": "Analyze (python)", "integration_id": 15368},
        {"context": "ci / tau CI"},
        {"context": POLICY_CHECK_NAME, "integration_id": 424242},
    ]

    assert diff_ruleset(current, merged) == {"action": "update", "changed_keys": ["rules"]}
    assert diff_ruleset(merged, merge_ruleset(merged, desired)) == {
        "action": "noop",
        "changed_keys": [],
    }

    for dropped_key in ("allowed_merge_methods", "require_extra_approval_for_unattributed_changes"):
        dropped = copy.deepcopy(merged)
        dropped_pr = next(r for r in dropped["rules"] if r["type"] == "pull_request")
        del dropped_pr["parameters"][dropped_key]
        assert diff_ruleset(merged, dropped) == {"action": "update", "changed_keys": ["rules"]}


def test_merge_ruleset_still_enforces_managed_pull_request_parameters() -> None:
    current = _existing_live_ruleset(
        review_entry={"context": REVIEW_CHECK_NAME, "integration_id": 424242}
    )
    current_pr = next(r for r in current["rules"] if r["type"] == "pull_request")
    current_pr["parameters"].update(
        {
            "required_approving_review_count": 1,
            "dismiss_stale_reviews_on_push": False,
            "required_review_thread_resolution": False,
            "require_code_owner_review": True,
            "require_last_push_approval": True,
            "allowed_merge_methods": ["merge", "squash"],
            "require_extra_approval_for_unattributed_changes": True,
        }
    )

    desired = build_protect_main_ruleset(
        review_app_id=424242,
        authority_mode="review_quorum",
        required_approvals=2,
    )
    merged = merge_ruleset(current, desired)
    assert (
        validate_ruleset_invariants(merged, authority_mode="review_quorum", required_approvals=2)
        == []
    )

    pr_params = next(r for r in merged["rules"] if r["type"] == "pull_request")["parameters"]
    assert pr_params["required_approving_review_count"] == 2
    assert pr_params["dismiss_stale_reviews_on_push"] is True
    assert pr_params["required_review_thread_resolution"] is True
    assert pr_params["require_code_owner_review"] is False
    assert pr_params["require_last_push_approval"] is False
    assert pr_params["allowed_merge_methods"] == ["merge", "squash"]
    assert pr_params["require_extra_approval_for_unattributed_changes"] is True


def test_repo_sync_round_trip_review_quorum_preserves_pull_request_parameters() -> None:
    existing = _existing_live_ruleset(
        review_entry={"context": REVIEW_CHECK_NAME, "integration_id": 424242}
    )
    existing_pr = next(r for r in existing["rules"] if r["type"] == "pull_request")
    existing_pr["parameters"]["allowed_merge_methods"] = ["merge", "squash", "rebase"]
    existing_pr["parameters"]["require_extra_approval_for_unattributed_changes"] = True
    fake = _FakeRulesets([existing])

    dry = repo_ruleset_sync(
        "e0da/tau",
        review_app_id=424242,
        authority_mode="review_quorum",
        required_approvals=2,
        apply=False,
        rulesets=fake,
    )
    assert dry["action"] == "update"
    assert dry["changed_keys"] == ["rules"]
    assert dry["applied"] is False
    assert fake.updated == []
    dry_pr = next(r for r in dry["desired"]["rules"] if r["type"] == "pull_request")
    assert dry_pr["parameters"]["required_approving_review_count"] == 2
    assert dry_pr["parameters"]["allowed_merge_methods"] == ["merge", "squash", "rebase"]
    assert dry_pr["parameters"]["require_extra_approval_for_unattributed_changes"] is True
    dry_chk = next(r for r in dry["desired"]["rules"] if r["type"] == "required_status_checks")
    assert dry_chk["parameters"]["required_status_checks"] == [
        {"context": "Analyze (actions)", "integration_id": 15368},
        {"context": "Analyze (python)", "integration_id": 15368},
        {"context": "ci / tau CI"},
        {"context": POLICY_CHECK_NAME, "integration_id": 424242},
    ]

    applied = repo_ruleset_sync(
        "e0da/tau",
        review_app_id=424242,
        authority_mode="review_quorum",
        required_approvals=2,
        apply=True,
        rulesets=fake,
    )
    assert applied["action"] == "update"
    assert applied["applied"] is True
    assert len(fake.updated) == 1
    _, updated_payload = fake.updated[0]
    updated_pr = next(r for r in updated_payload["rules"] if r["type"] == "pull_request")
    assert updated_pr["parameters"]["required_approving_review_count"] == 2
    assert updated_pr["parameters"]["allowed_merge_methods"] == ["merge", "squash", "rebase"]
    assert updated_pr["parameters"]["require_extra_approval_for_unattributed_changes"] is True

    rerun = repo_ruleset_sync(
        "e0da/tau",
        review_app_id=424242,
        authority_mode="review_quorum",
        required_approvals=2,
        apply=True,
        rulesets=fake,
    )
    assert rerun["action"] == "noop"
    assert rerun["changed_keys"] == []
    assert rerun["applied"] is False
    assert len(fake.updated) == 1
