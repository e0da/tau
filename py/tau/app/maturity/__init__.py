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
    for e in entries:
        candidate_paths.update(e.production_instances)
    existing = frozenset(p for p in candidate_paths if (root / p).exists())
    errors.extend(check_completeness(entries, existing))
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
