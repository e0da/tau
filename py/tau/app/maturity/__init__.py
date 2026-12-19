"""Transport-agnostic maturity check and report actions (#551 Parts 1-3)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from tau.contracts.process import Process
from tau.domain.maturity import (
    ComponentEvidence,
    ComponentMaturity,
    MaturityCheckResult,
    build_report,
    check_completeness,
    parse_manifest_payload,
)

DEFAULT_MANIFEST_DIR = Path("docs/maturity")
DEFAULT_SCHEMA_PATH = Path("schemas/maturity.cue")


def _discover_manifests(
    root: Path,
    *,
    system: str | None = None,
    manifest_path: Path | None = None,
) -> list[Path]:
    if manifest_path is not None:
        return [manifest_path if manifest_path.is_absolute() else root / manifest_path]
    manifest_dir = root / DEFAULT_MANIFEST_DIR
    if not manifest_dir.is_dir():
        return []
    paths = sorted(manifest_dir.glob("*.cue"))
    if system is not None:
        paths = [p for p in paths if p.stem == system]
    return paths


def _load_and_validate_manifests(
    root: Path,
    *,
    system: str | None,
    manifest_path: Path | None,
    schema_path: Path | None,
    process: Process,
) -> tuple[list[ComponentEvidence], list[str]]:
    resolved_schema = schema_path if schema_path is not None else root / DEFAULT_SCHEMA_PATH
    manifests = _discover_manifests(root, system=system, manifest_path=manifest_path)
    if not manifests:
        return [], [f"No maturity manifests found under {root / DEFAULT_MANIFEST_DIR}."]
    entries: list[ComponentEvidence] = []
    errors: list[str] = []
    for manifest in manifests:
        if not manifest.is_file():
            errors.append(f"Maturity manifest not found: {manifest}")
            continue
        exported = process.run(("cue", "export", str(manifest), "--out", "json"), cwd=root)
        if exported.status != 0:
            detail = exported.err.strip() or exported.out.strip()
            errors.append(f"{manifest.name}: CUE export failed:\n{detail}")
            continue
        vet = process.run(
            ("cue", "vet", "-c", "-d", "#MaturityManifest", str(resolved_schema), "json:", "-"),
            cwd=root,
            stdin=exported.stdout,
        )
        if vet.status != 0:
            detail = vet.err.strip() or vet.out.strip()
            errors.append(f"{manifest.name}: CUE schema validation failed:\n{detail}")
            continue
        payload = cast(dict[str, object], json.loads(exported.out))
        parsed = parse_manifest_payload(payload)
        if system is not None:
            parsed = tuple(e for e in parsed if e.system == system)
        entries.extend(parsed)
    return entries, errors


def _collect_runtime_files(root: Path) -> list[Path]:
    runtime_files: list[Path] = []
    py_tau = root / "py" / "tau"
    if py_tau.is_dir():
        runtime_files.extend(py_tau.rglob("*.py"))
    ex_lib = root / "ex" / "lib"
    if ex_lib.is_dir():
        runtime_files.extend(ex_lib.rglob("*.ex"))
    return runtime_files


def _matches_runtime_reference(inst: str, text: str) -> bool:
    if inst in text:
        return True
    return (
        inst.startswith("docs/maturity/")
        and inst.endswith(".cue")
        and "docs/maturity" in text
        and 'glob("*.cue")' in text
    )


def _find_referenced_instances(root: Path, instances: set[str]) -> frozenset[str]:
    """Return production_instances referenced by non-test runtime code (or transitively)."""
    if not instances:
        return frozenset()
    referenced: set[str] = set()
    remaining = set(instances)
    for src in _collect_runtime_files(root):
        if not remaining:
            break
        text = src.read_text(encoding="utf-8", errors="ignore")
        matched = {inst for inst in remaining if _matches_runtime_reference(inst, text)}
        referenced.update(matched)
        remaining -= matched

    frontier = set(referenced)
    while frontier and remaining:
        next_frontier: set[str] = set()
        for inst in frontier:
            inst_path = root / inst
            if not inst_path.is_file():
                continue
            text = inst_path.read_text(encoding="utf-8", errors="ignore")
            matched = {cand for cand in remaining if cand in text}
            next_frontier.update(matched)
            referenced.update(matched)
            remaining -= matched
        frontier = next_frontier
    return frozenset(referenced)


def _extract_eval_counts(payload: dict[str, object], inst: str) -> dict[str, int]:
    raw_tasks = payload.get("tasks")
    if not isinstance(raw_tasks, list):
        name = str(payload.get("name", inst))
        raw_cases = payload.get("eval_cases")
        return {name: len(cast(list[object], raw_cases)) if isinstance(raw_cases, list) else 0}
    task_counts: dict[str, int] = {}
    for raw_task in cast(list[object], raw_tasks):
        if not isinstance(raw_task, dict):
            continue
        task_dict = cast(dict[str, object], raw_task)
        name = str(task_dict.get("name", "<unnamed>"))
        raw_cases = task_dict.get("eval_cases")
        task_counts[name] = len(cast(list[object], raw_cases)) if isinstance(raw_cases, list) else 0
    return task_counts


def _collect_classifier_eval_counts(
    root: Path,
    instances: set[str],
    process: Process,
) -> tuple[dict[str, dict[str, int]], list[str]]:
    """Export registered config/classifiers/*.cue files and count eval_cases per task."""
    counts: dict[str, dict[str, int]] = {}
    errors: list[str] = []
    for inst in sorted(instances):
        if not (inst.startswith("config/classifiers/") and inst.endswith(".cue")):
            continue
        inst_path = root / inst
        if not inst_path.is_file():
            continue
        exported = process.run(("cue", "export", str(inst_path), "--out", "json"), cwd=root)
        if exported.status != 0:
            detail = exported.err.strip() or exported.out.strip()
            errors.append(f"{inst}: CUE export failed:\n{detail}")
            continue
        payload = cast(dict[str, object], json.loads(exported.out))
        counts[inst] = _extract_eval_counts(payload, inst)
    return counts, errors


def check(
    root: Path,
    *,
    system: str | None = None,
    manifest_path: Path | None = None,
    schema_path: Path | None = None,
    process: Process,
) -> MaturityCheckResult:
    """Validate CUE maturity manifests and verify completeness (every node_path exists)."""
    entries, errors = _load_and_validate_manifests(
        root,
        system=system,
        manifest_path=manifest_path,
        schema_path=schema_path,
        process=process,
    )
    candidate_paths = {e.node_path for e in entries}
    all_instances: set[str] = set()
    for e in entries:
        candidate_paths.update(e.production_instances)
        all_instances.update(e.production_instances)
    existing = frozenset(p for p in candidate_paths if (root / p).exists())
    referenced = _find_referenced_instances(root, all_instances)
    eval_counts, eval_errors = _collect_classifier_eval_counts(root, all_instances, process)
    errors.extend(eval_errors)
    errors.extend(
        check_completeness(
            entries,
            existing,
            referenced_instances=referenced,
            classifier_eval_counts=eval_counts,
        )
    )
    components = build_report(entries)
    return MaturityCheckResult(ok=not errors, components=components, errors=tuple(errors))


def report(
    root: Path,
    *,
    system: str | None = None,
    manifest_path: Path | None = None,
    schema_path: Path | None = None,
    process: Process,
) -> tuple[tuple[ComponentMaturity, ...], tuple[str, ...]]:
    """Compute sorted maturity report (lowest confidence first)."""
    entries, errors = _load_and_validate_manifests(
        root,
        system=system,
        manifest_path=manifest_path,
        schema_path=schema_path,
        process=process,
    )
    return build_report(entries), tuple(errors)
