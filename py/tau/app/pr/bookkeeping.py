"""`pr.bookkeeping.update`: write a PR's bookkeeping comment, the one writer of every section."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from tau.contracts.pr import Pulls, Thread
from tau.contracts.process import Process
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


def _select_tests(tests_dir: Path, stem: str) -> list[str]:
    direct = sorted(
        str(p)
        for p in tests_dir.glob("test_*.py")
        if p.name != "test_bus_conformance_model.py"
        and (stem in p.name or f"tau.domain.{stem}" in p.read_text())
    )
    if direct:
        return direct
    return sorted(str(p) for p in tests_dir.glob("test_domain*.py"))


_PYTEST_NO_TESTS = 5


def _run_module_mutants(
    src_path: Path,
    lines: frozenset[int] | None,
    *,
    tmp: Path,
    tests_dir: Path,
    process: Process,
    python: str,
) -> tuple[int, int, list[Survivor]]:
    mod_name = f"tau.domain.{src_path.stem}"
    original = src_path.read_text()
    mutants = find_mutants(original, mod_name, lines=lines)
    tests = _select_tests(tests_dir, src_path.stem)
    if not tests:
        return 0, len(mutants), [Survivor(m.module, m.line, m.description) for m in mutants]
    target = tmp / "tau" / "domain" / src_path.name
    killed = 0
    survivors: list[Survivor] = []
    for mutant in mutants:
        target.write_text(mutant.source)
        argv = [python, "-B", "-m", "pytest", "-x", "-q", "--no-cov", "-o", "addopts=", *tests]
        if process.run(argv, cwd=tmp).status not in (0, _PYTEST_NO_TESTS):
            killed += 1
        else:
            survivors.append(Survivor(mutant.module, mutant.line, mutant.description))
    target.write_text(original)
    return killed, len(mutants), survivors


def run(
    root: Path,
    diff_file: Path,
    *,
    process: Process,
    python: str = sys.executable,
) -> MutationReport:
    """Run AST mutation testing on changed lines in changed `tau.domain` modules."""
    changed = changed_lines(diff_file.read_text())
    mod_paths = changed_domain_modules(changed)
    if not mod_paths:
        return MutationReport((), 0, 0, ())
    tests_dir = (root / "py" / "tests").resolve()
    modules: list[str] = []
    survivors: list[Survivor] = []
    killed = total = 0
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str).resolve()
        shutil.copytree(
            root / "py" / "tau",
            tmp / "tau",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        for rel in mod_paths:
            src_path = root / rel
            if not src_path.is_file():
                continue
            modules.append(f"tau.domain.{src_path.stem}")
            mod_killed, mod_total, mod_surv = _run_module_mutants(
                src_path,
                changed.get(rel),
                tmp=tmp,
                tests_dir=tests_dir,
                process=process,
                python=python,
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
        "checks": checks_section(checks(pr.get("statusCheckRollup"))),
        "records": records_section(records(pr.get("files"))),
    }
    if (rev := agent_review(pr.get("reviews"), pr.get("headRefOid"))) is not None:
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
