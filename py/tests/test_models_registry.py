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
PY_DOMAIN_DIR = REPO_ROOT / "py" / "tau" / "domain"
EX_DOMAIN_DIR = REPO_ROOT / "ex" / "lib" / "tau" / "domain"
SCHEMAS_DIR = REPO_ROOT / "schemas"

META_REGISTRY_SCHEMAS = frozenset(
    {
        "schemas/architecture.cue",
        "schemas/assurance.cue",
        "schemas/design_tokens.cue",
        "schemas/doc-frontmatter.cue",
        "schemas/models.cue",
        "schemas/ui.cue",
        "schemas/vocabulary.cue",
    }
)

LEGACY_UNMODELED_PY_DOMAIN: tuple[str, ...] = (
    "py/tau/domain/architecture.py",
    "py/tau/domain/bookkeeping.py",
    "py/tau/domain/ci_check_run.py",
    "py/tau/domain/ci_plan.py",
    "py/tau/domain/ci_stats.py",
    "py/tau/domain/coverage.py",
    "py/tau/domain/docs_migration.py",
    "py/tau/domain/gate.py",
    "py/tau/domain/git_hook.py",
    "py/tau/domain/glossary.py",
    "py/tau/domain/homebrew.py",
    "py/tau/domain/issue.py",
    "py/tau/domain/lane.py",
    "py/tau/domain/mutation.py",
    "py/tau/domain/overlay.py",
    "py/tau/domain/pr_classify.py",
    "py/tau/domain/pr_context.py",
    "py/tau/domain/pr_gate.py",
    "py/tau/domain/pr_hook.py",
    "py/tau/domain/pr_state.py",
    "py/tau/domain/vocabulary.py",
)

LEGACY_UNMODELED_EX_DOMAIN: tuple[str, ...] = ("ex/lib/tau/domain/stepper.ex",)

LEGACY_UNMODELED_SCHEMAS: tuple[str, ...] = ("schemas/ci-telemetry.cue",)

MAX_PROSE_ONLY_MODELS = 6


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


def _assert_paths_exist(model_id: str, field: str, paths: list[str]) -> None:
    for rel_path in paths:
        assert (REPO_ROOT / rel_path).is_file(), f"{model_id}: missing {field} {rel_path}"


def test_registered_models_artifacts_and_invariants_exist() -> None:
    models = _export_models_registry()
    assert models, "models registry must not be empty"

    for model_id, entry in models.items():
        assert entry["id"] == model_id
        doc_rel = entry.get("doc")
        if doc_rel is not None:
            _assert_paths_exist(model_id, "doc", [doc_rel])
        else:
            assert entry.get("adr"), f"{model_id}: must declare either doc or adr"
        _assert_paths_exist(model_id, "schema", entry["schemas"])
        _assert_paths_exist(model_id, "module", entry.get("modules", []))
        _assert_paths_exist(model_id, "implementation", entry.get("implementations", []))
        _assert_paths_exist(model_id, "itf_driver", entry.get("itf_drivers", []))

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
            assert (REPO_ROOT / defects_rel).is_file(), (
                f"{model_id}: missing defects_qnt {defects_rel}"
            )


def test_registered_failure_modes_are_valid() -> None:
    models = _export_models_registry()
    for model_id, entry in models.items():
        failure_modes = entry.get("failure_modes", [])
        if not failure_modes:
            continue

        defects_rel = entry.get("defects_qnt")
        assert defects_rel, f"{model_id}: failure_modes requires defects_qnt"
        defects_path = REPO_ROOT / defects_rel
        assert defects_path.is_file(), f"{model_id}: missing defects_qnt {defects_rel}"
        defects_text = defects_path.read_text(encoding="utf-8")

        invariants = set(entry["invariants"])
        seen_ids: set[str] = set()
        for fm in failure_modes:
            fm_id = fm["id"]
            assert fm_id not in seen_ids, f"{model_id}: duplicate failure_mode id {fm_id!r}"
            seen_ids.add(fm_id)

            broken_inv = fm["broken_invariant"]
            assert broken_inv in invariants, (
                f"{model_id}/{fm_id}: broken_invariant {broken_inv!r} not in model invariants"
            )

            for field in ("defect_action", "mitigated_action"):
                symbol = fm[field]
                pattern = re.compile(rf"^\s*action\s+{re.escape(symbol)}\b", re.M)
                assert pattern.search(defects_text), (
                    f"{model_id}/{fm_id}: {field} {symbol!r} not declared as action "
                    f"in {defects_rel}"
                )

            witness = fm["progress_witness"]
            witness_pattern = re.compile(
                rf"^\s*(?:pure\s+)?(?:val|def)\s+{re.escape(witness)}\b", re.M
            )
            assert witness_pattern.search(defects_text), (
                f"{model_id}/{fm_id}: progress_witness {witness!r} not declared as val/def "
                f"in {defects_rel}"
            )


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

    actual_qnt = {
        path.relative_to(REPO_ROOT).as_posix()
        for path in MODELS_DIR.rglob("*.qnt")
        if not path.relative_to(REPO_ROOT).as_posix().startswith("models/spells/")
    }
    unregistered = sorted(actual_qnt - registered_qnt)
    assert not unregistered, f"Unregistered .qnt files under models/: {unregistered}"


