"""CUE schema-validated loader for classification telemetry config (#596)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from tau.adapters.classifier.cue_loader import CueValidationError
from tau.contracts.classification_telemetry import ClassificationTelemetryConfig
from tau.contracts.process import Process
from tau.domain.classification import validate_cache_scope

DEFAULT_TELEMETRY_SCHEMA = Path("schemas/classification_telemetry.cue")
DEFAULT_TELEMETRY_CONFIG = Path("config/telemetry/default.cue")


def _resolve_schema(schema_path: Path | None, root: Path) -> Path:
    if schema_path is not None:
        return schema_path if schema_path.is_absolute() else root / schema_path
    candidate = root / DEFAULT_TELEMETRY_SCHEMA
    if candidate.is_file():
        return candidate
    for parent in root.parents:
        found = parent / DEFAULT_TELEMETRY_SCHEMA
        if found.is_file():
            return found
    return candidate


def _resolve_cue_file(path: Path, work_root: Path) -> tuple[Path, Path]:
    resolved = path if path.is_absolute() else work_root / path
    if resolved.is_file() or path.is_absolute():
        return resolved, work_root
    for parent in work_root.parents:
        candidate = parent / path
        if candidate.is_file():
            return candidate, parent
    return resolved, work_root


def load_telemetry_config(
    path: Path = DEFAULT_TELEMETRY_CONFIG,
    *,
    process: Process,
    schema_path: Path | None = None,
    root: Path | None = None,
) -> ClassificationTelemetryConfig:
    """Load and CUE-validate a #ClassificationTelemetryConfig instance from disk."""
    work_root = root if root is not None else Path.cwd()
    resolved_file, work_root = _resolve_cue_file(path, work_root)
    if not resolved_file.is_file():
        raise CueValidationError(f"CUE file not found: {resolved_file}")
    resolved_schema = _resolve_schema(schema_path, work_root)
    if not resolved_schema.is_file():
        raise CueValidationError(f"Telemetry schema not found: {resolved_schema}")

    exported = process.run(("cue", "export", str(resolved_file), "--out", "json"), cwd=work_root)
    if exported.status != 0:
        detail = exported.err.strip() or exported.out.strip()
        raise CueValidationError(f"{resolved_file.name}: CUE export failed:\n{detail}")

    vet = process.run(
        (
            "cue",
            "vet",
            "-c",
            "-d",
            "#ClassificationTelemetryConfig",
            str(resolved_schema),
            "json:",
            "-",
        ),
        cwd=work_root,
        stdin=exported.stdout,
    )
    if vet.status != 0:
        detail = vet.err.strip() or vet.out.strip()
        raise CueValidationError(
            f"{resolved_file.name}: CUE schema validation against "
            f"#ClassificationTelemetryConfig failed:\n{detail}"
        )

    payload = json.loads(exported.out)
    if not isinstance(payload, dict):
        raise CueValidationError(f"{resolved_file.name}: expected CUE object, got {type(payload)}")
    raw = cast(dict[str, object], payload)
    return ClassificationTelemetryConfig(
        default_cache_scope=validate_cache_scope(str(raw.get("default_cache_scope", "public"))),
        min_calibration_samples=int(str(raw.get("min_calibration_samples", 20))),
        drift_agreement_floor=float(str(raw.get("drift_agreement_floor", 0.85))),
        drift_abstention_delta_max=float(str(raw.get("drift_abstention_delta_max", 0.15))),
        enabled=bool(raw.get("enabled", True)),
    )
