from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any, cast

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS_MODELS_DIR = REPO_ROOT / "docs" / "models"


def _export_models_registry() -> dict[str, dict[str, Any]]:
    result = subprocess.run(
        ["cue", "export", "./schemas", "-e", "models", "--out", "json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    data: object = json.loads(result.stdout)
    assert isinstance(data, dict)
    return cast(dict[str, dict[str, Any]], data)


def test_cue_vet_schemas_passes() -> None:
    result = subprocess.run(
        ["cue", "vet", "./schemas"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"cue vet ./schemas failed:\n{result.stderr}"


def test_registered_models_artifacts_and_invariants_exist() -> None:
    models = _export_models_registry()
    assert models, "models registry must not be empty"

    for model_id, entry in models.items():
        assert entry["id"] == model_id

        doc_path = REPO_ROOT / entry["doc"]
        assert doc_path.is_file(), f"{model_id}: missing doc {entry['doc']}"

        for schema_rel in entry["schemas"]:
            schema_path = REPO_ROOT / schema_rel
            assert schema_path.is_file(), f"{model_id}: missing schema {schema_rel}"

        qnt_rel = entry.get("qnt")
        if qnt_rel is not None:
            qnt_path = REPO_ROOT / qnt_rel
            assert qnt_path.is_file(), f"{model_id}: missing qnt {qnt_rel}"
            qnt_text = qnt_path.read_text(encoding="utf-8")
            for inv in entry["invariants"]:
                pattern = re.compile(rf"^\s*(?:pure\s+)?(?:val|def)\s+{re.escape(inv)}\b", re.M)
                assert pattern.search(qnt_text), (
                    f"{model_id}: invariant {inv!r} not declared in {qnt_rel}"
                )

        defects_rel = entry.get("defects_qnt")
        if defects_rel is not None:
            defects_path = REPO_ROOT / defects_rel
            assert defects_path.is_file(), f"{model_id}: missing defects_qnt {defects_rel}"


def test_all_qnt_files_under_docs_models_are_registered() -> None:
    models = _export_models_registry()
    registered_qnt: set[str] = set()
    for entry in models.values():
        if "qnt" in entry:
            registered_qnt.add(entry["qnt"])
        if "defects_qnt" in entry:
            registered_qnt.add(entry["defects_qnt"])

    actual_qnt = {path.relative_to(REPO_ROOT).as_posix() for path in DOCS_MODELS_DIR.rglob("*.qnt")}
    unregistered = sorted(actual_qnt - registered_qnt)
    assert not unregistered, f"Unregistered .qnt files under docs/models/: {unregistered}"


def test_all_md_files_under_docs_models_are_registered() -> None:
    models = _export_models_registry()
    registered_docs = {entry["doc"] for entry in models.values()}

    actual_md = {path.relative_to(REPO_ROOT).as_posix() for path in DOCS_MODELS_DIR.rglob("*.md")}
    unregistered = sorted(actual_md - registered_docs)
    assert not unregistered, f"Unregistered .md files under docs/models/: {unregistered}"