def test_no_qnt_files_remain_under_docs_models() -> None:
    leftover = sorted(
        path.relative_to(REPO_ROOT).as_posix() for path in DOCS_MODELS_DIR.rglob("*.qnt")
    )
    assert not leftover, f"Executable .qnt files must live in models/, not docs/models/: {leftover}"


def test_all_md_files_under_docs_models_are_registered() -> None:
    models = _export_models_registry()
    registered_docs = {entry["doc"] for entry in models.values() if "doc" in entry}

    actual_md = {path.relative_to(REPO_ROOT).as_posix() for path in DOCS_MODELS_DIR.rglob("*.md")}
    unregistered = sorted(actual_md - registered_docs)
    assert not unregistered, f"Unregistered .md files under docs/models/: {unregistered}"


def _assert_burn_down_ratchet(
    *,
    kind: str,
    actual: set[str],
    registered: set[str],
    legacy_allowlist: tuple[str, ...],
) -> None:
    allowlist_set = set(legacy_allowlist)
    assert list(legacy_allowlist) == sorted(allowlist_set), (
        f"Legacy allowlist for {kind} must be sorted and duplicate-free"
    )

    unmodeled = actual - registered
    new_unmodeled = sorted(unmodeled - allowlist_set)
    assert not new_unmodeled, (
        f"New unmodeled {kind} found: {new_unmodeled}. "
        "Bind each new domain module or schema to a model entry in schemas/models.cue "
        "(do not add new files to the legacy burn-down allowlist)."
    )

    stale = sorted(allowlist_set - unmodeled)
    assert not stale, (
        f"Stale entries in legacy {kind} burn-down allowlist: {stale}. "
        "Remove modeled or deleted files from the allowlist so the ratchet only shrinks."
    )


def test_polyglot_domain_and_schema_ratchets() -> None:
    models = _export_models_registry()
    registered_impls = {
        impl_rel for entry in models.values() for impl_rel in entry.get("implementations", [])
    }
    registered_schemas = {
        schema_rel for entry in models.values() for schema_rel in entry.get("schemas", [])
    }

    actual_py_domain = {
        path.relative_to(REPO_ROOT).as_posix()
        for path in PY_DOMAIN_DIR.glob("*.py")
        if path.name != "__init__.py"
    }
    _assert_burn_down_ratchet(
        kind="Python domain modules (py/tau/domain/*.py)",
        actual=actual_py_domain,
        registered=registered_impls,
        legacy_allowlist=LEGACY_UNMODELED_PY_DOMAIN,
    )

    actual_ex_domain = {
        path.relative_to(REPO_ROOT).as_posix() for path in EX_DOMAIN_DIR.glob("*.ex")
    }
    _assert_burn_down_ratchet(
        kind="Elixir domain modules (ex/lib/tau/domain/*.ex)",
        actual=actual_ex_domain,
        registered=registered_impls,
        legacy_allowlist=LEGACY_UNMODELED_EX_DOMAIN,
    )

    actual_schemas = {
        path.relative_to(REPO_ROOT).as_posix() for path in SCHEMAS_DIR.glob("*.cue")
    } - META_REGISTRY_SCHEMAS
    _assert_burn_down_ratchet(
        kind="top-level domain schemas (schemas/*.cue)",
        actual=actual_schemas,
        registered=registered_schemas,
        legacy_allowlist=LEGACY_UNMODELED_SCHEMAS,
    )


