"""Resource-oriented actions for `tau model` (#648, #649)."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from tau.contracts.system_model import ReflexionDriftReport, SystemModel, SystemModelPort
from tau.domain.system_model import (
    audit_claims,
    compute_reflexion_drift,
    query_assumptions,
    query_impact,
    query_owner,
    query_view,
    query_where,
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
        "surfaces": len(model.surfaces),
        "assumptions": len(model.assumptions),
        "claims": len(model.claims),
        "convergences": len(report.convergences),
        "divergences": len(report.divergences),
        "absences": len(report.absences),
        "drift_count": report.drift_count,
        "open_defeater_count": report.open_defeater_count,
    }


def get(
    element_id: str | None = None,
    *,
    where: str | None = None,
    owner: str | None = None,
    impact: str | None = None,
    repo_root: Path | None = None,
    system_model: SystemModelPort,
) -> dict[str, Any]:
    """Query a spine element, path binding (`where`), store `owner`, or `impact`."""
    model = system_model.load_model(repo_root=repo_root)
    if where is not None:
        result: dict[str, Any] = {"where": where, "matches": [*query_where(model, where)]}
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
        result = {"error": "specify an element_id, --where, --owner, or --impact"}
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
        "surfaces": sorted(model.surfaces),
        "assumptions": sorted(model.assumptions),
        "claims": sorted(model.claims),
    }
