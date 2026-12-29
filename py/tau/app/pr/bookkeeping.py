"""`pr.bookkeeping.update`: write a PR's bookkeeping comment, the one writer of every section."""

from __future__ import annotations

import json
import multiprocessing
import queue
import shutil
import sys
import tempfile
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from tau.contracts.pr import Pulls, Thread
from tau.contracts.process import Process, ProcessTimeoutError
from tau.domain.bookkeeping import (
    checks_section,
    coverage_section,
    is_bookkeeping,
    mutation_section,
    records_section,
    review_section,
    stack_section,
    with_section,
)
from tau.domain.coverage import changed_lines, coverage_on_changed
from tau.domain.mutation import (
    Mutant,
    MutationReport,
    Survivor,
    changed_domain_modules,
    find_mutants,
    parse_mutation_report,
)
from tau.domain.pr_state import agent_review, checks, records, stack_of


def render(
    *,
    coverage_file: Path | None = None,
    diff_file: Path | None = None,
    mutation_file: Path | None = None,
    base_file: Path | None = None,
    run_url: str = "",
) -> str:
    """Render a measured bookkeeping section (`coverage` or `mutation`) from its input files."""
    base = cast(dict[str, object], json.loads(base_file.read_text())) if base_file else None
    if mutation_file is not None:
        data = cast(dict[str, object], json.loads(mutation_file.read_text()))
        return mutation_section(parse_mutation_report(data, base=base), run_url=run_url)
    if coverage_file is None or diff_file is None:
        raise ValueError("pass either --mutation or both --coverage and --diff")
    cov = cast(dict[str, object], json.loads(coverage_file.read_text()))
    report = coverage_on_changed(cov, changed_lines(diff_file.read_text()), base=base)
    return coverage_section(report, run_url=run_url)


def _select_tests(tests_dir: Path, stem: str) -> tuple[list[str], list[str]]:
    """Split matching tests into fast direct unit tests and slower/indirect tests."""
    primary: list[str] = []
    secondary: list[str] = []
    for p in sorted(tests_dir.glob("test_*.py")):
        if p.name == "test_bus_conformance_model.py":
            continue
        if stem in p.name and not p.name.endswith("_model.py"):
            primary.append(str(p))
        elif stem in p.name or f"tau.domain.{stem}" in p.read_text():
            secondary.append(str(p))
    if primary or secondary:
        return primary, secondary
    return sorted(str(p) for p in tests_dir.glob("test_domain*.py")), []


_PYTEST_ERROR_CODES = frozenset({3, 4})
_PYTEST_NO_TESTS = 5
DEFAULT_MUTANT_TIMEOUT_S = 30.0


@dataclass(frozen=True, slots=True)
class _MutantRunner:
    process: Process
    python: str
    timeout: float


def _pytest_argv(python: str, tests: list[str]) -> list[str]:
    return [
        python,
        "-B",
        "-m",
        "pytest",
        "-x",
        "-q",
        "-p",
        "no:cov",
        "-p",
        "no:xdist",
        "-o",
        "addopts=",
        *tests,
    ]


def _pytest_kills(runner: _MutantRunner, tests: list[str], cwd: Path) -> bool:
    try:
        result = runner.process.run(
            _pytest_argv(runner.python, tests), cwd=cwd, timeout=runner.timeout
        )
    except ProcessTimeoutError:
        return True
    if result.status in _PYTEST_ERROR_CODES:
        stderr = result.stderr.decode(errors="replace").strip()
        raise RuntimeError(f"pytest failed with exit code {result.status}: {stderr}")
    return result.status not in (0, _PYTEST_NO_TESTS)


def _eval_mutant(
    sandbox: Path,
    src_name: str,
    source: str,
    *,
    test_phases: tuple[list[str], list[str]],
    runner: _MutantRunner,
) -> bool:
    primary, secondary = test_phases
    (sandbox / "tau" / "domain" / src_name).write_text(source)
    if primary and _pytest_kills(runner, primary, sandbox):
        return True
    return bool(secondary and _pytest_kills(runner, secondary, sandbox))


