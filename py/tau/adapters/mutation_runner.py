from __future__ import annotations

import ast
import contextlib
import hashlib
import inspect
import json
import signal
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import CodeType, FrameType
from typing import Any
from uuid import uuid4

import pytest

from tau.adapters.config import repo_neutral_env
from tau.contracts.mutation import (
    OPERATOR_VERSION,
    CacheEntry,
    MutantResult,
    MutantSpec,
    MutationOptions,
    MutationReport,
)
from tau.domain.mutation import (
    ast_hash,
    compile_mutated_module,
    extract_imported_modules,
    generate_mutant_specs,
    make_cache_key,
    mutated_function_defaults,
    parse_no_mutate_pragmas,
    plan_changed_units,
    rank_slow_tests,
    render_mutant_diff,
    schedule_tests,
    summarize_results,
)


@dataclass
class CompiledMutant:
    spec: MutantSpec
    mutated_code: CodeType
    original_code: CodeType
    target_fn: Callable[..., Any]
    mutated_defaults: tuple[Any, ...] | None = None
    original_defaults: tuple[Any, ...] | None = None
    mutated_kwdefaults: dict[str, Any] | None = None
    original_kwdefaults: dict[str, Any] | None = None


def _git_show_file(root: Path, base_ref: str, rel_path: str) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(root), "show", f"{base_ref}:{rel_path}"],
        env=repo_neutral_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout if proc.returncode == 0 else None


def _modules_referencing_non_py(non_py_names: set[str], test_path: Path) -> set[str]:
    if not non_py_names or not test_path.exists():
        return set()
    mods: set[str] = set()
    test_files = [test_path] if test_path.is_file() else list(test_path.rglob("test_*.py"))
    for tf in test_files:
        src = tf.read_text(encoding="utf-8")
        if any(name in src for name in non_py_names):
            mods.update(extract_imported_modules(src))
    return mods


def plan_diff_scope(
    root: Path, base_ref: str, test_path: Path
) -> tuple[bool, dict[str, set[str] | None], set[str]]:
    """Return (run_all, file_to_units, extra_modules) for a git diff vs base_ref."""
    proc = subprocess.run(
        ["git", "-C", str(root), "diff", "--name-only", base_ref],
        env=repo_neutral_env(),
        capture_output=True,
        text=True,
        check=True,
    )
    rel_paths = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    file_to_units: dict[str, set[str] | None] = {}
    extra_modules: set[str] = set()
    non_py_names: set[str] = set()

    for rel in rel_paths:
        p = (root / rel).resolve()
        if p.name in ("conftest.py", "pyproject.toml", "uv.lock"):
            return True, {}, set()
        if p.suffix != ".py":
            non_py_names.add(p.name)
            continue
        before = _git_show_file(root, base_ref, rel)
        after = p.read_text(encoding="utf-8") if p.exists() else ""
        if p.name.startswith("test_"):
            extra_modules.update(extract_imported_modules(before or ""))
            extra_modules.update(extract_imported_modules(after))
        elif p.exists():
            file_to_units[str(p)] = plan_changed_units(before, after)

    extra_modules.update(_modules_referencing_non_py(non_py_names, test_path))
    return False, file_to_units, extra_modules


def load_cache(cache_path: Path) -> dict[str, CacheEntry]:
    if not cache_path.exists():
        return {}
    raw = json.loads(cache_path.read_text(encoding="utf-8"))
    return {
        k: CacheEntry(status=v["status"], killed_by=v.get("killed_by"))
        for k, v in raw.items()
        if v.get("status") in ("killed", "survived")
    }


def save_cache(cache_path: Path, cache: dict[str, CacheEntry]) -> None:
    payload = {k: {"status": v.status, "killed_by": v.killed_by} for k, v in cache.items()}
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


def _canonical_sha(payload: object) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


def _git_tree_id(root: Path | None) -> str:
    if root is None:
        return "unknown"
    proc = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD^{tree}"],
        env=repo_neutral_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else "unknown"


