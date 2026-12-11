from __future__ import annotations

from tau.domain.coverage import CoverageReport, FileCoverage, changed_lines, coverage_on_changed


def test_changed_lines_extracts_added_and_modified_ranges_from_unified_diff() -> None:
    diff = "\n".join(
        [
            "diff --git a/py/tau/domain/a.py b/py/tau/domain/a.py",
            "--- a/py/tau/domain/a.py",
            "+++ b/py/tau/domain/a.py",
            "@@ -5,0 +6,3 @@",
            "+line6",
            "+line7",
            "+line8",
            "@@ -20 +23 @@",
            "+line23",
            "@@ -30,2 +32,0 @@",
            "-deleted1",
            "-deleted2",
            "diff --git a/py/tau/domain/gone.py b/py/tau/domain/gone.py",
            "--- a/py/tau/domain/gone.py",
            "+++ /dev/null",
            "@@ -1,2 +0,0 @@",
            "-bye",
        ]
    )
    assert changed_lines(diff) == {"py/tau/domain/a.py": frozenset({6, 7, 8, 23})}


def test_coverage_on_changed_computes_per_file_counts_uncovered_and_base_delta() -> None:
    cov: dict[str, object] = {
        "files": {
            "tau/domain/a.py": {"executed_lines": [1, 6, 7], "missing_lines": [8, 23]},
            "tau/domain/b.py": {"executed_lines": [10, 11], "missing_lines": []},
        },
        "totals": {"percent_covered": 98.5},
    }
    base: dict[str, object] = {"totals": {"percent_covered": 98.0}}
    changed = {
        "py/tau/domain/a.py": frozenset({6, 7, 8, 9, 23}),
        "py/tau/domain/b.py": frozenset({10, 11}),
        "docs/notes.md": frozenset({1, 2}),
    }
    report = coverage_on_changed(cov, changed, base=base)
    assert report == CoverageReport(
        files=(
            FileCoverage("py/tau/domain/a.py", 2, 4, (8, 23)),
            FileCoverage("py/tau/domain/b.py", 2, 2, ()),
        ),
        head_percent=98.5,
        base_percent=98.0,
    )


def test_coverage_on_changed_skips_files_with_only_non_executable_changes() -> None:
    cov: dict[str, object] = {
        "files": {"tau/domain/a.py": {"executed_lines": [1], "missing_lines": [2]}},
        "totals": {"percent_covered": 50.0},
    }
    report = coverage_on_changed(cov, {"py/tau/domain/a.py": frozenset({99})})
    assert report == CoverageReport(files=(), head_percent=50.0, base_percent=None)


def test_coverage_on_changed_handles_missing_or_malformed_payloads() -> None:
    report = coverage_on_changed({}, {"py/tau/domain/a.py": frozenset({1})})
    assert report == CoverageReport(files=(), head_percent=None, base_percent=None)
    bad: dict[str, object] = {
        "files": {"tau/domain/a.py": {"executed_lines": "bad", "missing_lines": None}},
        "totals": {"percent_covered": True},
    }
    assert coverage_on_changed(bad, {"tau/domain/a.py": frozenset({1})}) == CoverageReport(
        files=(), head_percent=None, base_percent=None
    )
