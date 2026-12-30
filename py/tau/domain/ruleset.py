"""Pure domain model for declarative GitHub Branch Rulesets (Model 0023, #665)."""

from __future__ import annotations

import copy
import json
from collections import Counter
from collections.abc import Mapping
from typing import Any, cast

from tau.domain.pr_gate import POLICY_CHECK_NAME, REVIEW_CHECK_NAME

DEFAULT_REQUIRED_CHECKS: tuple[str, ...] = ("ci / tau CI",)
VALID_RULESET_AUTHORITY_MODES = frozenset({"three_principal", "review_quorum"})
_MIN_REVIEW_QUORUM_APPROVALS = 2
_PINNED_CHECK_NAMES = frozenset({REVIEW_CHECK_NAME, POLICY_CHECK_NAME})
_MANAGED_RULE_TYPES = frozenset({"pull_request", "required_status_checks"})
_FORBIDDEN_BYPASS_ACTOR_TYPES = frozenset(
    {"integration", "github_app", "app", "deploykey", "deploy_key"}
)
_EXCLUDED_PROTECTED_REFS = frozenset({"~DEFAULT_BRANCH", "~ALL", "refs/heads/main", "refs/heads/*"})
_SERVER_ONLY_PARAM_KEYS = frozenset(
    {
        "do_not_enforce_on_create",
        "automatic_copilot_code_review_enabled",
        "automatic_copilot_code_review_on_push",
    }
)


def _is_positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _resolve_ruleset_policy(
    *,
    authority_mode: str,
    required_approvals: int | None,
) -> tuple[int, str]:
    if authority_mode not in VALID_RULESET_AUTHORITY_MODES:
        raise ValueError(
            f"Unsupported ruleset authority_mode {authority_mode!r}; "
            f"expected one of {sorted(VALID_RULESET_AUTHORITY_MODES)}"
        )
    if authority_mode == "review_quorum":
        count = _MIN_REVIEW_QUORUM_APPROVALS if required_approvals is None else required_approvals
        if not _is_positive_int(count) or count < _MIN_REVIEW_QUORUM_APPROVALS:
            raise ValueError(
                f"review_quorum mode requires required_approvals >= "
                f"{_MIN_REVIEW_QUORUM_APPROVALS}, got {count!r}"
            )
        return count, POLICY_CHECK_NAME
    count = 1 if required_approvals is None else required_approvals
    if not _is_positive_int(count):
        raise ValueError(f"required_approvals must be >= 1, got {count!r}")
    return count, REVIEW_CHECK_NAME