def test_prose_only_model_count_ratchet() -> None:
    models = _export_models_registry()
    prose_only_ids = sorted(
        model_id for model_id, entry in models.items() if entry["status"] == "prose-only"
    )
    assert len(prose_only_ids) <= MAX_PROSE_ONLY_MODELS, (
        f"prose-only model count ({len(prose_only_ids)}) exceeds legacy budget "
        f"({MAX_PROSE_ONLY_MODELS}): {prose_only_ids}. "
        "New models must be executable (simulated/verified), not prose-only."
    )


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
            "missing_doc_and_adr",
            """
            bad_doc_adr: #ModelEntry & {
                id: "bad-doc-adr"
                title: "Missing Doc and ADR"
                status: "prose-only"
                schemas: []
                terms: []
                ports: []
                invariants: []
            }
            """,
        ),
        (
            "adr_zero_rejected",
            """
            bad_adr_zero: #ModelEntry & {
                id: "bad-adr-zero"
                title: "ADR Zero"
                adr: "#0"
                status: "prose-only"
                schemas: []
                terms: []
                ports: []
                invariants: []
            }
            """,
        ),
        (
            "adr_leading_zero_rejected",
            """
            bad_adr_leading_zero: #ModelEntry & {
                id: "bad-adr-leading-zero"
                title: "ADR Leading Zero"
                adr: "#00772"
                status: "prose-only"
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
        (
            "failure_modes_without_defects_qnt",
            """
            bad_fm: #ModelEntry & {
                id: "bad-fm"
                title: "Bad Failure Mode"
                doc: "docs/models/0011-maturity-and-spine-gate.md"
                status: "simulated"
                qnt: "models/maturity_spine_gate/maturity_spine_gate.qnt"
                schemas: []
                terms: []
                ports: []
                invariants: ["inv_all"]
                failure_modes: [
                    {
                        id: "crash"
                        fault: "worker crashes"
                        defect_action: "step_defect_crash"
                        broken_invariant: "inv_all"
                        routing_guard: "lease expiry"
                        mitigated_action: "step_mitigated_crash"
                        progress_witness: "inv_progress_crash"
                    },
                ]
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
        assert literals, f"No literals found in {qnt_symbol} ({qnt_path})"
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
    if case_map:
        stale_keys = sorted(set(case_map) - cue_literals)
        assert not stale_keys, (
            f"Stale case_map keys{f' ({context})' if context else ''}: {stale_keys}"
        )
        mapped_cue = {case_map.get(val, val) for val in cue_literals}
        assert len(mapped_cue) == len(cue_literals), (
            f"Many-to-one collision in case_map{f' ({context})' if context else ''}: "
            f"{len(cue_literals)} CUE literals collapsed to {len(mapped_cue)}"
        )
    else:
        mapped_cue = cue_literals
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

    with pytest.raises(AssertionError, match="Stale case_map keys"):
        _assert_parity({"pass", "fail"}, {"Pass", "Fail"}, case_map={"pass": "Pass", "old": "Old"})

    with pytest.raises(AssertionError, match="Many-to-one collision"):
        _assert_parity({"a", "b"}, {"Same"}, case_map={"a": "Same", "b": "Same"})


def test_models_coverage_matrix_is_up_to_date() -> None:
    from tau_dev.models_coverage import render_models_coverage

    coverage_path = REPO_ROOT / "models" / "COVERAGE.md"
    assert coverage_path.is_file(), "models/COVERAGE.md is missing; run `mise run models:coverage`"
    expected = render_models_coverage(_export_models_registry())
    actual = coverage_path.read_text(encoding="utf-8")
    assert actual == expected, "models/COVERAGE.md is stale; run `mise run models:coverage`"


def test_model_0027_release_rollout_registered() -> None:
    models = _export_models_registry()
    assert "0027" in models
    entry = models["0027"]
    assert entry["adr"] == "#780"
    assert "doc" not in entry
    assert entry["qnt"] == "models/release_rollout/release_rollout.qnt"
    assert entry["defects_qnt"] == "models/release_rollout/release_rollout_defects.qnt"
    assert len(entry["failure_modes"]) == 6
    assert "all_invariants" in entry["invariants"]


def test_model_0028_fleet_ci_reactor_registered() -> None:
    models = _export_models_registry()
    assert "0028" in models
    entry = models["0028"]
    assert entry["adr"] == "#788"
    assert "doc" not in entry
    assert entry["qnt"] == "models/fleet_ci_reactor/fleet_ci_reactor.qnt"
    assert entry["defects_qnt"] == "models/fleet_ci_reactor/fleet_ci_reactor_defects.qnt"
    assert len(entry["failure_modes"]) == 6
    assert "all_invariants" in entry["invariants"]
