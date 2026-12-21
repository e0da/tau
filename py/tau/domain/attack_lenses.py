"""Pure domain routing for Axis 3 Adversarial Red-Team Attack Lenses (#668).

Deterministically maps touched repository paths and bound ``SystemModel`` subjects
to required Attack Lenses, review tiers, cross-model reviewer harnesses, and
Mandatory Falsification Evidence validation with zero I/O.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from tau.contracts.system_model import (
    ClaimAudit,
    SystemModel,
    TrustBoundarySpec,
)
from tau.domain.pr_classify import is_test_path
from tau.domain.system_model import audit_claims, query_where

AttackLensId = Literal[
    "deployment_reality",
    "hostile_input",
    "concurrency_crash_replay",
    "security_trust_boundary",
    "silent_fallback_tautology",
]

ReviewTier = Literal["tier_0", "tier_1", "tier_2"]

TriggerSourceKind = Literal[
    "path",
    "process",
    "store",
    "surface",
    "behavior",
    "claim",
    "backing_service",
]

ALL_ATTACK_LENSES: tuple[AttackLensId, ...] = (
    "deployment_reality",
    "hostile_input",
    "concurrency_crash_replay",
    "security_trust_boundary",
    "silent_fallback_tautology",
)

HIGH_RISK_LENSES: frozenset[AttackLensId] = frozenset(
    {
        "deployment_reality",
        "concurrency_crash_replay",
        "security_trust_boundary",
    }
)

_MIN_TIER2_LENSES = 2
_MIN_TIER2_SUBJECTS = 2
_DEFAULT_TIER2_PATH_THRESHOLD = 5
_DEFAULT_MIN_HYPOTHESES = 2


@dataclass(frozen=True, slots=True)
class AttackLensSpec:
    """Canonical specification of one named Axis 3 Attack Lens."""

    id: AttackLensId
    name: str
    question: str
    focus_areas: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class LensTrigger:
    """Concrete deterministic trigger explaining why an Attack Lens was selected."""

    source_kind: TriggerSourceKind
    source_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class SelectedAttackLens:
    """An Attack Lens selected for a diff together with its deduplicated triggers."""

    lens: AttackLensSpec
    triggers: tuple[LensTrigger, ...]


@dataclass(frozen=True, slots=True)
class AttackLensSelection:
    """Deterministic Axis 3 review routing result for a set of touched paths."""

    touched_paths: tuple[str, ...]
    matched_subjects: tuple[str, ...]
    tier: ReviewTier
    selected_lenses: tuple[SelectedAttackLens, ...]
    unmodeled_paths: tuple[str, ...]

    @property
    def lens_ids(self) -> tuple[AttackLensId, ...]:
        """Return selected lens IDs in canonical order."""
        return tuple(item.lens.id for item in self.selected_lenses)

    @property
    def requires_red_team(self) -> bool:
        """Return True when the diff requires Axis 3 Adversarial Red-Team fan-out."""
        return self.tier == "tier_2" and bool(self.selected_lenses)


@dataclass(frozen=True, slots=True)
class FalsificationHypothesis:
    """One recorded attack hypothesis attempted during Axis 3 red-team review."""

    lens_id: AttackLensId
    hypothesis: str
    why_resisted: str


@dataclass(frozen=True, slots=True)
class FalsificationBreak:
    """One concrete break or counterexample discovered during Axis 3 review."""

    lens_id: AttackLensId
    location: str
    counterexample: str
    violated_invariant: str


@dataclass(frozen=True, slots=True)
class FalsificationEvidence:
    """Structured Axis 3 falsification verdict record enforcing the no-rubber-stamp rule."""

    verdict: Literal["pass", "fail"]
    hypotheses: tuple[FalsificationHypothesis, ...] = ()
    breaks: tuple[FalsificationBreak, ...] = ()


ATTACK_LENS_CATALOG: dict[AttackLensId, AttackLensSpec] = {
    "deployment_reality": AttackLensSpec(
        id="deployment_reality",
        name="Deployment Reality",
        question=(
            "Does it boot and run cleanly in the actual production artifact "
            "(container, Homebrew/wheel tarball) with zero dev-only binaries or files?"
        ),
        focus_areas=(
            "container_and_packaging_manifests",
            "production_entrypoints_and_composition",
            "runtime_paths_and_missing_assets",
        ),
    ),
    "hostile_input": AttackLensSpec(
        id="hostile_input",
        name="Hostile Input & Type Confusion",
        question=(
            "How does it handle bracketed query params (?x[]=1), int64 overflows, "
            "truncated JSONL, null/empty/oversized payloads, and path traversal?"
        ),
        focus_areas=(
            "boundary_parsing_and_type_coercion",
            "oversized_truncated_and_malformed_payloads",
            "path_and_argument_injection",
        ),
    ),
    "concurrency_crash_replay": AttackLensSpec(
        id="concurrency_crash_replay",
        name="Concurrency, Crash, Replay & Poison Pill",
        question=(
            "What fails under simultaneous processes, mid-flight crash at step k, "
            "duplicate deliveries, or index-0 malformed record head-of-line blocking?"
        ),
        focus_areas=(
            "concurrent_writers_and_locking",
            "crash_recovery_and_idempotent_replay",
            "poison_pill_head_of_line_blocking",
        ),
    ),
    "security_trust_boundary": AttackLensSpec(
        id="security_trust_boundary",
        name="Security, Trust-Boundary & Secret Isolation",
        question=(
            "Can an actor perform cross-domain writes, escalate capabilities, sprawl "
            "credentials, bypass RLS, or leak private data across the public boundary?"
        ),
        focus_areas=(
            "trust_boundary_and_capability_isolation",
            "secret_vault_custody_and_public_boundary",
            "tenant_rls_and_workflow_permissions",
        ),
    ),
    "silent_fallback_tautology": AttackLensSpec(
        id="silent_fallback_tautology",
        name="Silent Fallback, Stub & Tautology",
        question=(
            "Can a broken implementation pass every new test, did a test mock away the "
            "real bug or weaken a check, or does a silent fallback mask a failure?"
        ),
        focus_areas=(
            "test_vacuity_and_goal_hacking",
            "silent_fallback_and_placeholder_stubs",
            "tautological_assertions_and_defeaters",
        ),
    ),
}

_DOC_ONLY_EXACT = frozenset({"README.md", "GLOSSARY.md", "CHANGELOG.md", "LICENSE"})
_DOC_ONLY_PREFIXES = ("docs/", "schemas/generated/")

_DEPLOYMENT_EXACT = frozenset(
    {
        "Dockerfile",
        "Containerfile",
        "Brewfile",
        "mise.toml",
        "lefthook.yml",
        "pyproject.toml",
        "mix.exs",
        "Cargo.toml",
        "package.json",
    }
)
_DEPLOYMENT_PREFIXES = (".github/workflows/", "Formula/", "scripts/")
_DEPLOYMENT_SEGMENTS = frozenset({"entrypoints", "composition", "packaging", "release", "deploy"})

_HOSTILE_INPUT_PREFIXES = ("schemas/",)
_HOSTILE_INPUT_SEGMENTS = frozenset({"entrypoints", "adapters"})
_HOSTILE_INPUT_TOKENS = ("router", "parser", "decode", "webhook", "http", "cli")

_CONCURRENCY_TOKENS = (
    "outbox",
    "journal",
    "bus",
    "nats",
    "queue",
    "worker",
    "supervisor",
    "migration",
    "migrations",
    "lock",
    "peel",
    "stack",
    "trigger",
    "async",
    "concurrent",
    "replay",
)

_SECURITY_EXACT = frozenset(
    {
        "schemas/security_model.cue",
        "schemas/system_model.cue",
        "schemas/policy_algebra.cue",
    }
)
_SECURITY_PREFIXES = (".github/workflows/",)
_SECURITY_TOKENS = (
    "auth",
    "vault",
    "secret",
    "secrets",
    "credential",
    "token",
    "security",
    "rls",
    "policy",
    "hook",
    "hooks",
    "pr_gate",
    "github_app",
    "boundary",
    "permission",
)

_TAUTOLOGY_PREFIXES = ("models/",)
_TAUTOLOGY_SEGMENTS = frozenset({"domain"})
_TAUTOLOGY_TOKENS = ("gate", "check", "lint", "verify", "audit")

_INBOUND_SURFACE_KINDS = frozenset({"http", "web", "cli", "harness_hook", "git_hook"})
_SECURITY_SURFACE_KINDS = frozenset({"http", "web", "harness_hook", "git_hook"})
_CONCURRENCY_BACKING_KINDS = frozenset({"relational_db", "message_bus"})
_SECURITY_CLAIM_TOKENS = ("rls", "private", "trust_boundary", "sovereignty", "secret", "auth")


def get_attack_lens(lens_id: AttackLensId) -> AttackLensSpec:
    """Return the canonical ``AttackLensSpec`` for a lens identifier."""
    return ATTACK_LENS_CATALOG[lens_id]


def _normalize_path(raw: str) -> str:
    cleaned = raw.strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.rstrip("/")
    return "" if cleaned == "." else cleaned


def _is_doc_only_path(path: str) -> bool:
    if path in _DOC_ONLY_EXACT or path.endswith(".md"):
        return True
    return path.startswith(_DOC_ONLY_PREFIXES)


_TOKEN_SPLIT_RE = re.compile(r"[-_]+")


def _identifier_tokens(text: str) -> frozenset[str]:
    tokens: set[str] = set()
    for segment in text.lower().split("/"):
        for part in segment.split("."):
            if not part:
                continue
            tokens.add(part)
            words = [w for w in _TOKEN_SPLIT_RE.split(part) if w]
            tokens.update(words)
            tokens.update(f"{words[i]}_{words[i + 1]}" for i in range(len(words) - 1))
    return frozenset(tokens)


def _has_token(path: str, tokens: tuple[str, ...]) -> bool:
    return bool(_identifier_tokens(path).intersection(tokens))


def _add_trigger(
    triggers_by_lens: dict[AttackLensId, list[LensTrigger]],
    lens_id: AttackLensId,
    trigger: LensTrigger,
) -> None:
    triggers_by_lens.setdefault(lens_id, []).append(trigger)


def _apply_path_rules(
    path: str,
    triggers: dict[AttackLensId, list[LensTrigger]],
) -> None:
    if _is_doc_only_path(path):
        return
    parts = set(path.split("/"))
    basename = path.rsplit("/", 1)[-1]

    if (
        basename in _DEPLOYMENT_EXACT
        or basename.startswith(("Dockerfile.", "docker-compose"))
        or path.startswith(_DEPLOYMENT_PREFIXES)
        or bool(parts & _DEPLOYMENT_SEGMENTS)
    ):
        _add_trigger(
            triggers,
            "deployment_reality",
            LensTrigger("path", path, "deployment, packaging, or entrypoint path"),
        )

    if (
        path.startswith(_HOSTILE_INPUT_PREFIXES)
        or bool(parts & _HOSTILE_INPUT_SEGMENTS)
        or _has_token(path, _HOSTILE_INPUT_TOKENS)
    ):
        _add_trigger(
            triggers,
            "hostile_input",
            LensTrigger("path", path, "inbound boundary, schema, or parser path"),
        )

    if _has_token(path, _CONCURRENCY_TOKENS):
        _add_trigger(
            triggers,
            "concurrency_crash_replay",
            LensTrigger("path", path, "stateful, async, queue, outbox, or stack path"),
        )

    if (
        path in _SECURITY_EXACT
        or path.startswith(_SECURITY_PREFIXES)
        or _has_token(path, _SECURITY_TOKENS)
    ):
        _add_trigger(
            triggers,
            "security_trust_boundary",
            LensTrigger("path", path, "security, trust-boundary, secret, or workflow path"),
        )

    if (
        is_test_path(path)
        or path.endswith(".feature")
        or path.startswith(_TAUTOLOGY_PREFIXES)
        or bool(parts & _TAUTOLOGY_SEGMENTS)
        or _has_token(path, _TAUTOLOGY_TOKENS)
    ):
        _add_trigger(
            triggers,
            "silent_fallback_tautology",
            LensTrigger("path", path, "test, formal model, domain logic, or verifier path"),
        )


def _expand_related_subjects(model: SystemModel, direct_ids: set[str]) -> set[str]:
    expanded = set(direct_ids)
    for sid in list(direct_ids):
        if sid in model.stores:
            store = model.stores[sid]
            expanded.add(store.hosted_by)
            expanded.add(store.owner_process)
        if sid in model.behaviors:
            behavior = model.behaviors[sid]
            expanded.update(behavior.surfaces)
            expanded.update(behavior.claims)
    for claim in model.claims.values():
        if any(sub in expanded for sub in claim.subjects):
            expanded.add(claim.id)
    return expanded


def _apply_process_and_store_rules(
    model: SystemModel,
    subject_id: str,
    triggers: dict[AttackLensId, list[LensTrigger]],
) -> None:
    proc = model.processes.get(subject_id)
    if proc is not None:
        _add_trigger(
            triggers,
            "deployment_reality",
            LensTrigger("process", proc.id, f"process ({proc.kind}) ships in runtime artifact"),
        )
        if proc.kind in ("service", "daemon") or proc.supervised_children:
            _add_trigger(
                triggers,
                "concurrency_crash_replay",
                LensTrigger("process", proc.id, f"long-running or supervised {proc.kind}"),
            )

    store = model.stores.get(subject_id)
    if store is not None:
        _add_trigger(
            triggers,
            "concurrency_crash_replay",
            LensTrigger("store", store.id, f"persistent store ({store.role}/{store.scope})"),
        )
        if store.hosted_by == "backing.host_vault" or store.scope == "fleet":
            _add_trigger(
                triggers,
                "security_trust_boundary",
                LensTrigger(
                    "store",
                    store.id,
                    f"fleet or vault-hosted store (hosted_by={store.hosted_by})",
                ),
            )


def _apply_surface_and_backing_rules(
    model: SystemModel,
    subject_id: str,
    triggers: dict[AttackLensId, list[LensTrigger]],
) -> None:
    surface = model.surfaces.get(subject_id)
    if surface is not None:
        if surface.kind in _INBOUND_SURFACE_KINDS:
            _add_trigger(
                triggers,
                "hostile_input",
                LensTrigger("surface", surface.id, f"inbound {surface.kind} surface"),
            )
        if surface.kind in _SECURITY_SURFACE_KINDS:
            _add_trigger(
                triggers,
                "security_trust_boundary",
                LensTrigger("surface", surface.id, f"trust-boundary {surface.kind} surface"),
            )

    backing = model.backing_services.get(subject_id)
    if backing is not None:
        if backing.kind in _CONCURRENCY_BACKING_KINDS:
            _add_trigger(
                triggers,
                "concurrency_crash_replay",
                LensTrigger("backing_service", backing.id, f"backing service ({backing.kind})"),
            )
        if backing.kind == "secret_vault":
            _add_trigger(
                triggers,
                "security_trust_boundary",
                LensTrigger("backing_service", backing.id, "secret vault backing service"),
            )


def _apply_behavior_and_claim_rules(
    model: SystemModel,
    subject_id: str,
    audits_by_id: dict[str, ClaimAudit],
    triggers: dict[AttackLensId, list[LensTrigger]],
) -> None:
    if subject_id in model.behaviors:
        _add_trigger(
            triggers,
            "silent_fallback_tautology",
            LensTrigger("behavior", subject_id, "registered behavior requires non-vacuous proof"),
        )

    claim = model.claims.get(subject_id)
    if claim is None:
        return
    if claim.property_class in ("safety", "liveness"):
        _add_trigger(
            triggers,
            "concurrency_crash_replay",
            LensTrigger("claim", claim.id, f"{claim.property_class} assurance claim"),
        )
    if claim.property_class == "hyperproperty" or _has_token(claim.id, _SECURITY_CLAIM_TOKENS):
        _add_trigger(
            triggers,
            "security_trust_boundary",
            LensTrigger("claim", claim.id, "security or trust-boundary assurance claim"),
        )
    audit = audits_by_id.get(claim.id)
    if audit is not None and (audit.evidence_gap or audit.open_defeaters):
        _add_trigger(
            triggers,
            "silent_fallback_tautology",
            LensTrigger("claim", claim.id, "claim has open defeaters or evidence gap"),
        )


def _determine_review_tier(
    *,
    normalized_paths: tuple[str, ...],
    direct_subjects: set[str],
    selected_lens_ids: tuple[AttackLensId, ...],
    tier2_path_threshold: int,
) -> ReviewTier:
    if not normalized_paths:
        return "tier_0"
    non_doc_paths = [p for p in normalized_paths if not _is_doc_only_path(p)]
    if not non_doc_paths and not direct_subjects:
        return "tier_0"
    has_high_risk_lens = any(lid in HIGH_RISK_LENSES for lid in selected_lens_ids)
    if (
        has_high_risk_lens
        or len(selected_lens_ids) >= _MIN_TIER2_LENSES
        or len(direct_subjects) >= _MIN_TIER2_SUBJECTS
        or len(non_doc_paths) > tier2_path_threshold
    ):
        return "tier_2"
    return "tier_1"


def select_attack_lenses(
    touched_paths: Sequence[str],
    model: SystemModel | None = None,
    *,
    tier2_path_threshold: int = _DEFAULT_TIER2_PATH_THRESHOLD,
) -> AttackLensSelection:
    """Deterministically select Axis 3 Attack Lenses from touched paths and ``SystemModel``."""
    if tier2_path_threshold < 1:
        raise ValueError("tier2_path_threshold must be >= 1")

    normalized_paths = tuple(sorted({p for raw in touched_paths if (p := _normalize_path(raw))}))
    triggers_by_lens: dict[AttackLensId, list[LensTrigger]] = {}
    direct_subjects: set[str] = set()
    unmodeled: list[str] = []

    for path in normalized_paths:
        _apply_path_rules(path, triggers_by_lens)
        if model is None:
            continue
        bound = query_where(model, path)
        if bound:
            direct_subjects.update(bound)
        elif not _is_doc_only_path(path):
            unmodeled.append(path)

    matched_subjects: tuple[str, ...] = ()
    if model is not None and direct_subjects:
        expanded = _expand_related_subjects(model, direct_subjects)
        matched_subjects = tuple(sorted(expanded))
        audits_by_id = {audit.claim_id: audit for audit in audit_claims(model)}
        for sid in matched_subjects:
            _apply_process_and_store_rules(model, sid, triggers_by_lens)
            _apply_surface_and_backing_rules(model, sid, triggers_by_lens)
            _apply_behavior_and_claim_rules(model, sid, audits_by_id, triggers_by_lens)

    selected = tuple(
        SelectedAttackLens(
            lens=ATTACK_LENS_CATALOG[lid],
            triggers=tuple(triggers_by_lens[lid]),
        )
        for lid in ALL_ATTACK_LENSES
        if lid in triggers_by_lens
    )
    selected_ids: tuple[AttackLensId, ...] = tuple(item.lens.id for item in selected)
    tier = _determine_review_tier(
        normalized_paths=normalized_paths,
        direct_subjects=direct_subjects,
        selected_lens_ids=selected_ids,
        tier2_path_threshold=tier2_path_threshold,
    )
    return AttackLensSelection(
        touched_paths=normalized_paths,
        matched_subjects=matched_subjects,
        tier=tier,
        selected_lenses=selected,
        unmodeled_paths=tuple(unmodeled),
    )


def _validate_fail_evidence(breaks: tuple[FalsificationBreak, ...]) -> tuple[str, ...]:
    if not breaks:
        return ("fail verdict must include at least one concrete break/counterexample",)
    errors: list[str] = []
    for idx, item in enumerate(breaks):
        if not item.location.strip() or not item.counterexample.strip():
            errors.append(f"break[{idx}] must name non-empty location and counterexample")
        if not item.violated_invariant.strip():
            errors.append(f"break[{idx}] must name a non-empty violated_invariant")
    return tuple(errors)


def _validate_pass_evidence(
    evidence: FalsificationEvidence,
    min_hypotheses: int,
    required_lenses: Sequence[AttackLensId],
) -> tuple[str, ...]:
    errors: list[str] = []
    if evidence.breaks:
        errors.append("pass verdict must not contain unresolved breaks/counterexamples")
    if len(evidence.hypotheses) < min_hypotheses:
        errors.append(
            f"pass verdict requires at least {min_hypotheses} recorded falsification hypotheses "
            f"(got {len(evidence.hypotheses)})"
        )
    covered_lenses = {hyp.lens_id for hyp in evidence.hypotheses}
    missing_lenses = tuple(
        dict.fromkeys(lid for lid in required_lenses if lid not in covered_lenses)
    )
    if missing_lenses:
        errors.append(
            "pass verdict missing falsification hypotheses for required lenses: "
            + ", ".join(missing_lenses)
        )
    for idx, hyp in enumerate(evidence.hypotheses):
        if not hyp.hypothesis.strip() or not hyp.why_resisted.strip():
            errors.append(f"hypothesis[{idx}] must include non-empty hypothesis and why_resisted")
    return tuple(errors)


def validate_falsification_evidence(
    evidence: FalsificationEvidence,
    *,
    min_hypotheses: int = _DEFAULT_MIN_HYPOTHESES,
    required_lenses: Sequence[AttackLensId] = (),
) -> tuple[str, ...]:
    """Validate an Axis 3 verdict record against the Mandatory Falsification Evidence Rule."""
    if min_hypotheses < 1:
        raise ValueError("min_hypotheses must be >= 1")
    if evidence.verdict == "fail":
        return _validate_fail_evidence(evidence.breaks)
    return _validate_pass_evidence(evidence, min_hypotheses, required_lenses)


def select_cross_model_reviewers(
    author_harness: str,
    boundary: TrustBoundarySpec,
) -> tuple[str, ...]:
    """Return allowed reviewer harnesses in ``boundary`` distinct from ``author_harness``."""
    normalized_author = author_harness.strip().lower()
    if not normalized_author:
        raise ValueError("author_harness must be non-empty")
    seen: set[str] = {normalized_author}
    reviewers: list[str] = []
    for harness in boundary.allowed_harnesses:
        cleaned = harness.strip()
        key = cleaned.lower()
        if not key or key in seen:
            continue
        seen.add(key)
        reviewers.append(cleaned)
    return tuple(reviewers)
