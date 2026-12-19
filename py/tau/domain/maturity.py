"""Pure component maturity scoring, completeness checks, and report formatting (#551)."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Literal, cast

MaturityLevel = Literal["stub", "modeled", "tested", "proven"]

PROVEN_MUTATION_THRESHOLD = 80
PARTIAL_MUTATION_THRESHOLD = 50
FULL_CI_RUNS_THRESHOLD = 2
MIN_CI_RUNS_THRESHOLD = 1


@dataclass(frozen=True)
class ComponentEvidence:
    id: str
    system: str
    node_path: str
    has_model: bool
    has_spec: bool
    has_tests: bool
    has_traces: bool
    mutation_score: int
    ci_green_runs: int
    evidence_fresh: bool
    production_instances: tuple[str, ...] = ()


@dataclass(frozen=True)
class ComponentMaturity:
    id: str
    system: str
    node_path: str
    level: MaturityLevel
    confidence: int
    has_model: bool
    has_spec: bool
    has_tests: bool
    has_traces: bool
    mutation_score: int
    ci_green_runs: int
    evidence_fresh: bool
    production_instances: tuple[str, ...] = ()


@dataclass(frozen=True)
class MaturityCheckResult:
    ok: bool
    components: tuple[ComponentMaturity, ...]
    errors: tuple[str, ...]


def computed_level(entry: ComponentEvidence) -> MaturityLevel:
    """Strictly compute maturity level from verifiable evidence (never hand-entered)."""
    modeled = entry.has_model and entry.has_spec
    if not modeled:
        return "stub"
    if not entry.has_tests:
        return "modeled"
    if (
        entry.has_traces
        and entry.mutation_score >= PROVEN_MUTATION_THRESHOLD
        and entry.ci_green_runs >= MIN_CI_RUNS_THRESHOLD
    ):
        return "proven"
    return "tested"


def _mutation_points(score: int) -> int:
    if score >= PROVEN_MUTATION_THRESHOLD:
        return 15
    return 8 if score >= PARTIAL_MUTATION_THRESHOLD else 0


def _ci_points(runs: int) -> int:
    if runs >= FULL_CI_RUNS_THRESHOLD:
        return 10
    return 5 if runs >= MIN_CI_RUNS_THRESHOLD else 0


def computed_confidence(entry: ComponentEvidence) -> int:
    """Monotonic confidence score in 0..100 derived solely from evidence and recency."""
    return (
        (25 if entry.has_model and entry.has_spec else 0)
        + (25 if entry.has_tests else 0)
        + (15 if entry.has_traces else 0)
        + _mutation_points(entry.mutation_score)
        + _ci_points(entry.ci_green_runs)
        + (10 if entry.evidence_fresh else 0)
    )


def evaluate_component(entry: ComponentEvidence) -> ComponentMaturity:
    return ComponentMaturity(
        id=entry.id,
        system=entry.system,
        node_path=entry.node_path,
        level=computed_level(entry),
        confidence=computed_confidence(entry),
        has_model=entry.has_model,
        has_spec=entry.has_spec,
        has_tests=entry.has_tests,
        has_traces=entry.has_traces,
        mutation_score=entry.mutation_score,
        ci_green_runs=entry.ci_green_runs,
        evidence_fresh=entry.evidence_fresh,
    )


def build_report(entries: Iterable[ComponentEvidence]) -> tuple[ComponentMaturity, ...]:
    """Compute maturity for every entry, sorted lowest confidence first (tie-broken by id)."""
    evaluated = [evaluate_component(e) for e in entries]
    evaluated.sort(key=lambda item: (item.confidence, item.id))
    return tuple(evaluated)


def _is_schema_node(node_path: str) -> bool:
    return node_path.startswith("schemas/") and node_path.endswith(".cue")


def _is_test_path(path: str) -> bool:
    normalized = path.lstrip("./")
    return (
        normalized.startswith(("tests/", "py/tests/", "ex/test/"))
        or "/tests/" in normalized
        or "/test/" in normalized
    )


def _check_eval_counts(inst: str, counts: Sequence[tuple[str, int]]) -> list[str]:
    if not counts:
        return [
            f"Classifier production instance {inst!r} declares 0 tasks; "
            "at least 1 task with >= 1 eval_case is required."
        ]
    return [
        f"Classifier production instance {inst!r} task {task_name!r} "
        "has 0 eval_cases; at least 1 labelled eval_case is required."
        for task_name, count in counts
        if count <= 0
    ]


def _check_schema_instances(
    entry: ComponentEvidence,
    existing_paths: frozenset[str],
    *,
    referenced_instances: frozenset[str] | None = None,
    classifier_eval_counts: Mapping[str, Sequence[tuple[str, int]]] | None = None,
) -> list[str]:
    if not _is_schema_node(entry.node_path):
        return []
    if not entry.production_instances:
        return [
            f"Schema component {entry.id!r} ({entry.node_path!r}) must declare at least "
            "one production_instances path."
        ]
    errors: list[str] = []
    for inst in entry.production_instances:
        if _is_test_path(inst):
            errors.append(
                f"Schema component {entry.id!r} production instance {inst!r} "
                "must not be a test path."
            )
            continue
        if inst not in existing_paths:
            errors.append(
                f"Schema component {entry.id!r} production instance {inst!r} does not exist."
            )
            continue
        if referenced_instances is not None and inst not in referenced_instances:
            errors.append(
                f"Schema component {entry.id!r} production instance {inst!r} "
                "has no non-test runtime loader reference."
            )
        if classifier_eval_counts is not None and inst in classifier_eval_counts:
            errors.extend(_check_eval_counts(inst, classifier_eval_counts[inst]))
    return errors


def check_completeness(
    entries: Sequence[ComponentEvidence],
    existing_paths: frozenset[str],
    required_components: frozenset[str] | None = None,
    *,
    referenced_instances: frozenset[str] | None = None,
    classifier_eval_counts: Mapping[str, Sequence[tuple[str, int]]] | None = None,
) -> list[str]:
    """Verify every modeled component has a manifest entry and an existing node_path."""
    errors: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        if entry.id in seen:
            errors.append(f"Duplicate maturity manifest entry for component {entry.id!r}.")
        seen.add(entry.id)
        if entry.node_path not in existing_paths:
            errors.append(
                f"Component {entry.id!r} (system {entry.system!r}) is missing its node_path "
                f"{entry.node_path!r}."
            )
        errors.extend(
            _check_schema_instances(
                entry,
                existing_paths,
                referenced_instances=referenced_instances,
                classifier_eval_counts=classifier_eval_counts,
            )
        )
    if required_components is not None:
        for comp_id in sorted(required_components - seen):
            errors.append(f"Modeled component {comp_id!r} is missing from the maturity manifest.")
    return errors


def parse_manifest_payload(payload: Mapping[str, object]) -> tuple[ComponentEvidence, ...]:
    raw_components = payload.get("components")
    if not isinstance(raw_components, list):
        raise ValueError("Maturity manifest payload is missing 'components' list.")
    entries: list[ComponentEvidence] = []
    for raw in cast(list[object], raw_components):
        if not isinstance(raw, dict):
            raise ValueError("Each maturity manifest component entry must be a mapping.")
        row = cast(dict[str, object], raw)
        raw_instances = row.get("production_instances", [])
        if not isinstance(raw_instances, list):
            raise ValueError("production_instances must be a list of non-empty strings.")
        instances = tuple(str(item) for item in cast(list[object], raw_instances))
        entries.append(
            ComponentEvidence(
                id=str(row["id"]),
                system=str(row["system"]),
                node_path=str(row["node_path"]),
                has_model=bool(row["has_model"]),
                has_spec=bool(row["has_spec"]),
                has_tests=bool(row["has_tests"]),
                has_traces=bool(row["has_traces"]),
                mutation_score=int(str(row["mutation_score"])),
                ci_green_runs=int(str(row["ci_green_runs"])),
                evidence_fresh=bool(row["evidence_fresh"]),
                production_instances=instances,
            )
        )
    return tuple(entries)


def render_report_table(items: Sequence[ComponentMaturity]) -> str:
    header = f"{'COMPONENT':<20} {'SYSTEM':<26} {'LEVEL':<10} {'CONFIDENCE':>10}  NODE"
    lines = [header, "-" * len(header)]
    for item in items:
        row = (
            f"{item.id:<20} {item.system:<26} {item.level:<10} "
            f"{item.confidence:>9}%  {item.node_path}"
        )
        lines.append(row)
    return "\n".join(lines)


def render_report_json(items: Sequence[ComponentMaturity]) -> str:
    payload = {
        "kind": "maturity_report",
        "components": [asdict(item) for item in items],
    }
    return json.dumps(payload, indent=2)
