"""Pure Reflexion drift engine and query functions for the Model Room spine (#648, #649)."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any

from tau.contracts.system_model import (
    AssumptionSpec,
    ClaimAudit,
    DriftFinding,
    DriftReport,
    EvidenceLevel,
    ExtractedFact,
    StoreSpec,
    SystemModel,
)

_EVIDENCE_RANK: dict[EvidenceLevel, int] = {
    "types": 1,
    "db_constraint": 2,
    "pbt": 3,
    "mutation": 4,
    "simulated": 5,
    "model_checked": 6,
    "bounded_symbolic": 7,
    "inductive": 8,
    "lean_proved": 9,
    "runtime_monitor": 5,
}


def audit_claims(model: SystemModel) -> tuple[ClaimAudit, ...]:
    """Audit all GSN claims for evidence gaps, open defeaters, and unverified assumptions."""
    audits: list[ClaimAudit] = []
    for claim_id in sorted(model.claims):
        claim = model.claims[claim_id]
        unverified = tuple(
            aid
            for aid in claim.assumptions
            if aid in model.assumptions and model.assumptions[aid].status == "unverified"
        )
        req_rank = _EVIDENCE_RANK.get(claim.required_evidence, 0)
        obs_rank = _EVIDENCE_RANK.get(claim.observed_evidence, 0)
        evidence_gap = claim.observed_evidence != claim.required_evidence and obs_rank < req_rank
        audits.append(
            ClaimAudit(
                claim_id=claim.id,
                goal=claim.goal,
                property_class=claim.property_class,
                required_evidence=claim.required_evidence,
                observed_evidence=claim.observed_evidence,
                evidence_gap=evidence_gap,
                open_defeaters=claim.open_defeaters,
                unverified_assumptions=unverified,
            )
        )
    return tuple(audits)


def _check_store_placement(
    model: SystemModel,
    local_writes_by_store: dict[str, list[ExtractedFact]],
) -> tuple[list[DriftFinding], list[DriftFinding]]:
    convergences: list[DriftFinding] = []
    divergences: list[DriftFinding] = []
    for store_id in sorted(model.stores):
        store = model.stores[store_id]
        source = store.bound_to[0] if store.bound_to else ""
        if store.hosted_by == "backing.local_fs":
            convergences.append(
                DriftFinding(
                    kind="convergence",
                    category="store_placement",
                    subject_id=store_id,
                    source_path=source,
                    message=f"{store_id} is explicitly allowed on backing.local_fs ({store.role})",
                )
            )
            continue
        writes = local_writes_by_store.get(store_id, [])
        if not writes:
            convergences.append(
                DriftFinding(
                    kind="convergence",
                    category="store_placement",
                    subject_id=store_id,
                    source_path=source,
                    message=f"{store_id} has no local-disk write divergence",
                )
            )
            continue
        for fact in writes:
            divergences.append(
                DriftFinding(
                    kind="divergence",
                    category="store_placement",
                    subject_id=store_id,
                    source_path=fact.source_path,
                    message=(
                        f"{store_id} declares hosted_by={store.hosted_by} "
                        f"but {fact.source_path} performs local-disk writes ({fact.detail})"
                    ),
                )
            )
    return convergences, divergences


def _check_otp_supervision(
    model: SystemModel,
    supervised_by_process: dict[str, set[str]],
    defined_otp_modules: dict[str, ExtractedFact],
) -> tuple[list[DriftFinding], list[DriftFinding], list[DriftFinding]]:
    convergences: list[DriftFinding] = []
    divergences: list[DriftFinding] = []
    absences: list[DriftFinding] = []
    for proc_id in sorted(model.processes):
        proc = model.processes[proc_id]
        actual_children = supervised_by_process.get(proc_id, set())
        source = proc.bound_to[0] if proc.bound_to else ""
        for child in proc.supervised_children:
            if child in actual_children:
                convergences.append(
                    DriftFinding(
                        kind="convergence",
                        category="otp_supervision",
                        subject_id=proc_id,
                        source_path=source,
                        message=f"{child} is supervised under {proc_id}",
                    )
                )
            elif child in defined_otp_modules:
                mod_fact = defined_otp_modules[child]
                divergences.append(
                    DriftFinding(
                        kind="divergence",
                        category="otp_supervision",
                        subject_id=proc_id,
                        source_path=mod_fact.source_path,
                        message=(
                            f"{child} is implemented in {mod_fact.source_path} "
                            f"but not wired in {proc_id} supervision tree"
                        ),
                    )
                )
            else:
                absences.append(
                    DriftFinding(
                        kind="absence",
                        category="otp_supervision",
                        subject_id=proc_id,
                        source_path=source,
                        message=f"{child} declared under {proc_id} is missing from implementation",
                    )
                )
    return convergences, divergences, absences


def compute_reflexion_drift(
    model: SystemModel,
    facts: tuple[ExtractedFact, ...],
) -> DriftReport:
    """Compute Reflexion convergences, divergences, absences, and claim audits."""
    supervised_by_process: dict[str, set[str]] = {}
    defined_otp_modules: dict[str, ExtractedFact] = {}
    local_writes_by_store: dict[str, list[ExtractedFact]] = {}

    for fact in facts:
        if fact.kind == "otp_child_supervised":
            supervised_by_process.setdefault(fact.subject_id, set()).add(fact.detail)
        elif fact.kind == "otp_module_defined":
            defined_otp_modules[fact.detail] = fact
        elif fact.kind == "local_store_write":
            local_writes_by_store.setdefault(fact.subject_id, []).append(fact)

    store_conv, store_div = _check_store_placement(model, local_writes_by_store)
    otp_conv, otp_div, otp_abs = _check_otp_supervision(
        model, supervised_by_process, defined_otp_modules
    )

    return DriftReport(
        convergences=tuple([*store_conv, *otp_conv]),
        divergences=tuple([*store_div, *otp_div]),
        absences=tuple(otp_abs),
        claim_audits=audit_claims(model),
    )


def query_where(model: SystemModel, path: str) -> tuple[str, ...]:
    """Return all spine element IDs bound to a given repository path (exact or prefix)."""
    normalized = path.strip().lstrip("./")
    if not normalized:
        return ()
    matches: list[str] = []
    for proc in model.processes.values():
        if any(
            normalized == p or p.startswith(normalized) or normalized.startswith(p)
            for p in proc.bound_to
        ):
            matches.append(proc.id)
    for store in model.stores.values():
        if any(
            normalized == p or p.startswith(normalized) or normalized.startswith(p)
            for p in store.bound_to
        ):
            matches.append(store.id)
    for surface in model.surfaces.values():
        if any(
            normalized == p or p.startswith(normalized) or normalized.startswith(p)
            for p in surface.bound_to
        ):
            matches.append(surface.id)
    return tuple(sorted(set(matches)))


def query_owner(model: SystemModel, store_id: str) -> StoreSpec | None:
    """Return the StoreSpec (including owner_process and hosted_by) for a store ID."""
    return model.stores.get(store_id)


def query_assumptions(model: SystemModel) -> tuple[AssumptionSpec, ...]:
    """Return all registered explicit assumptions sorted by ID."""
    return tuple(model.assumptions[k] for k in sorted(model.assumptions))


def _neighbors(model: SystemModel, element_id: str) -> set[str]:
    related: set[str] = set()
    if element_id in model.stores:
        s = model.stores[element_id]
        related.add(s.hosted_by)
        related.add(s.owner_process)
    for s in model.stores.values():
        if element_id in (s.hosted_by, s.owner_process):
            related.add(s.id)
    for c in model.claims.values():
        if element_id == c.id:
            related.update(c.subjects)
            related.update(c.assumptions)
        elif element_id in c.subjects or element_id in c.assumptions:
            related.add(c.id)
    return related


def _expand_frontier(
    model: SystemModel,
    frontier: set[str],
    visited: set[str],
) -> tuple[set[str], list[tuple[str, str]]]:
    next_frontier: set[str] = set()
    edges: list[tuple[str, str]] = []
    for node in sorted(frontier):
        for nb in sorted(_neighbors(model, node)):
            edges.append((node, nb))
            if nb not in visited:
                visited.add(nb)
                next_frontier.add(nb)
    return next_frontier, edges


def query_view(model: SystemModel, element_id: str, depth: int = 1) -> dict[str, object]:
    """Return the neighborhood of a spine element up to `depth` hops."""
    frontier = {element_id}
    visited = {element_id}
    edges: list[tuple[str, str]] = []
    for _ in range(max(depth, 0)):
        frontier, step_edges = _expand_frontier(model, frontier, visited)
        edges.extend(step_edges)
    return {
        "root": element_id,
        "depth": depth,
        "nodes": sorted(visited),
        "edges": sorted(set(edges)),
    }


def query_impact(model: SystemModel, element_id: str) -> dict[str, tuple[str, ...]]:
    """Return downstream stores, claims, and processes impacted by `element_id`."""
    impacted_stores = tuple(
        sorted(s.id for s in model.stores.values() if element_id in (s.hosted_by, s.owner_process))
    )
    direct_and_stores = {element_id, *impacted_stores}
    impacted_claims = tuple(
        sorted(
            c.id
            for c in model.claims.values()
            if any(sub in direct_and_stores for sub in c.subjects) or element_id in c.assumptions
        )
    )
    impacted_processes = tuple(
        sorted({model.stores[sid].owner_process for sid in impacted_stores if sid in model.stores})
    )
    return {
        "stores": impacted_stores,
        "claims": impacted_claims,
        "processes": impacted_processes,
    }


def _element_payload(model: SystemModel, element_id: str) -> dict[str, Any] | None:
    for collection in (
        model.processes,
        model.backing_services,
        model.stores,
        model.surfaces,
        model.assumptions,
        model.claims,
        model.trust_boundaries,
        model.principals,
        model.repo_authority_bindings,
    ):
        if element_id in collection:
            return asdict(collection[element_id])
    return None


def _all_model_ids(model: SystemModel) -> set[str]:
    return (
        set(model.processes)
        | set(model.backing_services)
        | set(model.stores)
        | set(model.surfaces)
        | set(model.assumptions)
        | set(model.claims)
        | set(model.trust_boundaries)
        | set(model.principals)
        | set(model.repo_authority_bindings)
    )


def _binding_neighbors(model: SystemModel, element_id: str) -> set[str]:
    related: set[str] = set()
    if element_id in model.repo_authority_bindings:
        binding = model.repo_authority_bindings[element_id]
        related.add(binding.trust_boundary)
        related.update(
            pid
            for pid in (
                binding.author_principal,
                binding.review_principal,
                binding.approver_principal,
            )
            if pid is not None
        )
    for binding in model.repo_authority_bindings.values():
        if element_id in (
            binding.trust_boundary,
            binding.author_principal,
            binding.review_principal,
            binding.approver_principal,
        ):
            related.add(binding.id)
    return related


def _slice_neighbors(model: SystemModel, element_id: str) -> set[str]:
    related = _neighbors(model, element_id)
    if element_id in model.principals:
        related.add(model.principals[element_id].trust_boundary)
    for principal in model.principals.values():
        if principal.trust_boundary == element_id:
            related.add(principal.id)
    related.update(_binding_neighbors(model, element_id))
    return related


def _estimate_tokens(payload: dict[str, Any]) -> int:
    return len(json.dumps(payload, sort_keys=True)) // 4


def _finalize_slice_payload(
    target: str,
    budget: int,
    included_ids: list[str],
    elements: dict[str, dict[str, Any]],
    *,
    truncated: bool,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "target": target,
        "token_budget": budget,
        "estimated_tokens": 0,
        "truncated": truncated,
        "included_ids": included_ids,
        "elements": elements,
    }
    payload["estimated_tokens"] = _estimate_tokens(payload)
    payload["estimated_tokens"] = _estimate_tokens(payload)
    return payload


def build_model_slice(
    model: SystemModel,
    target: str,
    *,
    token_budget: int = 2000,
) -> dict[str, Any]:
    """Return a compact, token-budgeted neighborhood slice for a file path or spine ID."""
    if token_budget <= 0:
        raise ValueError("budget must be positive")

    all_ids = _all_model_ids(model)
    seeds = [target] if target in all_ids else [*query_where(model, target)]

    neighbor_ids: set[str] = set()
    for seed in seeds:
        neighbor_ids.update(_slice_neighbors(model, seed))
    ordered_ids = [*seeds, *sorted(neighbor_ids - set(seeds))]

    elements: dict[str, dict[str, Any]] = {}
    included_ids: list[str] = []
    truncated = False

    for eid in ordered_ids:
        item = _element_payload(model, eid)
        if item is None:
            continue
        candidate_elements = {**elements, eid: item}
        candidate_included = [*included_ids, eid]
        candidate = _finalize_slice_payload(
            target, token_budget, candidate_included, candidate_elements, truncated=False
        )
        if candidate["estimated_tokens"] > token_budget:
            if not included_ids:
                elements = candidate_elements
                included_ids = candidate_included
            truncated = True
            break
        elements = candidate_elements
        included_ids = candidate_included

    return _finalize_slice_payload(
        target, token_budget, included_ids, elements, truncated=truncated
    )
