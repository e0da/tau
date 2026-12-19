"""Transport-agnostic maturity check and report actions (#551 Parts 1-3)."""

from __future__ import annotations

import ast
import json
import re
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
DEFAULT_CLASSIFICATION_SCHEMA_PATH = Path("schemas/classification.cue")

_PY_LOADER_NAMES = frozenset(
    {
        "load_task_bundle",
        "load_task_spec",
        "load_ladder_config",
        "load_telemetry_config",
        "load_manifests",
        "cue_export",
        "cue_vet",
        "read_text",
    }
)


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


def _call_func_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _path_call_str(node: ast.Call, env: dict[str, str]) -> str | None:
    if _call_func_name(node) != "Path" or not node.args:
        return None
    parts = [_const_path_str(arg, env) for arg in node.args]
    return "/".join(cast(list[str], parts)) if all(p is not None for p in parts) else None


def _div_path_str(node: ast.BinOp, env: dict[str, str]) -> str | None:
    right = _const_path_str(node.right, env)
    if right is None:
        return None
    left = _const_path_str(node.left, env)
    return f"{left.rstrip('/')}/{right.lstrip('/')}" if left else right


def _const_path_str(node: ast.AST, env: dict[str, str]) -> str | None:
    result: str | None = None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        result = node.value
    elif isinstance(node, ast.Name):
        result = env.get(node.id)
    elif isinstance(node, ast.Call):
        result = _path_call_str(node, env)
    elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        result = _div_path_str(node, env)
    elif isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
        result = next((r for v in node.values if (r := _const_path_str(v, env)) is not None), None)
    return result


def _argparse_dest(call: ast.Call) -> str | None:
    for kw in call.keywords:
        if (
            kw.arg == "dest"
            and isinstance(kw.value, ast.Constant)
            and isinstance(kw.value.value, str)
        ):
            return kw.value.value
    for arg in call.args:
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            raw = arg.value
            if raw.startswith("--"):
                return raw.lstrip("-").replace("-", "_")
            if not raw.startswith("-"):
                return raw.replace("-", "_")
    return None


def _collect_py_bindings(tree: ast.AST) -> tuple[dict[str, str], dict[str, str]]:
    env: dict[str, str] = {}
    argparse_defaults: dict[str, str] = {}
    for node in ast.walk(tree):
        _record_binding(node, env, argparse_defaults)
    return env, argparse_defaults


def _record_binding(node: ast.AST, env: dict[str, str], argparse_defaults: dict[str, str]) -> None:
    if (
        isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
    ):
        val = _const_path_str(node.value, env)
        if val is not None:
            env[node.targets[0].id] = val
    elif (
        isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.value is not None
    ):
        val = _const_path_str(node.value, env)
        if val is not None:
            env[node.target.id] = val
    elif isinstance(node, ast.Call) and _call_func_name(node) == "add_argument":
        _record_argparse_default(node, env, argparse_defaults)


def _record_argparse_default(
    call: ast.Call, env: dict[str, str], argparse_defaults: dict[str, str]
) -> None:
    dest = _argparse_dest(call)
    if dest is None:
        return
    for kw in call.keywords:
        if kw.arg == "default":
            default_val = _const_path_str(kw.value, env)
            if default_val is not None:
                argparse_defaults[dest] = default_val


def _fn_calls_load_task_spec(fn: ast.FunctionDef) -> bool:
    return any(
        isinstance(sub, ast.Call) and _call_func_name(sub) == "load_task_spec"
        for sub in ast.walk(fn)
    )


def _record_py_call(
    call: ast.Call,
    env: dict[str, str],
    argparse_defaults: dict[str, str],
    loaded_paths: set[str],
    globbed_dirs: set[str],
) -> None:
    if _call_func_name(call) in _PY_LOADER_NAMES:
        for arg_node in [*call.args, *(kw.value for kw in call.keywords)]:
            resolved = _const_path_str(arg_node, env)
            if resolved is not None:
                loaded_paths.add(resolved)
            elif isinstance(arg_node, ast.Attribute) and arg_node.attr in argparse_defaults:
                loaded_paths.add(argparse_defaults[arg_node.attr])

    if (
        isinstance(call.func, ast.Attribute)
        and call.func.attr in ("glob", "rglob")
        and call.args
        and isinstance(call.args[0], ast.Constant)
        and call.args[0].value == "*.cue"
    ):
        base_dir = _const_path_str(call.func.value, env)
        if base_dir is not None:
            globbed_dirs.add(base_dir.rstrip("/"))