def build_protect_main_ruleset(
    *,
    review_app_id: int,
    required_checks: tuple[str, ...] = DEFAULT_REQUIRED_CHECKS,
    name: str = "protect-main",
    strict_status_checks: bool = False,
    authority_mode: str = "three_principal",
    required_approvals: int | None = None,
) -> dict[str, Any]:
    """Build canonical GitHub Branch Ruleset JSON for protecting `main`."""
    if not _is_positive_int(review_app_id):
        raise ValueError(f"review_app_id must be a positive integer, got {review_app_id!r}")
    if not name.strip():
        raise ValueError("ruleset name must be non-empty")
    approval_count, pinned_check = _resolve_ruleset_policy(
        authority_mode=authority_mode,
        required_approvals=required_approvals,
    )

    checks_by_context: dict[str, dict[str, Any]] = {
        pinned_check: {"context": pinned_check, "integration_id": review_app_id}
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
                    "required_approving_review_count": approval_count,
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
        return [f"Ruleset bypass_actors must be a list, got {type(bypass_actors).__name__}."]
    errors: list[str] = []
    for actor in cast(list[object], bypass_actors):
        if not isinstance(actor, Mapping):
            errors.append(
                f"Ruleset bypass_actors entries must be mappings, got {type(actor).__name__}."
            )
            continue
        actor_map = cast(Mapping[str, Any], actor)
        actor_type = str(actor_map.get("actor_type") or "").strip().lower()
        if actor_type in _FORBIDDEN_BYPASS_ACTOR_TYPES:
            errors.append(
                f"Model 0023 (inv_human_sovereignty): bypass_actors must not include "
                f"actor_type={actor_map.get('actor_type')!r}."
            )
    return errors


def _check_conditions(ruleset: Mapping[str, Any]) -> list[str]:
    conditions = ruleset.get("conditions")
    ref_name = (
        cast(Mapping[str, Any], conditions).get("ref_name")
        if isinstance(conditions, Mapping)
        else None
    )
    if not isinstance(ref_name, Mapping):
        return ["Ruleset conditions.ref_name must be a mapping targeting ~DEFAULT_BRANCH."]
    ref_map = cast(Mapping[str, Any], ref_name)
    include = ref_map.get("include")
    exclude = ref_map.get("exclude")
    errors: list[str] = []
    if not isinstance(include, list) or "~DEFAULT_BRANCH" not in include:
        errors.append("Ruleset conditions.ref_name.include must contain '~DEFAULT_BRANCH'.")
    if exclude is not None and not isinstance(exclude, list):
        errors.append("Ruleset conditions.ref_name.exclude must be a list.")
    elif isinstance(exclude, list):
        bad_excludes = [
            ref for ref in cast(list[object], exclude) if ref in _EXCLUDED_PROTECTED_REFS
        ]
        if bad_excludes:
            errors.append(f"Ruleset conditions.ref_name.exclude must not exclude {bad_excludes!r}.")
    return errors


def _check_pr_rule(
    rules_list: list[Mapping[str, Any]],
    *,
    min_approvals: int,
    authority_mode: str,
) -> list[str]:
    pr_rules = [r for r in rules_list if r.get("type") == "pull_request"]
    if not pr_rules:
        return ["Ruleset is missing required 'pull_request' rule."]
    if len(pr_rules) > 1:
        return [f"Ruleset must not contain duplicate 'pull_request' rules (found {len(pr_rules)})."]
    pr_params = pr_rules[0].get("parameters")
    if not isinstance(pr_params, Mapping):
        return ["Ruleset 'pull_request' rule must include a parameters mapping."]
    params = cast(Mapping[str, Any], pr_params)
    errors: list[str] = []
    count = params.get("required_approving_review_count")
    if not _is_positive_int(count) or cast(int, count) < min_approvals:
        label = (
            "Model 0026 (review_quorum)"
            if authority_mode == "review_quorum"
            else "Model 0023 (inv_human_sovereignty)"
        )
        errors.append(
            f"{label}: required_approving_review_count must be >= {min_approvals}, got {count!r}."
        )
    if params.get("dismiss_stale_reviews_on_push") is not True:
        errors.append(
            "Model 0023 (inv_human_sovereignty): dismiss_stale_reviews_on_push must be True."
        )
    if params.get("required_review_thread_resolution") is not True:
        errors.append(
            "Model 0023 (inv_human_sovereignty): required_review_thread_resolution must be True."
        )
    return errors


def _check_status_checks_rule(
    rules_list: list[Mapping[str, Any]],
    *,
    pinned_check: str,
) -> list[str]:
    checks_rules = [r for r in rules_list if r.get("type") == "required_status_checks"]
    if not checks_rules:
        return ["Ruleset is missing required 'required_status_checks' rule."]
    if len(checks_rules) > 1:
        return [
            "Ruleset must not contain duplicate 'required_status_checks' rules "
            f"(found {len(checks_rules)})."
        ]
    chk_params = checks_rules[0].get("parameters")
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
    pinned_entries = [c for c in check_entries if c.get("context") == pinned_check]
    contexts = Counter(
        context for entry in check_entries if isinstance(context := entry.get("context"), str)
    )
    errors = [
        f"Ruleset required_status_checks contains duplicate context {context!r}."
        for context, count in contexts.items()
        if count > 1
    ]
    if not pinned_entries:
        errors.append(f"Ruleset required_status_checks must include {pinned_check!r}.")
    for entry in pinned_entries:
        integration_id = entry.get("integration_id")
        if not _is_positive_int(integration_id):
            errors.append(
                f"Ruleset check {pinned_check!r} must pin a positive integration_id, "
                f"got {integration_id!r}."
            )
    return errors


def validate_ruleset_invariants(
    ruleset: Mapping[str, Any],
    *,
    authority_mode: str = "three_principal",
    required_approvals: int | None = None,
) -> list[str]:
    """Validate Model 0023 / Model 0026 invariants on a GitHub Branch Ruleset payload."""
    try:
        min_approvals, pinned_check = _resolve_ruleset_policy(
            authority_mode=authority_mode,
            required_approvals=required_approvals,
        )
    except ValueError as err:
        return [str(err)]

    errors: list[str] = []
    if ruleset.get("target") != "branch":
        errors.append(f"Ruleset target must be 'branch', got {ruleset.get('target')!r}.")
    if ruleset.get("enforcement") != "active":
        errors.append(f"Ruleset enforcement must be 'active', got {ruleset.get('enforcement')!r}.")
    errors.extend(_check_conditions(ruleset))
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
    errors.extend(
        _check_pr_rule(rules_list, min_approvals=min_approvals, authority_mode=authority_mode)
    )
    errors.extend(_check_status_checks_rule(rules_list, pinned_check=pinned_check))
    return errors


_COMPARE_KEYS = ("name", "target", "enforcement", "bypass_actors", "conditions", "rules")


def _normalize_status_check(entry: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"context": entry.get("context")}
    if entry.get("integration_id") is not None:
        out["integration_id"] = entry.get("integration_id")
    return out


def _normalize_rule(rule: Mapping[str, Any]) -> dict[str, Any]:
    rule_type = rule.get("type")
    raw_params = rule.get("parameters")
    if not isinstance(raw_params, Mapping):
        return {"type": rule_type, "parameters": raw_params}
    params: dict[str, Any] = {
        str(k): v
        for k, v in cast(Mapping[str, Any], raw_params).items()
        if str(k) not in _SERVER_ONLY_PARAM_KEYS
    }
    if rule_type == "required_status_checks" and isinstance(
        params.get("required_status_checks"), list
    ):
        normalized_checks = [
            _normalize_status_check(cast(Mapping[str, Any], item))
            for item in cast(list[object], params["required_status_checks"])
            if isinstance(item, Mapping)
        ]
        normalized_checks.sort(
            key=lambda item: (str(item.get("context") or ""), int(item.get("integration_id") or 0))
        )
        params["required_status_checks"] = normalized_checks
    return {"type": rule_type, "parameters": params}


def _rule_sort_key(rule: Mapping[str, Any]) -> tuple[str, str]:
    return (str(rule.get("type") or ""), json.dumps(rule, sort_keys=True))


def _normalize_value(key: str, value: Any) -> Any:
    if key == "rules" and isinstance(value, list):
        normalized = [
            _normalize_rule(cast(Mapping[str, Any], item))
            for item in cast(list[object], value)
            if isinstance(item, Mapping)
        ]
        normalized.sort(key=_rule_sort_key)
        return normalized
    return value


def _extract_status_checks(rules: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    checks: list[Mapping[str, Any]] = []
    for rule in rules:
        if rule.get("type") != "required_status_checks":
            continue
        params = rule.get("parameters")
        if not isinstance(params, Mapping):
            continue
        raw_checks = cast(Mapping[str, Any], params).get("required_status_checks")
        if not isinstance(raw_checks, list):
            continue
        checks.extend(
            cast(Mapping[str, Any], item)
            for item in cast(list[object], raw_checks)
            if isinstance(item, Mapping)
        )
    return checks


def _collect_existing_checks(
    current_rules: list[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    checks_by_context: dict[str, dict[str, Any]] = {}
    for entry in _extract_status_checks(current_rules):
        raw_context = entry.get("context")
        cleaned = raw_context.strip() if isinstance(raw_context, str) else ""
        if not cleaned:
            continue
        normalized = _normalize_status_check(
            {"context": cleaned, "integration_id": entry.get("integration_id")}
        )
        existing = checks_by_context.get(cleaned)
        if existing is None or (
            "integration_id" in normalized and "integration_id" not in existing
        ):
            checks_by_context[cleaned] = normalized
    return checks_by_context


def _apply_desired_check_entry(
    checks_by_context: dict[str, dict[str, Any]],
    entry: Mapping[str, Any],
) -> str | None:
    raw_context = entry.get("context")
    cleaned = raw_context.strip() if isinstance(raw_context, str) else ""
    if not cleaned:
        return None
    integration_id = entry.get("integration_id")
    is_pinned = cleaned in _PINNED_CHECK_NAMES
    if is_pinned or integration_id is not None:
        checks_by_context[cleaned] = _normalize_status_check(
            {"context": cleaned, "integration_id": integration_id}
        )
    elif cleaned not in checks_by_context:
        checks_by_context[cleaned] = {"context": cleaned}
    return cleaned if is_pinned else None


def _apply_desired_checks(
    checks_by_context: dict[str, dict[str, Any]],
    desired_checks: object,
) -> None:
    if not isinstance(desired_checks, list):
        return
    desired_pinned: set[str] = set()
    for item in cast(list[object], desired_checks):
        if isinstance(item, Mapping):
            pinned = _apply_desired_check_entry(checks_by_context, cast(Mapping[str, Any], item))
            if pinned is not None:
                desired_pinned.add(pinned)
    if desired_pinned:
        for stale_pinned in _PINNED_CHECK_NAMES - desired_pinned:
            checks_by_context.pop(stale_pinned, None)


def _merge_pull_request_rule(
    current_rules: list[Mapping[str, Any]],
    desired_rule: Mapping[str, Any],
) -> dict[str, Any]:
    merged_params: dict[str, Any] = {}
    for rule in current_rules:
        if rule.get("type") != "pull_request":
            continue
        raw_current_params = rule.get("parameters")
        if isinstance(raw_current_params, Mapping):
            merged_params.update(copy.deepcopy(dict(cast(Mapping[str, Any], raw_current_params))))
    desired_copy = copy.deepcopy(dict(desired_rule))
    raw_desired_params = desired_copy.get("parameters")
    if isinstance(raw_desired_params, Mapping):
        merged_params.update(cast(Mapping[str, Any], raw_desired_params))
    desired_copy["parameters"] = merged_params
    return desired_copy


def _merge_required_status_checks_rule(
    current_rules: list[Mapping[str, Any]],
    desired_rule: Mapping[str, Any],
) -> dict[str, Any]:
    checks_by_context = _collect_existing_checks(current_rules)
    desired_copy = copy.deepcopy(dict(desired_rule))
    raw_params = desired_copy.get("parameters")
    params: dict[str, Any] = (
        dict(cast(Mapping[str, Any], raw_params)) if isinstance(raw_params, Mapping) else {}
    )
    _apply_desired_checks(checks_by_context, params.get("required_status_checks"))
    params["required_status_checks"] = [checks_by_context[key] for key in sorted(checks_by_context)]
    desired_copy["parameters"] = params
    return desired_copy


def merge_ruleset(
    current: Mapping[str, Any] | None,
    desired: Mapping[str, Any],
) -> dict[str, Any]:
    """Merge desired rules into an existing ruleset, preserving other rules (#761)."""
    merged = copy.deepcopy(dict(desired))
    if current is None:
        return merged

    raw_current_rules = current.get("rules")
    current_rules: list[Mapping[str, Any]] = (
        [
            cast(Mapping[str, Any], item)
            for item in cast(list[object], raw_current_rules)
            if isinstance(item, Mapping)
        ]
        if isinstance(raw_current_rules, list)
        else []
    )
    preserved_rules: list[dict[str, Any]] = [
        copy.deepcopy(dict(rule))
        for rule in current_rules
        if str(rule.get("type") or "") not in _MANAGED_RULE_TYPES
    ]

    raw_desired_rules = merged.get("rules")
    desired_rules: list[dict[str, Any]] = (
        [
            cast(dict[str, Any], item)
            for item in cast(list[object], raw_desired_rules)
            if isinstance(item, dict)
        ]
        if isinstance(raw_desired_rules, list)
        else []
    )

    combined_rules: list[dict[str, Any]] = []
    for rule in desired_rules:
        if rule.get("type") == "required_status_checks":
            combined_rules.append(_merge_required_status_checks_rule(current_rules, rule))
        elif rule.get("type") == "pull_request":
            combined_rules.append(_merge_pull_request_rule(current_rules, rule))
        else:
            combined_rules.append(rule)
    combined_rules.extend(preserved_rules)
    combined_rules.sort(key=_rule_sort_key)
    merged["rules"] = combined_rules
    return merged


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
    changed = sorted(
        k
        for k in _COMPARE_KEYS
        if _normalize_value(k, current.get(k)) != _normalize_value(k, desired.get(k))
    )
    return {
        "action": "update" if changed else "noop",
        "changed_keys": changed,
    }