def append_telemetry(
    telemetry_path: Path, report: MutationReport, repo_root: Path | None = None
) -> None:
    now_utc = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    metrics = {
        "mutants": report.total,
        "killed": report.killed,
        "survived": report.survived,
        "no_coverage": report.no_coverage,
        "unmutatable": len(report.unmutatable),
        "cached": report.cached,
        "wall_ms": report.duration_ms,
        "p50_ms": report.p50_ms,
        "p95_ms": report.p95_ms,
        "max_ms": report.max_ms,
        "test_durations_ms": {s.nodeid: s.duration_ms for s in report.slow_tests},
    }
    tree_id = _git_tree_id(repo_root)
    record: dict[str, object] = {
        **metrics,
        "run": {"id": f"mutrun_{uuid4().hex[:12]}", "sha": _canonical_sha(metrics), "at": now_utc},
        "tree": {"id": f"tree_{tree_id}", "sha": _canonical_sha(tree_id), "at": now_utc},
        "engine": {
            "id": f"tau_mut_{OPERATOR_VERSION}",
            "sha": _canonical_sha(OPERATOR_VERSION),
            "at": now_utc,
        },
    }
    telemetry_path.parent.mkdir(parents=True, exist_ok=True)
    with telemetry_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")


MAX_DECORATOR_LINE_DELTA = 2


def check_bare_pragmas_in_dir(target_dir: Path) -> list[str]:
    """Scan all .py files under target_dir and return errors for bare `# pragma: no mutate`."""
    errors: list[str] = []
    for path in sorted(target_dir.rglob("*.py")):
        _, bare_lines = parse_no_mutate_pragmas(path.read_text(encoding="utf-8"))
        for lineno in bare_lines:
            errors.append(f"{path}:{lineno}: bare '# pragma: no mutate' without '- <reason>'")
    return errors


def write_last_run_results(results_path: Path, results: list[MutantResult]) -> None:
    source_cache: dict[str, str] = {}
    records: list[dict[str, object]] = []
    for res in results:
        if res.spec.filename not in source_cache:
            source_cache[res.spec.filename] = Path(res.spec.filename).read_text(encoding="utf-8")
        diff = render_mutant_diff(source_cache[res.spec.filename], res.spec)
        records.append(
            {
                "id": f"{res.spec.module_name}:{res.spec.lineno}:{res.spec.mutant_id}",
                "module": res.spec.module_name,
                "function": res.spec.qualname,
                "line": res.spec.lineno,
                "status": res.status,
                "description": res.spec.description,
                "covering_tests": list(res.covering_tests),
                "killing_tests": list(res.killing_tests),
                "passed_tests": list(res.passed_tests),
                "diff": diff,
            }
        )
    results_path.parent.mkdir(parents=True, exist_ok=True)
    results_path.write_text(json.dumps(records, indent=2), encoding="utf-8")


def find_recorded_mutant(results_path: Path, target: str) -> dict[str, Any] | None:
    if not results_path.exists():
        return None
    records: list[dict[str, Any]] = json.loads(results_path.read_text(encoding="utf-8"))
    for rec in records:
        short_key = f"{rec['module']}:{rec['line']}"
        if target in (rec["id"], short_key, rec["function"]):
            return rec
    return None