def _run_module_mutants(
    src_path: Path,
    mutants: tuple[Mutant, ...],
    *,
    sandboxes: list[Path],
    tests_dir: Path,
    runner: _MutantRunner,
) -> tuple[int, int, list[Survivor]]:
    if not mutants:
        return 0, 0, []
    original = src_path.read_text()
    primary, secondary = _select_tests(tests_dir, src_path.stem)
    if not primary and not secondary:
        return 0, len(mutants), [Survivor(m.module, m.line, m.description) for m in mutants]

    def _run_one(sandbox: Path, source: str) -> bool:
        return _eval_mutant(
            sandbox,
            src_path.name,
            source,
            test_phases=(primary, secondary),
            runner=runner,
        )

    if len(mutants) <= 1 or len(sandboxes) <= 1:
        results = [_run_one(sandboxes[0], m.source) for m in mutants]
    else:
        pool: queue.SimpleQueue[Path] = queue.SimpleQueue()
        for sb in sandboxes:
            pool.put(sb)

        def _eval_pooled(source: str) -> bool:
            sb = pool.get()
            try:
                return _run_one(sb, source)
            finally:
                pool.put(sb)

        with ThreadPoolExecutor(max_workers=len(sandboxes)) as ex:
            results = list(ex.map(_eval_pooled, (m.source for m in mutants)))

    for sb in sandboxes:
        (sb / "tau" / "domain" / src_path.name).write_text(original)

    killed = sum(1 for r in results if r)
    survivors = [
        Survivor(m.module, m.line, m.description)
        for m, is_killed in zip(mutants, results, strict=True)
        if not is_killed
    ]
    return killed, len(mutants), survivors


def run(
    root: Path,
    diff_file: Path,
    *,
    process: Process,
    python: str = sys.executable,
    workers: int | None = None,
    mutant_timeout: float = DEFAULT_MUTANT_TIMEOUT_S,
) -> MutationReport:
    """Run AST mutation testing on changed lines in changed `tau.domain` modules."""
    changed = changed_lines(diff_file.read_text())
    mod_paths = changed_domain_modules(changed)
    if not mod_paths:
        return MutationReport((), 0, 0, ())
    plan: list[tuple[Path, str, tuple[Mutant, ...]]] = []
    for rel in mod_paths:
        src_path = root / rel
        if not src_path.is_file():
            continue
        mod_name = f"tau.domain.{src_path.stem}"
        mutants = find_mutants(src_path.read_text(), mod_name, lines=changed.get(rel))
        plan.append((src_path, mod_name, mutants))
    modules = [mod_name for _, mod_name, _ in plan]
    worker_count = max(1, workers if workers is not None else multiprocessing.cpu_count())
    max_mutants = max((len(mutants) for _, _, mutants in plan), default=0)
    sandbox_count = min(worker_count, max_mutants)
    if sandbox_count == 0:
        return MutationReport(tuple(modules), 0, 0, ())
    tests_dir = (root / "py" / "tests").resolve()
    survivors: list[Survivor] = []
    killed = total = 0
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str).resolve()
        sandboxes: list[Path] = []
        for idx in range(sandbox_count):
            sb = tmp / f"w{idx}"
            shutil.copytree(
                root / "py" / "tau",
                sb / "tau",
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            sandboxes.append(sb)
        runner = _MutantRunner(process=process, python=python, timeout=mutant_timeout)
        for src_path, _, mutants in plan:
            mod_killed, mod_total, mod_surv = _run_module_mutants(
                src_path,
                mutants,
                sandboxes=sandboxes,
                tests_dir=tests_dir,
                runner=runner,
            )
            killed += mod_killed
            total += mod_total
            survivors.extend(mod_surv)
    return MutationReport(tuple(modules), killed, total, tuple(survivors))


def update(pr_number: int, given: Mapping[str, str], *, pulls: Pulls, thread: Thread) -> None:
    """Rebuild the PR's bookkeeping comment: the sections tau reads from the forge, plus the
    `given` sections other jobs measured, keeping any section not rebuilt this time. The comment
    is created the first time and edited in place after that."""
    pr = pulls.view_pr(pr_number)
    sections = {
        "stack": stack_section(pr_number, stack_of(pr_number, pulls.open_prs())),
        "checks": checks_section(checks(list(pr.status_check_rollup))),
        "records": records_section(records(list(pr.files))),
    }
    if (rev := agent_review(list(pr.reviews), pr.head_ref_oid)) is not None:
        sections["review"] = review_section(rev)
    sections.update(given)
    found = next((c for c in thread.comments(pr_number) if is_bookkeeping(c.body)), None)
    body = found.body if found else None
    for name, text in sorted(sections.items()):
        body = with_section(body, name, text)
    if found is None:
        thread.add_comment(pr_number, str(body))
    else:
        thread.edit_comment(found.id, str(body))
