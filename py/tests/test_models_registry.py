from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any, cast

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS_MODELS_DIR = REPO_ROOT / "docs" / "models"
MODELS_DIR = REPO_ROOT / "models"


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


def _vet_candidate_entry(tmp_path: Path, cue_snippet: str) -> subprocess.CompletedProcess[str]:
    candidate = tmp_path / "candidate.cue"
    candidate.write_text(f"package schemas\n\n{cue_snippet}\n", encoding="utf-8")
    schema_files = [
        str(REPO_ROOT / "schemas" / name)
        for name in ("vocabulary.cue", "architecture.cue", "models.cue")
    ]
    return subprocess.run(
        ["cue", "vet", *schema_files, str(candidate)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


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

        for module_rel in entry.get("modules", []):
            module_path = REPO_ROOT / module_rel
            assert module_path.is_file(), f"{model_id}: missing module {module_rel}"


def test_all_qnt_files_under_models_are_registered() -> None:
    models = _export_models_registry()
    registered_qnt: set[str] = set()
    for entry in models.values():
        if "qnt" in entry:
            registered_qnt.add(entry["qnt"])
        if "defects_qnt" in entry:
            registered_qnt.add(entry["defects_qnt"])
        for module_rel in entry.get("modules", []):
            registered_qnt.add(module_rel)

    actual_qnt = {path.relative_to(REPO_ROOT).as_posix() for path in MODELS_DIR.rglob("*.qnt")}
    unregistered = sorted(actual_qnt - registered_qnt)
    assert not unregistered, f"Unregistered .qnt files under models/: {unregistered}"


def test_no_qnt_files_remain_under_docs_models() -> None:
    leftover = sorted(
        path.relative_to(REPO_ROOT).as_posix() for path in DOCS_MODELS_DIR.rglob("*.qnt")
    )
    assert not leftover, f"Executable .qnt files must live in models/, not docs/models/: {leftover}"


def test_all_md_files_under_docs_models_are_registered() -> None:
    models = _export_models_registry()
    registered_docs = {entry["doc"] for entry in models.values()}

    actual_md = {path.relative_to(REPO_ROOT).as_posix() for path in DOCS_MODELS_DIR.rglob("*.md")}
    unregistered = sorted(actual_md - registered_docs)
    assert not unregistered, f"Unregistered .md files under docs/models/: {unregistered}"


@pytest.mark.parametrize(
    ("case_id", "snippet"),
    [
        (
            "unregistered_term",
            """
            _bad_term: #ModelEntry & {
                id: "bad-term"
                title: "Bad Term"
                doc: "docs/models/0001-software-channels.md"
                status: "prose-only"
                schemas: []
                terms: ["not_a_real_vocabulary_term"]
                ports: []
                invariants: []
            }
            """,
        ),
        (
            "unregistered_port",
            """
            _bad_port: #ModelEntry & {
                id: "bad-port"
                title: "Bad Port"
                doc: "docs/models/0001-software-channels.md"
                status: "prose-only"
                schemas: []
                terms: []
                ports: ["not_a_real_architecture_port"]
                invariants: []
            }
            """,
        ),
        (
            "verified_empty_invariants",
            """
            _bad_verified: #ModelEntry & {
                id: "bad-verified"
                title: "Bad Verified"
                doc: "docs/models/0011-maturity-and-spine-gate.md"
                status: "verified"
                qnt: "models/maturity_spine_gate/maturity_spine_gate.qnt"
                schemas: []
                terms: []
                ports: []
                invariants: []
            }
            """,
        ),
        (
            "prose_only_nonempty_invariants",
            """
            _bad_prose: #ModelEntry & {
                id: "bad-prose"
                title: "Bad Prose"
                doc: "docs/models/0001-software-channels.md"
                status: "prose-only"
                schemas: []
                terms: []
                ports: []
                invariants: ["inv_should_not_exist"]
            }
            """,
        ),
    ],
)
def test_cue_vet_rejects_invalid_model_entries(tmp_path: Path, case_id: str, snippet: str) -> None:
    result = _vet_candidate_entry(tmp_path, snippet)
    assert result.returncode != 0, f"cue vet unexpectedly accepted invalid case {case_id!r}"


def _extract_cue_enum_literals(schema_rel: str, cue_def: str) -> set[str]:
    result = subprocess.run(
        ["cue", "def", schema_rel, "-e", cue_def],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    literals = set(re.findall(r'"([^"]+)"', result.stdout))
    assert literals, f"No string enum literals found in {schema_rel} ({cue_def}): {result.stdout!r}"
    return literals


def _extract_qnt_enum_literals(qnt_path: Path, qnt_symbol: str) -> set[str]:
    text = qnt_path.read_text(encoding="utf-8")

    # Collect local string constants so Set(PASS, FAIL, ABSTAIN) resolves to its literal values.
    str_consts: dict[str, str] = {}
    for match in re.finditer(
        r'^\s*(?:pure\s+)?(?:val|const)\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?::\s*str)?\s*=\s*"([^"]+)"',
        text,
        re.M,
    ):
        str_consts[match.group(1)] = match.group(2)

    set_match = re.search(
        rf"^\s*(?:pure\s+)?(?:val|const)\s+{re.escape(qnt_symbol)}\b[^=]*=\s*Set\(([^)]*)\)",
        text,
        re.M | re.S,
    )
    if set_match:
        body = set_match.group(1)
        literals: set[str] = set()
        for raw_item in body.split(","):
            item = raw_item.strip()
            if not item:
                continue
            if item.startswith('"') and item.endswith('"'):
                literals.add(item[1:-1])
            elif item in str_consts:
                literals.add(str_consts[item])
            else:
                raise AssertionError(
                    f"Unresolved Set element {item!r} in {qnt_symbol} ({qnt_path})"
                )
        return literals

    type_match = re.search(
        rf"^\s*type\s+{re.escape(qnt_symbol)}\s*=\s*(.+)$",
        text,
        re.M,
    )
    if type_match:
        variants = {
            part.strip().split("(")[0].strip()
            for part in type_match.group(1).split("|")
            if part.strip()
        }
        assert variants, f"No variants found for Quint type {qnt_symbol} in {qnt_path}"
        return variants

    raise AssertionError(f"Symbol {qnt_symbol!r} not found in {qnt_path}")


def _assert_parity(
    cue_literals: set[str],
    qnt_literals: set[str],
    case_map: dict[str, str] | None = None,
    context: str = "",
) -> None:
    mapped_cue = {case_map.get(val, val) for val in cue_literals} if case_map else cue_literals
    missing_in_qnt = sorted(mapped_cue - qnt_literals)
    extra_in_qnt = sorted(qnt_literals - mapped_cue)
    assert mapped_cue == qnt_literals, (
        f"CUE-Quint parity mismatch{f' ({context})' if context else ''}: "
        f"missing_in_qnt={missing_in_qnt}, extra_in_qnt={extra_in_qnt}"
    )


def test_cue_quint_parity_bindings() -> None:
    models = _export_models_registry()
    checked = 0
    for model_id, entry in models.items():
        for binding in entry.get("parity", []):
            schema_rel = binding["schema"]
            cue_def = binding["cue_def"]
            qnt_rel = binding["qnt_file"]
            qnt_symbol = binding["qnt_symbol"]
            case_map: dict[str, str] | None = binding.get("case_map")

            assert (REPO_ROOT / schema_rel).is_file(), f"{model_id}: missing schema {schema_rel}"
            qnt_path = REPO_ROOT / qnt_rel
            assert qnt_path.is_file(), f"{model_id}: missing qnt_file {qnt_rel}"

            cue_literals = _extract_cue_enum_literals(schema_rel, cue_def)
            qnt_literals = _extract_qnt_enum_literals(qnt_path, qnt_symbol)
            _assert_parity(
                cue_literals,
                qnt_literals,
                case_map=case_map,
                context=f"{model_id}: {schema_rel}:{cue_def} <-> {qnt_rel}:{qnt_symbol}",
            )
            checked += 1

    assert checked >= 3, f"Expected at least 3 registered parity bindings, found {checked}"


def test_cue_quint_parity_detects_drift() -> None:
    _assert_parity(
        {"post_merge_fix_or_revert", "linked_miss_issue"},
        {"PostMergeFixOrRevert", "LinkedMissIssue"},
        case_map={
            "post_merge_fix_or_revert": "PostMergeFixOrRevert",
            "linked_miss_issue": "LinkedMissIssue",
        },
    )

    with pytest.raises(AssertionError, match="missing_in_qnt=\\['abstain'\\]"):
        _assert_parity({"pass", "fail", "abstain"}, {"pass", "fail"})

    with pytest.raises(AssertionError, match="extra_in_qnt=\\['skipped'\\]"):
        _assert_parity({"pass", "fail"}, {"pass", "fail", "skipped"})


def test_models_coverage_matrix_is_up_to_date() -> None:
    from tau_dev.models_coverage import render_models_coverage

    coverage_path = REPO_ROOT / "models" / "COVERAGE.md"
    assert coverage_path.is_file(), "models/COVERAGE.md is missing; run `mise run models:coverage`"
    expected = render_models_coverage(_export_models_registry())
    actual = coverage_path.read_text(encoding="utf-8")
    assert actual == expected, "models/COVERAGE.md is stale; run `mise run models:coverage`"