def write_survivors_jsonl(
    out_path: Path, report: MutationReport, repo_root: Path | None = None
) -> None:
    now_utc = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    tree_id = _git_tree_id(repo_root)
    tree_ref = {"id": f"tree_{tree_id}", "sha": _canonical_sha(tree_id), "at": now_utc}
    engine_ref = {
        "id": f"tau_mut_{OPERATOR_VERSION}",
        "sha": _canonical_sha(OPERATOR_VERSION),
        "at": now_utc,
    }
    source_cache: dict[str, str] = {}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as fh:
        for s in report.survivors:
            if s.spec.filename not in source_cache:
                source_cache[s.spec.filename] = Path(s.spec.filename).read_text(encoding="utf-8")
            diff = render_mutant_diff(source_cache[s.spec.filename], s.spec)
            body = {
                "module": s.spec.module_name,
                "function": s.spec.qualname,
                "line": s.spec.lineno,
                "operator_class": s.spec.operator_class,
                "description": s.spec.description,
                "covering_tests": list(s.covering_tests),
                "diff": diff,
            }
            record = {
                **body,
                "survivor": {
                    "id": f"surv_{s.spec.mutant_id}_{s.spec.func_ast_hash[:8]}",
                    "sha": _canonical_sha(body),
                    "at": now_utc,
                },
                "tree": tree_ref,
                "engine": engine_ref,
            }
            fh.write(json.dumps(record, sort_keys=True) + "\n")


def write_kill_matrix(matrix_path: Path, results: list[MutantResult]) -> None:
    matrix_path.parent.mkdir(parents=True, exist_ok=True)
    with matrix_path.open("w", encoding="utf-8") as fh:
        for res in results:
            row = {
                "mutant": f"{res.spec.module_name}:{res.spec.lineno}:{res.spec.mutant_id}",
                "class": res.spec.operator_class,
                "module": res.spec.module_name,
                "function": res.spec.qualname,
                "line": res.spec.lineno,
                "killing_tests": list(res.killing_tests),
            }
            fh.write(json.dumps(row, sort_keys=True) + "\n")


def _find_code_object(module_code: CodeType, func_name: str, firstlineno: int) -> CodeType | None:
    if (
        module_code.co_name == func_name
        and abs(module_code.co_firstlineno - firstlineno) <= MAX_DECORATOR_LINE_DELTA
    ):
        return module_code
    for const in module_code.co_consts:
        if isinstance(const, CodeType):
            found = _find_code_object(const, func_name, firstlineno)
            if found is not None:
                return found
    return None


def _unwrap_function(member: Any) -> Callable[..., Any] | None:
    candidate = member
    for _ in range(8):
        if inspect.isfunction(candidate):
            return candidate
        wrapped = getattr(candidate, "__wrapped__", None)
        if wrapped is None or wrapped is candidate:
            return None
        candidate = wrapped
    return None


def _collect_targets_and_caches(
    module: Any,
) -> tuple[dict[str, Callable[..., Any]], list[Callable[..., Any]]]:
    targets: dict[str, Callable[..., Any]] = {}
    clearers: list[Callable[..., Any]] = []
    mod_file = str(Path(module.__file__).resolve())

    def _visit(obj: Any, prefix: str = "") -> None:
        for name, member in inspect.getmembers(obj):
            cache_clear = getattr(member, "cache_clear", None)
            if callable(cache_clear):
                clearers.append(cache_clear)
            fn = _unwrap_function(member)
            if fn is not None:
                code = fn.__code__
                if str(Path(code.co_filename).resolve()) == mod_file:
                    targets[f"{prefix}{name}"] = fn
            elif inspect.isclass(member) and getattr(member, "__module__", None) == module.__name__:
                _visit(member, prefix=f"{prefix}{name}.")

    _visit(module)
    return targets, clearers


def _timeout_handler(_signum: int, _frame: FrameType | None) -> None:
    raise TimeoutError("Mutant execution exceeded timeout budget.")


def _run_item_in_process(item: pytest.Item, timeout_s: float) -> bool:
    prev_handler = signal.getsignal(signal.SIGALRM)
    try:
        init_req = getattr(item, "_initrequest", None)
        if callable(init_req):
            init_req()
        item.session._setupstate.setup(item)  # type: ignore[attr-defined]
        if timeout_s > 0:
            signal.signal(signal.SIGALRM, _timeout_handler)
            signal.setitimer(signal.ITIMER_REAL, timeout_s)
        item.runtest()
        return True
    except (Exception, SystemExit, pytest.fail.Exception):
        return False
    finally:
        if timeout_s > 0:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, prev_handler)
        with contextlib.suppress(Exception):
            # Tear down function-scoped fixtures while keeping module/session fixtures alive.
            item.session._setupstate.teardown_exact(item.parent)  # type: ignore[attr-defined]