def _extract_python_loaded_paths(
    py_files: list[Path],
) -> tuple[set[str], set[str], bool]:
    """Return (loaded_paths, globbed_dirs, ladder_loads_task_path) from Python AST."""
    loaded_paths: set[str] = set()
    globbed_dirs: set[str] = set()
    ladder_loads_task_path = False

    for src in py_files:
        try:
            tree = ast.parse(src.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError:
            continue

        env, argparse_defaults = _collect_py_bindings(tree)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.FunctionDef)
                and node.name in {"load_ladder_config", "_resolve_rung_task"}
                and _fn_calls_load_task_spec(node)
            ):
                ladder_loads_task_path = True
            elif isinstance(node, ast.Call):
                _record_py_call(node, env, argparse_defaults, loaded_paths, globbed_dirs)

    return loaded_paths, globbed_dirs, ladder_loads_task_path


_EX_MODULE_RE = re.compile(r"^\s*defmodule\s+([A-Za-z0-9_.]+)\s+do", re.MULTILINE)
_EX_ATTR_RE = re.compile(r'^\s*@([a-z_][a-z0-9_]*)\s+"([^"]+)"', re.MULTILINE)
_EX_DEF_HEAD_RE = re.compile(r"^\s*def\s+([a-z_][a-z0-9_]*)\s*\(([^)]*)\)", re.MULTILINE)
_EX_LOADER_CALL_RE = re.compile(r'(?:System\.cmd\s*\(\s*"cue"|File\.read!?\s*\()')
_EX_QUOTED_PATH_RE = re.compile(r'"([^"]+\.cue)"')


def _elixir_module_paths(text: str) -> set[str]:
    attrs = dict(_EX_ATTR_RE.findall(text))
    found: set[str] = set()
    for _fn_name, params in _EX_DEF_HEAD_RE.findall(text):
        found.update(
            attr_val
            for attr_name, attr_val in attrs.items()
            if f"@{attr_name}" in params and attr_val.endswith(".cue")
        )
        found.update(_EX_QUOTED_PATH_RE.findall(params))
    return found


def _extract_elixir_loaded_paths(ex_files: list[Path]) -> set[str]:
    """Return CUE paths genuinely loaded by wired Elixir runtime loaders (no dead functions)."""
    loaded_paths: set[str] = set()
    file_texts: list[tuple[str, str]] = []
    for src in ex_files:
        text = src.read_text(encoding="utf-8", errors="ignore")
        mod_match = _EX_MODULE_RE.search(text)
        file_texts.append((mod_match.group(1) if mod_match else src.stem, text))

    for mod_name, text in file_texts:
        if not _EX_LOADER_CALL_RE.search(text):
            continue
        short_mod = mod_name.rsplit(".", 1)[-1]
        is_called = any(
            other_mod != mod_name and (mod_name in other_text or short_mod in other_text)
            for other_mod, other_text in file_texts
        )
        if is_called:
            loaded_paths.update(_elixir_module_paths(text))
    return loaded_paths


def _ladder_task_paths(root: Path, inst: str, process: Process) -> set[str]:
    inst_path = root / inst
    if not (inst.startswith("config/ladder/") and inst.endswith(".cue") and inst_path.is_file()):
        return set()
    exported = process.run(("cue", "export", str(inst_path), "--out", "json"), cwd=root)
    if exported.status != 0:
        return set()
    payload = cast(dict[str, object], json.loads(exported.out))
    raw_rungs = payload.get("classifier_rungs")
    if not isinstance(raw_rungs, list):
        return set()
    return {
        task_path
        for raw_rung in cast(list[object], raw_rungs)
        if isinstance(raw_rung, dict)
        and isinstance(task_path := cast(dict[str, object], raw_rung).get("task_path"), str)
    }


