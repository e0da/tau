"""`repo`: the tau monorepo this process runs in and declarative repo ruleset sync."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tau.contracts.ruleset import Rulesets
from tau.domain.ruleset import (
    DEFAULT_REQUIRED_CHECKS,
    build_protect_main_ruleset,
    diff_ruleset,
    merge_ruleset,
    validate_ruleset_invariants,
)


def get(start: Path | None = None) -> Path:
    """Locate the tau monorepo root containing mise.toml and schemas/."""
    origin = start if start is not None else Path.cwd()
    for candidate in (origin, *origin.parents):
        if (candidate / "mise.toml").is_file() and (candidate / "schemas").is_dir():
            return candidate
    raise FileNotFoundError(f"Could not locate tau repo root from {origin}")


def sync(  # noqa: PLR0913
    repository: str,
    *,
    review_app_id: int,
    required_checks: tuple[str, ...] = DEFAULT_REQUIRED_CHECKS,
    name: str = "protect-main",
    strict_status_checks: bool = False,
    authority_mode: str = "three_principal",
    required_approvals: int | None = None,
    apply: bool = False,
    rulesets: Rulesets,
) -> dict[str, Any]:
    """Plan (or apply) the canonical `protect-main` branch ruleset for `repository`."""
    base_desired = build_protect_main_ruleset(
        review_app_id=review_app_id,
        required_checks=required_checks,
        name=name,
        strict_status_checks=strict_status_checks,
        authority_mode=authority_mode,
        required_approvals=required_approvals,
    )

    existing_list = rulesets.list_rulesets(repository)
    matched = next((item for item in existing_list if item.get("name") == name), None)
    ruleset_id: int | None = None
    current: dict[str, Any] | None = None
    if (
        matched is not None
        and isinstance(matched.get("id"), int)
        and not isinstance(matched.get("id"), bool)
    ):
        ruleset_id = int(matched["id"])
        current = rulesets.get_ruleset(repository, ruleset_id)

    desired = merge_ruleset(current, base_desired)
    violations = validate_ruleset_invariants(
        desired,
        authority_mode=authority_mode,
        required_approvals=required_approvals,
    )
    if violations:
        model_ref = "Model 0026" if authority_mode == "review_quorum" else "Model 0023"
        raise ValueError(
            f"Desired ruleset violates {model_ref} invariants: " + "; ".join(violations)
        )

    diff = diff_ruleset(current, desired)
    action = str(diff["action"])
    applied = False
    if apply:
        if action == "create":
            created = rulesets.create_ruleset(repository, desired)
            if isinstance(created.get("id"), int) and not isinstance(created.get("id"), bool):
                ruleset_id = int(created["id"])
            applied = True
        elif action == "update" and ruleset_id is not None:
            rulesets.update_ruleset(repository, ruleset_id, desired)
            applied = True

    return {
        "repo": repository,
        "name": name,
        "ruleset_id": ruleset_id,
        "action": action,
        "changed_keys": diff["changed_keys"],
        "applied": applied,
        "desired": desired,
    }
