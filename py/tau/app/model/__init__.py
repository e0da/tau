"""Resource-oriented actions for `tau model` (#648, #649)."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from tau.contracts.system_model import (
    ReflexionDriftReport,
    SystemModel,
    SystemModelPort,
    TraceReport,
)
from tau.domain.system_model import (
    audit_claims,
    build_model_slice,
    compute_reflexion_drift,
    query_assumptions,
    query_impact,
    query_owner,
    query_view,
    query_where,
    trace_target,
)


def check(
    *,
    repo_root: Path | None = None,
    system_model: SystemModelPort,
) -> ReflexionDriftReport:
    """Validate the system model and compute full Reflexion drift."""
    model = system_model.load_model(repo_root=repo_root)
    facts = system_model.extract_facts(model, repo_root=repo_root)
    return compute_reflexion_drift(model, facts)


def drift(
    *,
    repo_root: Path | None = None,
    system_model: SystemModelPort,
) -> ReflexionDriftReport:
    """Compute Reflexion drift (convergences, divergences, absences, claim audits)."""
    model = system_model.load_model(repo_root=repo_root)
    facts = system_model.extract_facts(model, repo_root=repo_root)
    return compute_reflexion_drift(model, facts)


def status(
    *,
    repo_root: Path | None = None,
    system_model: SystemModelPort,
) -> dict[str, Any]:
    """Summarize spine entity counts, drift count, and open defeaters."""
    model = system_model.load_model(repo_root=repo_root)
    facts = system_model.extract_facts(model, repo_root=repo_root)
    report = compute_reflexion_drift(model, facts)
    return {
        "processes": len(model.processes),
        "backing_services": len(model.backing_services),
        "stores": len(model.stores),
        "transitional_store_adapters": len(model.transitional_store_adapters),
        "migration_in_flight_adapters": [
            {
                "id": adapter.id,
                "path": adapter.path,
                "store": adapter.store,
                "tracking_issue": adapter.tracking_issue,
                "sunset_trigger": adapter.sunset_trigger,
            }
            for adapter in sorted(
                (
                    a
                    for a in model.transitional_store_adapters.values()
                    if a.reason_kind == "migration_in_flight"
                ),
                key=lambda a: a.id,
            )
        ],
        "surfaces": len(model.surfaces),
        "assumptions": len(model.assumptions),
        "behaviors": len(model.behaviors),
        "claims": len(model.claims),
        "convergences": len(report.convergences),
        "divergences": len(report.divergences),
        "absences": len(report.absences),
        "drift_count": report.drift_count,
        "open_defeater_count": report.open_defeater_count,
    }


def get(  # noqa: PLR0913
    element_id: str | None = None,
    *,
    where: str | None = None,
    owner: str | None = None,
    impact: str | None = None,
    slice_target: str | None = None,
    trace_target_id: str | None = None,
    budget: int = 2000,
    repo_root: Path | None = None,
    system_model: SystemModelPort,
) -> dict[str, Any]:
    """Query a spine element, path binding, store owner, impact, `--slice`, or `--trace`."""
    model = system_model.load_model(repo_root=repo_root)
    if trace_target_id is not None:
        result: dict[str, Any] = asdict(trace_target(model, trace_target_id))
    elif slice_target is not None:
        result = build_model_slice(model, slice_target, token_budget=budget)
    elif where is not None:
        result = {"where": where, "matches": [*query_where(model, where)]}
    elif owner is not None:
        spec = query_owner(model, owner)
        result = {"owner": owner, "store": asdict(spec) if spec is not None else None}
    elif impact is not None:
        imp = query_impact(model, impact)
        result = {
            "impact": impact,
            "stores": [*imp["stores"]],
            "claims": [*imp["claims"]],
            "processes": [*imp["processes"]],
        }
    elif element_id is not None:
        result = query_view(model, element_id, depth=1)
    else:
        result = {"error": "specify an element_id, --where, --owner, --impact, or --slice"}
    return result


def list(
    *,
    assumptions: bool = False,
    claims: bool = False,
    repo_root: Path | None = None,
    system_model: SystemModelPort,
) -> dict[str, Any]:
    """List spine elements, explicit assumptions, or audited GSN claims."""
    model: SystemModel = system_model.load_model(repo_root=repo_root)
    if assumptions:
        return {"assumptions": [asdict(a) for a in query_assumptions(model)]}
    if claims:
        return {"claims": [asdict(c) for c in audit_claims(model)]}
    return {
        "processes": sorted(model.processes),
        "backing_services": sorted(model.backing_services),
        "stores": sorted(model.stores),
        "transitional_store_adapters": sorted(model.transitional_store_adapters),
        "surfaces": sorted(model.surfaces),
        "assumptions": sorted(model.assumptions),
        "behaviors": sorted(model.behaviors),
        "claims": sorted(model.claims),
    }


def explain(
    target: str,
    *,
    repo_root: Path | None = None,
    system_model: SystemModelPort,
) -> TraceReport:
    """Return a Blast-Radius & Blind-Spots trace for a repo path or spine ID (#672)."""
    model = system_model.load_model(repo_root=repo_root)
    return trace_target(model, target)