def _run_items_for_mutant(
    items: list[pytest.Item], timeout_s: float, stop_on_first_kill: bool
) -> tuple[list[str], list[str], int]:
    killers: list[str] = []
    passed: list[str] = []
    tests_run = 0
    for item in items:
        tests_run += 1
        if _run_item_in_process(item, timeout_s=timeout_s):
            passed.append(item.nodeid)
        else:
            killers.append(item.nodeid)
            if stop_on_first_kill:
                break
    return killers, passed, tests_run


def _evaluate_compiled_mutant(
    compiled: CompiledMutant,
    items: list[pytest.Item],
    timeout_s: float,
    cache_clearers: list[Callable[..., Any]],
    stop_on_first_kill: bool = True,
) -> MutantResult:
    if not items:
        return MutantResult(spec=compiled.spec, status="no_coverage")
    t0 = time.perf_counter()
    compiled.target_fn.__code__ = compiled.mutated_code
    compiled.target_fn.__defaults__ = compiled.mutated_defaults
    compiled.target_fn.__kwdefaults__ = compiled.mutated_kwdefaults
    try:
        for clear_fn in cache_clearers:
            clear_fn()
        killers, passed, tests_run = _run_items_for_mutant(items, timeout_s, stop_on_first_kill)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        if killers:
            return MutantResult(
                spec=compiled.spec,
                status="killed",
                killed_by=killers[0],
                killing_tests=tuple(killers),
                passed_tests=tuple(passed),
                covering_tests=tuple(it.nodeid for it in items),
                duration_ms=round(dt_ms, 2),
                tests_run=tests_run,
            )
        return MutantResult(
            spec=compiled.spec,
            status="survived",
            passed_tests=tuple(passed),
            covering_tests=tuple(it.nodeid for it in items),
            duration_ms=round(dt_ms, 2),
            tests_run=tests_run,
        )
    finally:
        compiled.target_fn.__code__ = compiled.original_code
        compiled.target_fn.__defaults__ = compiled.original_defaults
        compiled.target_fn.__kwdefaults__ = compiled.original_kwdefaults
        for clear_fn in cache_clearers:
            clear_fn()


def _hash_file_content(path: Path, memo: dict[Path, str]) -> str:
    if path not in memo:
        if path.suffix == ".py":
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            memo[path] = ast_hash(tree)
        else:
            memo[path] = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    return memo[path]


def _compute_dep_hash(executed_files: set[str], memo: dict[Path, str]) -> str:
    if not executed_files:
        return "none"
    parts: list[str] = []
    for raw_path in sorted(executed_files):
        path = Path(raw_path)
        if path.is_file():
            parts.append(f"{raw_path}:{_hash_file_content(path, memo)}")
    if not parts:
        return "none"
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


_ACTIVE_PLUGINS: list[_MutationPytestPlugin] = []
_audit_state: dict[str, bool] = {"installed": False}


def _ensure_open_audit_hook() -> None:
    if _audit_state["installed"]:
        return

    def _on_audit(event: str, args: tuple[Any, ...]) -> None:
        if event != "open" or not _ACTIVE_PLUGINS or not args:
            return
        raw_target = args[0]
        if isinstance(raw_target, (str, Path)):
            _ACTIVE_PLUGINS[-1].record_opened_file(raw_target)

    sys.addaudithook(_on_audit)
    _audit_state["installed"] = True


