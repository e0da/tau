"""CUE schema-validated loader for classification tasks and ladder configs (#581)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from tau.contracts.classification import (
    CacheScope,
    CompositionConfig,
    EvalCase,
    GateRuleSpec,
    LabelSpec,
    TaskSpec,
)
from tau.contracts.process import Process

DEFAULT_CLASSIFICATION_SCHEMA = Path("schemas/classification.cue")


class CueValidationError(ValueError):
    """Raised when a CUE file fails export or schema validation."""


@dataclass(frozen=True)
class LoadedLadderConfig:
    """Schema-validated ladder configuration loaded from CUE."""

    name: str
    deterministic_rungs: tuple[str, ...]
    classifier_rungs: tuple[GateRuleSpec, ...]
    cache_scope: CacheScope
    backend_url: str | None = None


def _resolve_schema(schema_path: Path | None, root: Path) -> Path:
    if schema_path is not None:
        return schema_path if schema_path.is_absolute() else root / schema_path
    candidate = root / DEFAULT_CLASSIFICATION_SCHEMA
    if candidate.is_file():
        return candidate
    for parent in root.parents:
        found = parent / DEFAULT_CLASSIFICATION_SCHEMA
        if found.is_file():
            return found
    return candidate


def _export_and_vet(
    path: Path,
    *,
    definition: str,
    process: Process,
    schema_path: Path | None = None,
    root: Path | None = None,
) -> dict[str, object]:
    work_root = root if root is not None else Path.cwd()
    resolved_file = path if path.is_absolute() else work_root / path
    if not resolved_file.is_file():
        raise CueValidationError(f"CUE file not found: {resolved_file}")
    resolved_schema = _resolve_schema(schema_path, work_root)
    if not resolved_schema.is_file():
        raise CueValidationError(f"Classification schema not found: {resolved_schema}")

    exported = process.run(("cue", "export", str(resolved_file), "--out", "json"), cwd=work_root)
    if exported.status != 0:
        detail = exported.err.strip() or exported.out.strip()
        raise CueValidationError(f"{resolved_file.name}: CUE export failed:\n{detail}")

    vet = process.run(
        ("cue", "vet", "-c", "-d", definition, str(resolved_schema), "json:", "-"),
        cwd=work_root,
        stdin=exported.stdout,
    )
    if vet.status != 0:
        detail = vet.err.strip() or vet.out.strip()
        raise CueValidationError(
            f"{resolved_file.name}: CUE schema validation against {definition} failed:\n{detail}"
        )

    payload = json.loads(exported.out)
    if not isinstance(payload, dict):
        raise CueValidationError(f"{resolved_file.name}: expected CUE object, got {type(payload)}")
    return cast(dict[str, object], payload)


def _parse_task_spec(raw: dict[str, object]) -> TaskSpec:
    comp_obj = raw.get("composition")
    comp_raw = cast(dict[str, object], comp_obj) if isinstance(comp_obj, dict) else {}
    fallback_val = comp_raw.get("fallback_model")
    composition = CompositionConfig(
        temperature=float(str(comp_raw.get("temperature", 1.0))),
        min_confidence=float(str(comp_raw.get("min_confidence", 0.80))),
        abstain_label=str(comp_raw.get("abstain_label", "abstain")),
        route_threshold=float(str(comp_raw.get("route_threshold", 0.85))),
        fallback_model=str(fallback_val) if fallback_val is not None else None,
    )
    raw_labels = cast(list[dict[str, object]], raw.get("labels", []))
    labels = tuple(
        LabelSpec(name=str(item["name"]), description=str(item.get("description", "")))
        for item in raw_labels
    )
    raw_cases = cast(list[dict[str, object]], raw.get("eval_cases", []))
    cases = tuple(
        EvalCase(
            id=str(item["id"]),
            input_text=str(item["input_text"]),
            expected_label=str(item["expected_label"]),
            notes=str(item.get("notes", "")),
        )
        for item in raw_cases
    )
    return TaskSpec(
        name=str(raw["name"]),
        description=str(raw.get("description", "")),
        labels=labels,
        composition=composition,
        eval_cases=cases,
        rule_hash=str(raw.get("rule_hash", "")),
    )


def load_task_spec(
    path: Path,
    *,
    process: Process,
    schema_path: Path | None = None,
    root: Path | None = None,
) -> TaskSpec:
    """Validate a CUE TaskSpec file against schemas/classification.cue and parse it."""
    payload = _export_and_vet(
        path,
        definition="#TaskSpec",
        process=process,
        schema_path=schema_path,
        root=root,
    )
    return _parse_task_spec(payload)


def load_ladder_config(
    path: Path,
    *,
    process: Process,
    schema_path: Path | None = None,
    root: Path | None = None,
) -> LoadedLadderConfig:
    """Validate a CUE LadderConfig file against schemas/classification.cue and parse it."""
    payload = _export_and_vet(
        path,
        definition="#LadderConfig",
        process=process,
        schema_path=schema_path,
        root=root,
    )
    raw_det = cast(list[object], payload.get("deterministic_rungs", []))
    det_rungs = tuple(str(item) for item in raw_det)
    raw_cls = cast(list[dict[str, object]], payload.get("classifier_rungs", []))
    cls_rungs = tuple(
        GateRuleSpec(
            name=str(item["name"]),
            task=_parse_task_spec(cast(dict[str, object], item["task"])),
            precision_bar=float(str(item.get("precision_bar", 0.95))),
            recall_bar=float(str(item.get("recall_bar", 0.95))),
            blocking=bool(item.get("blocking", False)),
            cache_scope=CacheScope(value=str(item.get("cache_scope", "public"))),
        )
        for item in raw_cls
    )
    backend_raw = payload.get("backend_url")
    return LoadedLadderConfig(
        name=str(payload["name"]),
        deterministic_rungs=det_rungs,
        classifier_rungs=cls_rungs,
        cache_scope=CacheScope(value=str(payload.get("cache_scope", "public"))),
        backend_url=str(backend_raw) if backend_raw is not None else None,
    )
