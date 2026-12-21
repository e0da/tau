"""Pure domain model for declarative GitHub Branch Rulesets (Model 0023, #665)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from tau.domain.pr_gate import REVIEW_CHECK_NAME

DEFAULT_REQUIRED_CHECKS: tuple[str, ...] = ("ci / tau CI",)
_APP_ACTOR_TYPES = frozenset({"integration", "github_app", "app"})


def build_protect_main_ruleset(
    *,
    review_app_id: int,
    required_checks: tuple[str, ...] = DEFAULT_REQUIRED_CHECKS,
    name: str = "protect-main",
    strict_status_checks: bool = False,
) -> dict[str, Any]:
    """Build canonical GitHub Branch Ruleset JSON for protecting `main`."""
    if review_app_id <= 0:
        raise ValueError(f"review_app_id must be a positive integer, got {review_app_id!r}")
    if not name.strip():
        raise ValueError("ruleset name must be non-empty")

    checks_by_context: dict[str, dict[str, Any]] = {
        REVIEW_CHECK_NAME: {"context": REVIEW_CHECK_NAME, "integration_id": review_app_id}
    }
    for ctx in required_checks:
        cleaned = ctx.strip()
        if cleaned and cleaned not in checks_by_context:
            checks_by_context[cleaned] = {"context": cleaned}

    ordered_checks = [checks_by_context[k] for k in sorted(checks_by_context)]

    return {
        "name": name,
        "target": "branch",
        "enforcement": "active",
        "bypass_actors": [],
        "conditions": {
            "ref_name": {
                "include": ["~DEFAULT_BRANCH"],
                "exclude": [],
            }
        },
        "rules": [
            {
                "type": "pull_request",
                "parameters": {
                    "required_approving_review_count": 1,
                    "dismiss_stale_reviews_on_push": True,
                    "required_review_thread_resolution": True,
                    "require_code_owner_review": False,
                    "require_last_push_approval": False,
                },
            },
            {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": strict_status_checks,
                    "required_status_checks": ordered_checks,
                },
            },
        ],
    }


def _check_bypass_actors(ruleset: Mapping[str, Any]) -> list[str]:
    bypass_actors = ruleset.get("bypass_actors")
    if not isinstance(bypass_actors, list):
        return []
    errors: list[str] = []
    for actor in cast(list[object], bypass_actors):
        if not isinstance(actor, Mapping):
            continue
        actor_map = cast(Mapping[str, Any], actor)
        actor_type = str(actor_map.get("actor_type") or "").strip().lower()
        if actor_type in _APP_ACTOR_TYPES:
            errors.append(
                f"Model 0023 (inv_human_sovereignty): bypass_actors must not include "
                f"GitHub App actor_type={actor_map.get('actor_type')!r}."
            )
    return errors


def _check_pr_rule(rules_list: list[Mapping[str, Any]]) -> list[str]:
    pr_rule = next((r for r in rules_list if r.get("type") == "pull_request"), None)
    if pr_rule is None:
        return ["Ruleset is missing required 'pull_request' rule."]
    pr_params = pr_rule.get("parameters")
    count = (
        cast(Mapping[str, Any], pr_params).get("required_approving_review_count")
        if isinstance(pr_params, Mapping)
        else None
    )
    if not isinstance(count, int) or isinstance(count, bool) or count < 1:
        return [
            "Model 0023 (inv_human_sovereignty): required_approving_review_count must be >= 1, "
            f"got {count!r}."
        ]
    return []


def _check_status_checks_rule(rules_list: list[Mapping[str, Any]]) -> list[str]:
    checks_rule = next((r for r in rules_list if r.get("type") == "required_status_checks"), None)
    if checks_rule is None:
        return ["Ruleset is missing required 'required_status_checks' rule."]
    chk_params = checks_rule.get("parameters")
    raw_checks = (
        cast(Mapping[str, Any], chk_params).get("required_status_checks")
        if isinstance(chk_params, Mapping)
        else None
    )
    check_entries: list[Mapping[str, Any]] = (
        [
            cast(Mapping[str, Any], c)
            for c in cast(list[object], raw_checks)
            if isinstance(c, Mapping)
        ]
        if isinstance(raw_checks, list)
        else []
    )
    review_entry = next((c for c in check_entries if c.get("context") == REVIEW_CHECK_NAME), None)
    if review_entry is None:
        return [f"Ruleset required_status_checks must include {REVIEW_CHECK_NAME!r}."]
    integration_id = review_entry.get("integration_id")
    if (
        not isinstance(integration_id, int)
        or isinstance(integration_id, bool)
        or integration_id <= 0
    ):
        return [
            f"Ruleset check {REVIEW_CHECK_NAME!r} must pin a positive integration_id, "
            f"got {integration_id!r}."
        ]
    return []


def validate_ruleset_invariants(ruleset: Mapping[str, Any]) -> list[str]:
    """Validate Model 0023 invariants on a GitHub Branch Ruleset payload."""
    errors: list[str] = []
    if ruleset.get("enforcement") != "active":
        errors.append(f"Ruleset enforcement must be 'active', got {ruleset.get('enforcement')!r}.")
    errors.extend(_check_bypass_actors(ruleset))
    raw_rules = ruleset.get("rules")
    rules_list: list[Mapping[str, Any]] = (
        [
            cast(Mapping[str, Any], r)
            for r in cast(list[object], raw_rules)
            if isinstance(r, Mapping)
        ]
        if isinstance(raw_rules, list)
        else []
    )
    errors.extend(_check_pr_rule(rules_list))
    errors.extend(_check_status_checks_rule(rules_list))
    return errors


_COMPARE_KEYS = ("name", "target", "enforcement", "bypass_actors", "conditions", "rules")


def diff_ruleset(
    current: Mapping[str, Any] | None,
    desired: Mapping[str, Any],
) -> dict[str, Any]:
    """Produce a deterministic summary of changes between `current` and `desired` rulesets."""
    if current is None:
        return {
            "action": "create",
            "changed_keys": sorted(k for k in _COMPARE_KEYS if k in desired),
        }
    changed = sorted(k for k in _COMPARE_KEYS if current.get(k) != desired.get(k))
    return {
        "action": "update" if changed else "noop",
        "changed_keys": changed,
    }