class _MutationPytestPlugin:
    def __init__(
        self,
        module_prefix: str,
        target_dir: Path,
        cache: dict[str, CacheEntry],
        options: MutationOptions,
        unit_filter: dict[str, set[str] | None] | None = None,
        extra_modules: set[str] | None = None,
    ) -> None:
        self.module_prefix = module_prefix
        self.target_dir = str(target_dir.resolve())
        self.closure_root = str((options.repo_root or target_dir).resolve())
        self.cache = cache
        self.options = options
        self.unit_filter = unit_filter
        self.extra_modules = extra_modules or set()
        self.items: list[pytest.Item] = []
        self.item_by_id: dict[str, pytest.Item] = {}
        self.test_durations: dict[str, float] = {}
        self.test_fixtures: dict[str, tuple[str, ...]] = {}
        self.line_to_tests: dict[tuple[str, int], set[str]] = defaultdict(set)
        self.test_executed_files: dict[str, set[str]] = defaultdict(set)
        self.cache_clearers: list[Callable[..., Any]] = []
        self.unmutatable: list[str] = []
        self.results: list[MutantResult] = []
        self._current_test: str | None = None
        self._tool_id: int | None = None
        self.report: MutationReport | None = None

    def record_opened_file(self, raw_target: str | Path) -> None:
        tid = self._current_test
        if tid is None:
            return
        resolved = str(Path(raw_target).resolve())
        if resolved.startswith(self.closure_root):
            self.test_executed_files[tid].add(resolved)

    def pytest_collection_modifyitems(self, items: list[pytest.Item]) -> None:
        self.items = list(items)
        self.item_by_id = {item.nodeid: item for item in items}

    def _start_monitoring(self) -> None:
        _ensure_open_audit_hook()
        _ACTIVE_PLUGINS.append(self)
        free_id = next((tid for tid in range(6) if sys.monitoring.get_tool(tid) is None), None)
        if free_id is None:
            raise RuntimeError("No free sys.monitoring tool ID available.")
        self._tool_id = free_id
        sys.monitoring.use_tool_id(self._tool_id, "tau_mut_cov")
        target_dir = self.target_dir
        closure_root = self.closure_root
        path_cache: dict[str, tuple[str, bool, bool]] = {}

        def on_line(code: CodeType, line_number: int) -> None:
            tid = self._current_test
            if tid is None:
                return
            fn = code.co_filename
            entry = path_cache.get(fn)
            if entry is None:
                if fn.startswith("<"):
                    entry = ("", False, False)
                else:
                    resolved = str(Path(fn).resolve())
                    entry = (
                        resolved,
                        resolved.startswith(closure_root),
                        resolved.startswith(target_dir),
                    )
                path_cache[fn] = entry
            resolved, in_closure, in_target = entry
            if in_closure:
                self.test_executed_files[tid].add(resolved)
                if in_target:
                    self.line_to_tests[(resolved, line_number)].add(tid)

        sys.monitoring.register_callback(self._tool_id, sys.monitoring.events.LINE, on_line)
        sys.monitoring.set_events(self._tool_id, sys.monitoring.events.LINE)

    def _stop_monitoring(self) -> None:
        if _ACTIVE_PLUGINS and _ACTIVE_PLUGINS[-1] is self:
            _ACTIVE_PLUGINS.pop()
        if self._tool_id is None:
            return
        sys.monitoring.set_events(self._tool_id, 0)
        sys.monitoring.register_callback(self._tool_id, sys.monitoring.events.LINE, None)
        sys.monitoring.free_tool_id(self._tool_id)
        self._tool_id = None

    def _record_fixture_files(self, item: pytest.Item) -> None:
        raw_names = getattr(item, "fixturenames", ())
        self.test_fixtures[item.nodeid] = tuple(sorted(str(n) for n in raw_names))
        fixtureinfo: Any = getattr(item, "_fixtureinfo", None)
        name2defs: Any = getattr(fixtureinfo, "name2fixturedefs", None)
        if not isinstance(name2defs, dict):
            return
        all_defs: list[Any] = [fdef for defs in name2defs.values() for fdef in defs]  # type: ignore[misc]
        for fdef in all_defs:
            func = getattr(fdef, "func", None)
            src_file = inspect.getsourcefile(func) if callable(func) else None
            if src_file:
                resolved = str(Path(src_file).resolve())
                if resolved.startswith(self.closure_root):
                    self.test_executed_files[item.nodeid].add(resolved)

    def _collect_baseline_coverage(self, session: pytest.Session) -> None:
        self._start_monitoring()
        try:
            for i, item in enumerate(session.items):
                nextitem = session.items[i + 1] if i + 1 < len(session.items) else item.parent
                self._current_test = item.nodeid
                self._record_fixture_files(item)
                t0 = time.perf_counter()
                item.config.hook.pytest_runtest_protocol(item=item, nextitem=nextitem)
                self.test_durations[item.nodeid] = time.perf_counter() - t0
                self._current_test = None
        finally:
            self._stop_monitoring()

    def _compile_specs(
        self,
        source: str,
        specs: list[MutantSpec],
        targets: dict[str, Callable[..., Any]],
        allowed_units: set[str] | None,
    ) -> list[CompiledMutant]:
        out: list[CompiledMutant] = []
        for spec in specs:
            if allowed_units is not None and spec.qualname not in allowed_units:
                continue
            fn_obj = targets.get(spec.qualname)
            if fn_obj is None:
                self.unmutatable.append(f"{spec.module_name}:{spec.lineno} {spec.qualname}")
                continue
            mod_code = compile_mutated_module(source, spec)
            new_code = _find_code_object(
                mod_code, spec.qualname.split(".")[-1], fn_obj.__code__.co_firstlineno
            )
            if new_code is None:
                self.unmutatable.append(f"{spec.module_name}:{spec.lineno} {spec.qualname}")
                continue
            mut_defaults, mut_kwdefaults = mutated_function_defaults(
                source, spec, fn_obj.__defaults__, fn_obj.__kwdefaults__
            )
            out.append(
                CompiledMutant(
                    spec=spec,
                    mutated_code=new_code,
                    original_code=fn_obj.__code__,
                    target_fn=fn_obj,
                    mutated_defaults=mut_defaults,
                    original_defaults=fn_obj.__defaults__,
                    mutated_kwdefaults=mut_kwdefaults,
                    original_kwdefaults=fn_obj.__kwdefaults__,
                )
            )
        return out

    def _compile_loaded_mutants(self) -> list[CompiledMutant]:
        compiled: list[CompiledMutant] = []
        next_id = 1
        for mod_name, mod in sorted(sys.modules.items()):
            mod_file = getattr(mod, "__file__", None)
            if not mod_name.startswith(self.module_prefix) or not mod_file:
                continue
            resolved = str(Path(mod_file).resolve())
            if not resolved.startswith(self.target_dir):
                continue
            allowed_units: set[str] | None = None
            if self.unit_filter is not None and mod_name not in self.extra_modules:
                if resolved not in self.unit_filter:
                    continue
                allowed_units = self.unit_filter[resolved]
            source = Path(resolved).read_text(encoding="utf-8")
            targets, clearers = _collect_targets_and_caches(mod)
            self.cache_clearers.extend(clearers)
            specs = generate_mutant_specs(
                source, mod_name, resolved, start_id=next_id, operators=self.options.operators
            )
            next_id += len(specs)
            compiled.extend(self._compile_specs(source, specs, targets, allowed_units))
        return compiled

    def _eval_one(
        self,
        compiled: CompiledMutant,
        test_hashes: dict[str, str],
        file_hash_memo: dict[Path, str],
    ) -> MutantResult:
        covering_ids = self.line_to_tests.get((compiled.spec.filename, compiled.spec.lineno), set())
        fast_ids, slow_ids = schedule_tests(
            covering_ids, self.test_durations, fast_threshold_s=self.options.fast_threshold_s
        )
        active_ids = fast_ids if self.options.fast_only else fast_ids + slow_ids
        if not active_ids:
            return MutantResult(spec=compiled.spec, status="no_coverage")

        t_hashes = tuple(test_hashes[tid] for tid in active_ids if tid in test_hashes)
        executed_closure: set[str] = set()
        for tid in active_ids:
            executed_closure.update(self.test_executed_files.get(tid, set()))
        dep_hash = _compute_dep_hash(executed_closure, file_hash_memo)
        mutant_sig = f"{compiled.spec.node_index}:{compiled.spec.description}"
        cache_key = make_cache_key(
            compiled.spec.func_ast_hash, mutant_sig, t_hashes, dep_hash=dep_hash
        )
        kill_matrix = self.options.kill_matrix_path is not None
        hit = None if kill_matrix else self.cache.get(cache_key)
        if hit is not None:
            cached_status = "cached_killed" if hit.status == "killed" else "cached_survived"
            return MutantResult(spec=compiled.spec, status=cached_status, killed_by=hit.killed_by)

        active_items = [self.item_by_id[tid] for tid in active_ids if tid in self.item_by_id]
        result = _evaluate_compiled_mutant(
            compiled,
            active_items,
            timeout_s=self.options.timeout_s,
            cache_clearers=self.cache_clearers,
            stop_on_first_kill=not kill_matrix,
        )
        if result.status in ("killed", "survived"):
            self.cache[cache_key] = CacheEntry(
                status=result.status,  # type: ignore[arg-type]
                killed_by=result.killed_by,
            )
        return result

    def pytest_runtestloop(self, session: pytest.Session) -> bool:
        t0 = time.perf_counter()
        self._collect_baseline_coverage(session)
        file_hash_memo: dict[Path, str] = {}
        test_hashes: dict[str, str] = {}
        for item in session.items:
            t_hash = _hash_file_content(Path(str(item.path)).resolve(), file_hash_memo)
            test_hashes[item.nodeid] = f"{item.nodeid}:{t_hash}"
        compiled = self._compile_loaded_mutants()
        self.results = [self._eval_one(c, test_hashes, file_hash_memo) for c in compiled]
        with contextlib.suppress(Exception):
            session._setupstate.teardown_exact(None)  # type: ignore[attr-defined]
        self.report = summarize_results(
            self.results,
            (time.perf_counter() - t0) * 1000.0,
            unmutatable=tuple(sorted(set(self.unmutatable))),
            slow_tests=rank_slow_tests(self.test_durations, self.test_fixtures, limit=25),
        )
        return True