def _find_referenced_instances(
    root: Path,
    instances: set[str],
    process: Process,
) -> frozenset[str]:
    """Return production_instances verified as runtime-loaded via AST / loader call sites."""
    if not instances:
        return frozenset()

    py_tau = root / "py" / "tau"
    py_files = sorted(py_tau.rglob("*.py")) if py_tau.is_dir() else []
    ex_lib = root / "ex" / "lib"
    ex_files = sorted(ex_lib.rglob("*.ex")) if ex_lib.is_dir() else []

    py_paths, globbed_dirs, ladder_loads_task_path = _extract_python_loaded_paths(py_files)
    direct_paths = py_paths | _extract_elixir_loaded_paths(ex_files)

    referenced = {
        inst
        for inst in instances
        if inst in direct_paths
        or (inst.endswith(".cue") and str(Path(inst).parent) in globbed_dirs)
    }
    if ladder_loads_task_path:
        for inst in list(referenced):
            referenced.update(_ladder_task_paths(root, inst, process) & instances)
    return frozenset(referenced)


def _task_eval_count(task_dict: dict[str, object], fallback_name: str) -> tuple[str, int]:
    name = str(task_dict.get("name", fallback_name))
    raw_cases = task_dict.get("eval_cases")
    count = len(cast(list[object], raw_cases)) if isinstance(raw_cases, list) else 0
    return (name, count)


def _extract_rung_eval_counts(raw_rungs: list[object]) -> tuple[tuple[str, int], ...]:
    counts: list[tuple[str, int]] = []
    for raw_rung in raw_rungs:
        if not isinstance(raw_rung, dict):
            continue
        rung_dict = cast(dict[str, object], raw_rung)
        if rung_dict.get("task_path"):
            continue
        raw_task = rung_dict.get("task")
        if isinstance(raw_task, dict):
            fallback = str(rung_dict.get("name", "<unnamed>"))
            counts.append(_task_eval_count(cast(dict[str, object], raw_task), fallback))
    return tuple(counts)


def _extract_eval_counts(payload: dict[str, object], inst: str) -> tuple[tuple[str, int], ...]:
    raw_tasks = payload.get("tasks")
    if isinstance(raw_tasks, list):
        return tuple(
            _task_eval_count(cast(dict[str, object], raw_task), "<unnamed>")
            for raw_task in cast(list[object], raw_tasks)
            if isinstance(raw_task, dict)
        )
    raw_rungs = payload.get("classifier_rungs")
    if isinstance(raw_rungs, list):
        return _extract_rung_eval_counts(cast(list[object], raw_rungs))
    return (_task_eval_count(payload, inst),)


def _collect_classifier_eval_counts(
    root: Path,
    instances: set[str],
    process: Process,
) -> tuple[dict[str, tuple[tuple[str, int], ...]], list[str]]:
    """Export & vet registered classifier/ladder CUE files and count eval_cases per task."""
    counts: dict[str, tuple[tuple[str, int], ...]] = {}
    errors: list[str] = []
    cls_schema = root / DEFAULT_CLASSIFICATION_SCHEMA_PATH

    for inst in sorted(instances):
        is_classifier = inst.startswith("config/classifiers/") and inst.endswith(".cue")
        is_ladder = inst.startswith("config/ladder/") and inst.endswith(".cue")
        if not (is_classifier or is_ladder):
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
        if is_classifier and cls_schema.is_file():
            defn = "#TaskBundle" if "tasks" in payload else "#TaskSpec"
            vet = process.run(
                ("cue", "vet", "-c", "-d", defn, str(cls_schema), "json:", "-"),
                cwd=root,
                stdin=exported.stdout,
            )
            if vet.status != 0:
                detail = vet.err.strip() or vet.out.strip()
                errors.append(f"{inst}: CUE schema validation against {defn} failed:\n{detail}")
                continue
        extracted = _extract_eval_counts(payload, inst)
        if is_classifier or extracted:
            counts[inst] = extracted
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
    referenced = _find_referenced_instances(root, all_instances, process)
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
