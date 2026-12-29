"""Pure Reflexion drift engine and query functions for the Model Room spine (#648, #649)."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any

from tau.contracts.system_model import (
    AssumptionSpec,
    BehaviorSpec,
    ClaimAudit,
    DriftFinding,
    DriftReport,
    EvidenceLevel,
    ExtractedFact,
    StoreSpec,
    SystemModel,
    TraceReport,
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


def _behavior_redundancy_finding(behavior: BehaviorSpec) -> DriftFinding | None:
    if len(behavior.implemented_by) <= 1:
        return None
    source = behavior.implemented_by[0]
    missing: list[str] = []
    if not (behavior.multi_impl_rationale and behavior.multi_impl_rationale.strip()):
        missing.append("multi_impl_rationale")
    if not (behavior.conformance_suite and behavior.conformance_suite.strip()):
        missing.append("conformance_suite")
    if missing:
        return DriftFinding(
            kind="divergence",
            category="behavior_redundancy",
            subject_id=behavior.id,
            source_path=source,
            message=(
                f"{behavior.id} has {len(behavior.implemented_by)} implementations "
                f"but is missing required {', '.join(missing)}"
            ),
        )
    return DriftFinding(
        kind="convergence",
        category="behavior_redundancy",
        subject_id=behavior.id,
        source_path=source,
        message=(
            f"{behavior.id} multi-implementation is justified and backed by "
            f"{behavior.conformance_suite}"
        ),
    )


def _check_behavior_path(
    behavior_id: str,
    rel_path: str,
    *,
    existing: set[str],
    category: str,
    label: str,
) -> DriftFinding:
    if rel_path in existing:
        return DriftFinding(
            kind="convergence",
            category=category,
            subject_id=behavior_id,
            source_path=rel_path,
            message=f"{behavior_id} {label} {rel_path} exists",
        )
    return DriftFinding(
        kind="absence",
        category=category,
        subject_id=behavior_id,
        source_path=rel_path,
        message=f"{behavior_id} {label} {rel_path} is missing from repository",
    )


def _check_behaviors(
    model: SystemModel,
    existing_paths_by_behavior: dict[str, set[str]],
) -> tuple[list[DriftFinding], list[DriftFinding], list[DriftFinding]]:
    convergences: list[DriftFinding] = []
    divergences: list[DriftFinding] = []
    absences: list[DriftFinding] = []
    for behavior_id in sorted(model.behaviors):
        behavior = model.behaviors[behavior_id]
        redundancy = _behavior_redundancy_finding(behavior)
        if redundancy is not None:
            (divergences if redundancy.kind == "divergence" else convergences).append(redundancy)
        existing = existing_paths_by_behavior.get(behavior_id, set())
        for impl_path in behavior.implemented_by:
            finding = _check_behavior_path(
                behavior_id,
                impl_path,
                existing=existing,
                category="behavior_binding",
                label="implementation path",
            )
            (convergences if finding.kind == "convergence" else absences).append(finding)
        if behavior.conformance_suite and behavior.conformance_suite.strip():
            finding = _check_behavior_path(
                behavior_id,
                behavior.conformance_suite,
                existing=existing,
                category="behavior_conformance",
                label="conformance_suite",
            )
            (convergences if finding.kind == "convergence" else absences).append(finding)
    return convergences, divergences, absences


def compute_reflexion_drift(
    model: SystemModel,
    facts: tuple[ExtractedFact, ...],
) -> DriftReport:
    """Compute Reflexion convergences, divergences, absences, and claim audits."""
    supervised_by_process: dict[str, set[str]] = {}
    defined_otp_modules: dict[str, ExtractedFact] = {}
    local_writes_by_store: dict[str, list[ExtractedFact]] = {}
    existing_paths_by_behavior: dict[str, set[str]] = {}

    for fact in facts:
        if fact.kind == "otp_child_supervised":
            supervised_by_process.setdefault(fact.subject_id, set()).add(fact.detail)
        elif fact.kind == "otp_module_defined":
            defined_otp_modules[fact.detail] = fact
        elif fact.kind == "local_store_write":
            local_writes_by_store.setdefault(fact.subject_id, []).append(fact)
        elif fact.kind == "bound_path_exists":
            existing_paths_by_behavior.setdefault(fact.subject_id, set()).add(fact.source_path)

    store_conv, store_div = _check_store_placement(model, local_writes_by_store)
    otp_conv, otp_div, otp_abs = _check_otp_supervision(
        model, supervised_by_process, defined_otp_modules
    )
    beh_conv, beh_div, beh_abs = _check_behaviors(model, existing_paths_by_behavior)

    return DriftReport(
        convergences=tuple([*store_conv, *otp_conv, *beh_conv]),
        divergences=tuple([*store_div, *otp_div, *beh_div]),
        absences=tuple([*otp_abs, *beh_abs]),
        claim_audits=audit_claims(model),
    )


def _normalize_repo_path(raw: str) -> str:
    normalized = raw.strip()
    while normalized.startswith("./"):
        normalized = normalized[2:]
    normalized = normalized.rstrip("/")
    return "" if normalized == "." else normalized


def _path_matches(normalized: str, bound_paths: tuple[str, ...]) -> bool:
    for raw in bound_paths:
        p = _normalize_repo_path(raw)
        if not p:
            continue
        if normalized == p or p.startswith(f"{normalized}/") or normalized.startswith(f"{p}/"):
            return True
    return False


def query_where(model: SystemModel, path: str) -> tuple[str, ...]:
    """Return all spine element IDs bound to a given repository path (exact or prefix)."""
    normalized = _normalize_repo_path(path)
    if not normalized:
        return ()
    candidates = [
        *((proc.id, proc.bound_to) for proc in model.processes.values()),
        *((store.id, store.bound_to) for store in model.stores.values()),
        *((surface.id, surface.bound_to) for surface in model.surfaces.values()),
        *((adapter.id, (adapter.path,)) for adapter in model.transitional_store_adapters.values()),
        *((behavior.id, behavior.implemented_by) for behavior in model.behaviors.values()),
    ]
    return tuple(sorted({eid for eid, paths in candidates if _path_matches(normalized, paths)}))


def query_owner(model: SystemModel, store_id: str) -> StoreSpec | None:
    """Return the StoreSpec (including owner_process and hosted_by) for a store ID."""
    return model.stores.get(store_id)


def query_assumptions(model: SystemModel) -> tuple[AssumptionSpec, ...]:
    """Return all registered explicit assumptions sorted by ID."""
    return tuple(model.assumptions[k] for k in sorted(model.assumptions))


def _behavior_neighbors(model: SystemModel, element_id: str) -> set[str]:
    related: set[str] = set()
    if element_id in model.behaviors:
        b = model.behaviors[element_id]
        related.update(b.surfaces)
        related.update(b.claims)
    for b in model.behaviors.values():
        if element_id in b.surfaces or element_id in b.claims:
            related.add(b.id)
    return related


def _transitional_adapter_neighbors(model: SystemModel, element_id: str) -> set[str]:
    related: set[str] = set()
    if element_id in model.transitional_store_adapters:
        adapter = model.transitional_store_adapters[element_id]
        if adapter.store is not None:
            related.add(adapter.store)
    for adapter in model.transitional_store_adapters.values():
        if adapter.store == element_id:
            related.add(adapter.id)
    return related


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
    related.update(_transitional_adapter_neighbors(model, element_id))
    related.update(_behavior_neighbors(model, element_id))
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
        model.transitional_store_adapters,
        model.surfaces,
        model.assumptions,
        model.behaviors,
        model.claims,
        model.trust_boundaries,
        model.principals,
        model.repo_authority_bindings,
        model.review_groups,
        model.review_policies,
        model.rollout_policies,
        model.ci_worker_pools,
    ):
        if element_id in collection:
            return asdict(collection[element_id])
    for policy in model.rollout_policies.values():
        if element_id in policy.targets:
            return asdict(policy.targets[element_id])
    for pool in model.ci_worker_pools.values():
        if element_id in pool.workers:
            return asdict(pool.workers[element_id])
    return None


def _all_model_ids(model: SystemModel) -> set[str]:
    return (
        set(model.processes)
        | set(model.backing_services)
        | set(model.stores)
        | set(model.transitional_store_adapters)
        | set(model.surfaces)
        | set(model.assumptions)
        | set(model.behaviors)
        | set(model.claims)
        | set(model.trust_boundaries)
        | set(model.principals)
        | set(model.repo_authority_bindings)
        | set(model.review_groups)
        | set(model.review_policies)
        | set(model.rollout_policies)
        | {tid for policy in model.rollout_policies.values() for tid in policy.targets}
        | set(model.ci_worker_pools)
        | {wid for pool in model.ci_worker_pools.values() for wid in pool.workers}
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
    related.update(_review_neighbors(model, element_id))
    related.update(_rollout_neighbors(model, element_id))
    related.update(_ci_pool_neighbors(model, element_id))
    return related


def _review_neighbors(model: SystemModel, element_id: str) -> set[str]:
    related: set[str] = set()
    if element_id in model.review_groups:
        group = model.review_groups[element_id]
        related.add(group.trust_boundary)
        related.update(group.members)
    for group in model.review_groups.values():
        if element_id == group.trust_boundary or element_id in group.members:
            related.add(group.id)
    if element_id in model.review_policies:
        policy = model.review_policies[element_id]
        related.add(policy.trust_boundary)
        related.update(q.group for q in policy.draft_to_ready.quorums)
        related.update(q.group for q in policy.ready_to_merge.quorums)
    for policy in model.review_policies.values():
        policy_groups = {
            *(q.group for q in policy.draft_to_ready.quorums),
            *(q.group for q in policy.ready_to_merge.quorums),
        }
        if element_id == policy.trust_boundary or element_id in policy_groups:
            related.add(policy.id)
    return related


def _rollout_neighbors(model: SystemModel, element_id: str) -> set[str]:
    related: set[str] = set()
    if element_id in model.rollout_policies:
        policy = model.rollout_policies[element_id]
        related.add(policy.trust_boundary)
        related.update(policy.targets)
    for policy in model.rollout_policies.values():
        if element_id == policy.trust_boundary or element_id in policy.targets:
            related.add(policy.id)
        if element_id in policy.targets:
            related.add(policy.targets[element_id].trust_boundary)
        elif element_id == policy.trust_boundary:
            related.update(policy.targets)
    return related


def _ci_pool_neighbors(model: SystemModel, element_id: str) -> set[str]:
    related: set[str] = set()
    if element_id in model.ci_worker_pools:
        pool = model.ci_worker_pools[element_id]
        related.add(pool.trust_boundary)
        related.add(pool.ci_principal)
        related.update(pool.workers)
    for pool in model.ci_worker_pools.values():
        if element_id in (pool.trust_boundary, pool.ci_principal) or element_id in pool.workers:
            related.add(pool.id)
        if element_id in pool.workers:
            related.add(pool.workers[element_id].trust_boundary)
        elif element_id == pool.trust_boundary:
            related.update(pool.workers)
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


def _claim_blind_spots(model: SystemModel, claim_ids: tuple[str, ...]) -> list[str]:
    if not claim_ids:
        return ["no GSN #Claim covers this target"]
    audits = {audit.claim_id: audit for audit in audit_claims(model)}
    spots: list[str] = []
    for cid in claim_ids:
        audit = audits.get(cid)
        if audit is None:
            continue
        if audit.evidence_gap:
            spots.append(
                f"{cid}: evidence gap "
                f"(observed={audit.observed_evidence} < required={audit.required_evidence})"
            )
        spots.extend(f"{cid}: open defeater: {defeater}" for defeater in audit.open_defeaters)
        spots.extend(f"{cid}: unverified assumption {aid}" for aid in audit.unverified_assumptions)
    return spots


def _behavior_blind_spots(model: SystemModel, behavior_ids: tuple[str, ...]) -> list[str]:
    if not behavior_ids:
        return ["no #Behavior covers this target"]
    spots: list[str] = []
    for bid in behavior_ids:
        finding = _behavior_redundancy_finding(model.behaviors[bid])
        if finding is not None and finding.kind == "divergence":
            spots.append(finding.message)
    return spots


def _transitional_adapter_blind_spots(
    model: SystemModel,
    reached_ids: set[str],
    normalized_target: str,
) -> list[str]:
    spots: list[str] = []
    for adapter_id in sorted(model.transitional_store_adapters):
        adapter = model.transitional_store_adapters[adapter_id]
        if adapter.reason_kind != "migration_in_flight":
            continue
        matched = (
            adapter_id in reached_ids
            or (adapter.store is not None and adapter.store in reached_ids)
            or (bool(normalized_target) and _path_matches(normalized_target, (adapter.path,)))
        )
        if not matched:
            continue
        store_note = f" (store={adapter.store})" if adapter.store else ""
        spots.append(
            f"transitional local-file store adapter {adapter.id} ({adapter.path}){store_note}: "
            f"reason_kind={adapter.reason_kind}, tracking_issue={adapter.tracking_issue}, "
            f"sunset_trigger={adapter.sunset_trigger}"
        )
    return spots


def trace_target(model: SystemModel, target: str) -> TraceReport:
    """Return a Blast-Radius & Blind-Spots trace for a repo path or spine ID (#672)."""
    normalized = _normalize_repo_path(target)
    all_ids = _all_model_ids(model)
    if target in all_ids:
        seeds = {target}
    elif normalized in all_ids:
        seeds = {normalized}
    else:
        seeds = set(query_where(model, normalized))

    reached = set(seeds)
    for sid in list(seeds):
        reached.update(_neighbors(model, sid))

    behaviors = tuple(sorted(eid for eid in reached if eid in model.behaviors))
    processes = tuple(sorted(eid for eid in reached if eid in model.processes))
    stores = tuple(sorted(eid for eid in reached if eid in model.stores))
    surfaces = tuple(sorted(eid for eid in reached if eid in model.surfaces))
    claims = tuple(sorted(eid for eid in reached if eid in model.claims))
    transitional_spots = _transitional_adapter_blind_spots(model, reached, normalized)

    if not any((behaviors, processes, stores, surfaces, claims, transitional_spots)):
        blind_spots: tuple[str, ...] = (
            "unmodeled target: no behaviors, processes, stores, surfaces, or claims "
            "reference this target",
        )
    else:
        blind_spots = tuple(
            [
                *transitional_spots,
                *_behavior_blind_spots(model, behaviors),
                *_claim_blind_spots(model, claims),
            ]
        )

    return TraceReport(
        target=target,
        behaviors=behaviors,
        processes=processes,
        stores=stores,
        surfaces=surfaces,
        claims=claims,
        blind_spots=blind_spots,
    )