def execute_mutation_run(
    test_path: Path,
    target_dir: Path,
    module_prefix: str,
    options: MutationOptions | None = None,
    unit_filter: dict[str, set[str] | None] | None = None,
    extra_modules: set[str] | None = None,
) -> MutationReport:
    opts = options or MutationOptions()
    cache = load_cache(opts.cache_path) if opts.cache_path is not None else {}
    plugin = _MutationPytestPlugin(
        module_prefix=module_prefix,
        target_dir=target_dir,
        cache=cache,
        options=opts,
        unit_filter=unit_filter,
        extra_modules=extra_modules,
    )
    pytest.main(["-q", "--no-header", "--tb=no", str(test_path)], plugins=[plugin])
    if opts.cache_path is not None:
        save_cache(opts.cache_path, cache)
    if plugin.report is None:
        raise RuntimeError("Mutation plugin did not produce a report.")
    if opts.telemetry_path is not None:
        append_telemetry(opts.telemetry_path, plugin.report, repo_root=opts.repo_root)
    if opts.kill_matrix_path is not None:
        write_kill_matrix(opts.kill_matrix_path, plugin.results)
    if opts.survivors_out_path is not None:
        write_survivors_jsonl(opts.survivors_out_path, plugin.report, repo_root=opts.repo_root)
    if opts.cache_path is not None:
        write_last_run_results(opts.cache_path.with_name("mut-last-run.json"), plugin.results)
    return plugin.report
