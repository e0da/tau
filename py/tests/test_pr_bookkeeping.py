from __future__ import annotations

import json
import subprocess

import pytest

from tau.adapters.gh_pr import SubprocessGh
from tau.app.pr.bookkeeping import update
from tau.contracts.pr import Comment, PRRef, PullRequest
from tau.domain.bookkeeping import (
    MARKER,
    checks_section,
    coverage_section,
    mutation_section,
    records_section,
    review_section,
    stack_section,
    with_section,
)
from tau.domain.coverage import CoverageReport, FileCoverage
from tau.domain.mutation import MutationReport, Survivor
from tau.domain.pr_state import AgentReview, Check, Record


class Pulls:
    def __init__(self, prs: list[PRRef]) -> None:
        self.prs = prs
        self.rollup: list[dict[str, object]] = []
        self.files: list[dict[str, object]] = []
        self.reviews: list[dict[str, object]] = []
        self.head_sha: str = ""

    def open_prs(self) -> list[PRRef]:
        return self.prs

    def view_pr(self, pr_number: int) -> PullRequest:
        return PullRequest(
            status_check_rollup=tuple(self.rollup),
            files=tuple(self.files),
            reviews=tuple(self.reviews),
            head_ref_oid=self.head_sha,
        )


ALONE = Pulls([PRRef(7, "main", "b7")])


class Thread:
    def __init__(self, comments: list[Comment]) -> None:
        self.store = {c.id: c.body for c in comments}

    def comments(self, pr_number: int) -> list[Comment]:
        return [Comment(i, b) for i, b in self.store.items()]

    def add_comment(self, pr_number: int, body: str) -> None:
        self.store[max(self.store, default=0) + 1] = body

    def edit_comment(self, comment_id: int, body: str) -> None:
        self.store[comment_id] = body


def test_the_first_section_creates_one_marked_comment() -> None:
    forge = Thread([Comment(1, "a review")])
    update(7, {"architecture": "| breaks | 53 |"}, pulls=ALONE, thread=forge)
    assert len(forge.store) == 2
    assert forge.store[2].startswith(MARKER)
    assert "| breaks | 53 |" in forge.store[2]


def test_a_section_is_replaced_in_place_and_others_kept() -> None:
    forge = Thread([])
    update(7, {"architecture": "old"}, pulls=ALONE, thread=forge)
    update(7, {"coverage": "91%"}, pulls=ALONE, thread=forge)
    update(7, {"architecture": "new"}, pulls=ALONE, thread=forge)
    assert len(forge.store) == 1
    body = forge.store[1]
    assert "new" in body and "old" not in body and "91%" in body
    assert body.index("tau:section architecture") < body.index("tau:section coverage")


def test_a_section_name_must_be_an_identifier() -> None:
    with pytest.raises(ValueError, match="lowercase identifier"):
        with_section(None, "Bad Name", "x")


@pytest.mark.parametrize(
    "text", ["a\n<!-- /tau:section x -->\nb", f"{MARKER}\nb", "<!-- tau:section y -->"]
)
def test_section_text_holding_a_marker_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="holds a bookkeeping marker"):
        with_section(None, "x", text)


def test_the_gh_driver_reads_comments_across_pretty_printed_pages() -> None:
    pages = [[{"id": 1, "body": "a"}], [{"id": 2, "body": "b\nc"}]]

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        assert "--slurp" in argv
        return subprocess.CompletedProcess(argv, 0, json.dumps(pages, indent=2), "")

    assert [(c.id, c.body) for c in SubprocessGh(run).comments(7)] == [(1, "a"), (2, "b\nc")]


def test_the_stack_section_is_read_from_branches() -> None:
    prs = [PRRef(5, "main", "a"), PRRef(7, "a", "b"), PRRef(9, "b", "c"), PRRef(3, "main", "z")]
    forge = Thread([])
    update(7, {}, pulls=Pulls(prs), thread=forge)
    assert "Bottom first: #5 → **#7** (this PR) → #9" in forge.store[1]


def test_a_pr_on_main_alone_is_not_stacked() -> None:
    assert stack_section(7, [7]).endswith("Not stacked.")


@pytest.mark.parametrize(
    "section", ["architecture", "architecture=", "=f", "architecture=/no/such"]
)
def test_a_malformed_section_is_refused_cleanly(
    section: str, capsys: pytest.CaptureFixture[str]
) -> None:
    from tau.entrypoints.cli import main

    with pytest.raises(SystemExit) as exit_:
        main(["pr", "bookkeeping", "update", "7", "--section", section])
    assert exit_.value.code == 2
    assert "must be NAME=FILE" in capsys.readouterr().err


def test_the_checks_section_lists_failures_first_with_links() -> None:
    text = checks_section(
        [Check("b", "pass", "u"), Check("a", "fail", ""), Check("c", "pending", "")]
    )
    assert "1 fail, 1 pending, 1 pass" in text
    assert (
        text.index("| a | fail |") < text.index("| c | pending |") < text.index("| [b](u) | pass |")
    )


def test_checks_section_escapes_markdown_brackets_and_pipes() -> None:
    text = checks_section(
        [Check("matrix [a | b]", "pass", "https://u"), Check("x | y", "fail", "")]
    )
    assert r"| [matrix \[a \| b\]](https://u) | pass |" in text
    assert r"| x \| y | fail |" in text


def test_no_checks_says_so() -> None:
    assert checks_section([]).endswith("No checks reported on this head.")


def test_update_writes_the_checks_section_from_the_forge() -> None:
    pulls = Pulls([PRRef(7, "main", "b7")])
    pulls.rollup = [{"name": "ci", "status": "COMPLETED", "conclusion": "FAILURE"}]
    forge = Thread([])
    update(7, {}, pulls=pulls, thread=forge)
    assert "| ci | fail |" in forge.store[1]


def test_sections_follow_canonical_order_with_unknowns_alphabetical_after() -> None:
    body: str | None = None
    for name in (
        "zeta",
        "review",
        "records",
        "alpha",
        "coverage",
        "mutation",
        "architecture",
        "checks",
        "stack",
    ):
        body = with_section(body, name, name)
    assert body is not None
    positions = [
        body.index(f"tau:section {name}")
        for name in (
            "stack",
            "checks",
            "architecture",
            "mutation",
            "coverage",
            "records",
            "review",
            "alpha",
            "zeta",
        )
    ]
    assert positions == sorted(positions)


def test_records_section_lists_ids_and_flags_provisional_first() -> None:
    text = records_section(
        [
            Record("tep-347", "docs/teps/347-pr-state.md", "modified", False),
            Record("r-new-collisions", "docs/records/r-new-collisions.md", "added", True),
        ]
    )
    assert "### Records" in text
    assert "`r-new-collisions`" in text
    assert "needs number before review" in text
    assert "`tep-347`" in text
    assert text.index("r-new-collisions") < text.index("tep-347")


def test_no_records_says_so() -> None:
    assert records_section([]).endswith("No records changed.")


def test_update_writes_the_records_section_from_the_forge_in_order() -> None:
    pulls = Pulls([PRRef(7, "main", "b7")])
    pulls.files = [{"path": "docs/teps/347-pr-state.md", "changeType": "ADDED"}]
    forge = Thread([])
    update(7, {"architecture": "arch"}, pulls=pulls, thread=forge)
    body = forge.store[1]
    assert "`tep-347`" in body
    assert (
        body.index("tau:section stack")
        < body.index("tau:section checks")
        < body.index("tau:section architecture")
        < body.index("tau:section records")
    )


def test_the_gh_driver_requests_changed_files_in_view_pr() -> None:
    seen: list[list[str]] = []

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        if argv[:3] == ["gh", "pr", "view"]:
            return subprocess.CompletedProcess(
                argv, 0, json.dumps({"files": [{"path": "docs/teps/10-grammar.md"}]}), ""
            )
        graphql: dict[str, object] = {
            "data": {
                "repository": {
                    "pullRequest": {
                        "reviewThreads": {"pageInfo": {"hasNextPage": False}, "nodes": []}
                    }
                }
            }
        }
        return subprocess.CompletedProcess(argv, 0, json.dumps(graphql), "")

    payload = SubprocessGh(run).view_pr(7)
    view_args = seen[0]
    fields = view_args[view_args.index("--json") + 1].split(",")
    assert "files" in fields
    assert payload.files == ({"path": "docs/teps/10-grammar.md"},)


def test_coverage_section_lists_uncovered_files_first_with_ranges_and_run_link() -> None:
    report = CoverageReport(
        files=(
            FileCoverage("py/tau/domain/b.py", 4, 4, ()),
            FileCoverage("py/tau/domain/a.py", 2, 5, (10, 11, 12, 19)),
        ),
        head_percent=98.2,
        base_percent=None,
    )
    text = coverage_section(report, run_url="https://example.test/runs/1")
    assert "Changed lines: 6/9 (66.7%)" in text
    assert "base not measured" in text
    assert "[CI run](https://example.test/runs/1)" in text
    assert "| `py/tau/domain/a.py` | 2/5 | 10-12, 19 |" in text
    assert "| `py/tau/domain/b.py` | 4/4 | — |" in text
    assert text.index("py/tau/domain/a.py") < text.index("py/tau/domain/b.py")


def test_coverage_section_shows_delta_or_no_change_against_base() -> None:
    unchanged = CoverageReport(files=(), head_percent=98.2, base_percent=98.2)
    text = coverage_section(unchanged)
    assert "No executable lines changed" in text
    assert "no change" in text

    improved = CoverageReport(
        files=(FileCoverage("py/tau/domain/a.py", 3, 3, ()),),
        head_percent=98.5,
        base_percent=98.0,
    )
    assert "+0.5 pp" in coverage_section(improved)

    unmeasured = CoverageReport(files=(), head_percent=None, base_percent=None)
    assert "base not measured" in coverage_section(unmeasured)


def test_cli_renders_coverage_section_from_files(
    tmp_path: pytest.TempPathFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    from pathlib import Path

    from tau.entrypoints.cli import main

    base_dir = Path(str(tmp_path))
    cov_path = base_dir / "cov.json"
    diff_path = base_dir / "pr.diff"
    cov_path.write_text(
        json.dumps(
            {
                "files": {"tau/domain/a.py": {"executed_lines": [1], "missing_lines": [2]}},
                "totals": {"percent_covered": 50.0},
            }
        )
    )
    diff_path.write_text("+++ b/py/tau/domain/a.py\n@@ -0,0 +1,2 @@\n+a\n+b\n")
    with pytest.raises(SystemExit) as exit_:
        main(
            [
                "pr",
                "bookkeeping",
                "render",
                "--coverage",
                str(cov_path),
                "--diff",
                str(diff_path),
                "--run-url",
                "https://example.test/runs/9",
            ]
        )
    assert exit_.value.code == 0
    out = capsys.readouterr().out
    assert "| `py/tau/domain/a.py` | 1/2 | 2 |" in out
    assert "[CI run](https://example.test/runs/9)" in out


def test_mutation_section_lists_survivors_by_module_line_and_mutant() -> None:
    report = MutationReport(
        modules=("tau.domain.b", "tau.domain.a"),
        killed=8,
        total=10,
        survivors=(
            Survivor("tau.domain.b", 20, "`and` → `or`"),
            Survivor("tau.domain.a", 12, "`==` → `!=`"),
        ),
        base_killed=7,
        base_total=10,
    )
    text = mutation_section(report, run_url="https://example.test/runs/4")
    assert "Killed: 8/10 (80.0%)" in text
    assert "+10.0 pp" in text
    assert "[CI run](https://example.test/runs/4)" in text
    assert "| `tau.domain.a` | 12 | `==` → `!=` |" in text
    assert "| `tau.domain.b` | 20 | `and` → `or` |" in text
    assert text.index("tau.domain.a") < text.index("tau.domain.b")


def test_mutation_section_covers_empty_zero_and_no_survivors_cases() -> None:
    assert "No domain modules changed" in mutation_section(MutationReport((), 0, 0, ()))
    assert "base not measured" in mutation_section(MutationReport((), 0, 0, ()))
    zero = MutationReport(("tau.domain.a",), 0, 0, ())
    assert "0 mutants in 1 changed module(s)" in mutation_section(zero)
    clean = MutationReport(("tau.domain.a",), 5, 5, (), base_killed=5, base_total=5)
    clean_text = mutation_section(clean)
    assert "no change" in clean_text
    assert "No survivors." in clean_text


def test_cli_renders_mutation_section_from_json(
    tmp_path: pytest.TempPathFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    from pathlib import Path

    from tau.entrypoints.cli import main

    base_dir = Path(str(tmp_path))
    mut_path = base_dir / "mut.json"
    mut_path.write_text(
        json.dumps(
            {
                "modules": ["tau.domain.sample"],
                "killed": 1,
                "total": 2,
                "survivors": [{"module": "tau.domain.sample", "line": 7, "mutant": "`<` → `<=`"}],
            }
        )
    )
    with pytest.raises(SystemExit) as exit_:
        main(
            [
                "pr",
                "bookkeeping",
                "render",
                "--mutation",
                str(mut_path),
                "--run-url",
                "https://example.test/runs/11",
            ]
        )
    assert exit_.value.code == 0
    out = capsys.readouterr().out
    assert "| `tau.domain.sample` | 7 | `<` → `<=` |" in out
    assert "[CI run](https://example.test/runs/11)" in out


def test_mutation_run_executes_mutants_without_editing_source_tree(
    tmp_path: pytest.TempPathFactory,
) -> None:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from tau.app.pr.bookkeeping import run as run_mutation
    from tau.contracts.process import Exit, Running

    root = Path(str(tmp_path))
    mod = root / "py" / "tau" / "domain" / "tiny.py"
    mod.parent.mkdir(parents=True)
    original = "def is_one(x: int) -> bool:\n    return x == 1\n"
    mod.write_text(original)
    test_file = root / "py" / "tests" / "test_tiny.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text("from tau.domain.tiny import is_one\n")
    diff = root / "pr.diff"
    diff.write_text("+++ b/py/tau/domain/tiny.py\n@@ -0,0 +1,2 @@\n+a\n+b\n")

    class FakeProcess:
        def __init__(self) -> None:
            self.calls: list[tuple[tuple[str, ...], Path | None]] = []

        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: Path | None = None,
            env: Mapping[str, str] | None = None,
            stdin: bytes = b"",
            timeout: float | None = None,
        ) -> Exit:
            argv_t = tuple(argv)
            self.calls.append((argv_t, cwd))
            return Exit(argv_t, 0, b"", b"")

        def tee(self, argv: Sequence[str]) -> Exit:
            raise NotImplementedError

        def start(self, argv: Sequence[str]) -> Running:
            raise NotImplementedError

    proc = FakeProcess()
    report = run_mutation(root, diff, process=proc)
    assert report.modules == ("tau.domain.tiny",)
    assert report.total == 1
    assert report.killed == 0
    assert report.survivors == (Survivor("tau.domain.tiny", 2, "`==` → `!=`"),)
    assert mod.read_text() == original
    assert len(proc.calls) == 1
    assert "-B" in proc.calls[0][0]


def test_mutation_run_ignores_pycache_and_counts_exit_5_or_no_tests_as_survivors(
    tmp_path: pytest.TempPathFactory,
) -> None:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from tau.app.pr.bookkeeping import run as run_mutation
    from tau.contracts.process import Exit, Running

    root = Path(str(tmp_path))
    mod = root / "py" / "tau" / "domain" / "tiny.py"
    mod.parent.mkdir(parents=True)
    mod.write_text("def is_one(x: int) -> bool:\n    return x == 1\n")
    stale_pyc = mod.parent / "__pycache__" / "tiny.cpython-314.pyc"
    stale_pyc.parent.mkdir()
    stale_pyc.write_bytes(b"stale")
    (root / "py" / "tests").mkdir(parents=True)
    diff = root / "pr.diff"
    diff.write_text("+++ b/py/tau/domain/tiny.py\n@@ -0,0 +1,2 @@\n+a\n+b\n")

    class ExitFiveProcess:
        def __init__(self) -> None:
            self.saw_pyc = False
            self.calls = 0

        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: Path | None = None,
            env: Mapping[str, str] | None = None,
            stdin: bytes = b"",
            timeout: float | None = None,
        ) -> Exit:
            self.calls += 1
            if cwd is not None and any(cwd.rglob("*.pyc")):
                self.saw_pyc = True
            return Exit(tuple(argv), 5, b"", b"")

        def tee(self, argv: Sequence[str]) -> Exit:
            raise NotImplementedError

        def start(self, argv: Sequence[str]) -> Running:
            raise NotImplementedError

    # No test files at all -> must survive without calling pytest
    proc_empty = ExitFiveProcess()
    empty_report = run_mutation(root, diff, process=proc_empty)
    assert empty_report.killed == 0
    assert empty_report.total == 1
    assert len(empty_report.survivors) == 1
    assert proc_empty.calls == 0

    # Test file exists, pytest exits 5 (NO_TESTS_COLLECTED) -> survives, and no .pyc copied into tmp
    (root / "py" / "tests" / "test_tiny.py").write_text("from tau.domain.tiny import is_one\n")
    proc_five = ExitFiveProcess()
    five_report = run_mutation(root, diff, process=proc_five)
    assert five_report.killed == 0
    assert five_report.total == 1
    assert len(five_report.survivors) == 1
    assert proc_five.calls == 1
    assert not proc_five.saw_pyc


def test_mutation_run_runs_primary_tests_first_and_skips_secondary_on_kill(
    tmp_path: pytest.TempPathFactory,
) -> None:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from tau.app.pr.bookkeeping import run as run_mutation
    from tau.contracts.process import Exit, Running

    root = Path(str(tmp_path))
    mod = root / "py" / "tau" / "domain" / "tiny.py"
    mod.parent.mkdir(parents=True)
    mod.write_text("def check(x: int) -> bool:\n    return x == 1 and x < 5\n")
    tests_dir = root / "py" / "tests"
    tests_dir.mkdir(parents=True)
    unit_test = tests_dir / "test_tiny.py"
    unit_test.write_text("from tau.domain.tiny import check\n")
    model_test = tests_dir / "test_tiny_model.py"
    model_test.write_text("from tau.domain.tiny import check\n")
    diff = root / "pr.diff"
    diff.write_text("+++ b/py/tau/domain/tiny.py\n@@ -0,0 +1,2 @@\n+a\n+b\n")

    class TwoPhaseProcess:
        def __init__(self) -> None:
            self.calls: list[tuple[str, ...]] = []

        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: Path | None = None,
            env: Mapping[str, str] | None = None,
            stdin: bytes = b"",
            timeout: float | None = None,
        ) -> Exit:
            argv_t = tuple(argv)
            self.calls.append(argv_t)
            assert cwd is not None
            src = (cwd / "tau" / "domain" / "tiny.py").read_text()
            if str(unit_test) in argv_t:
                # Primary test kills `!=` mutation, lets others pass
                status = 1 if "!=" in src else 0
                return Exit(argv_t, status, b"", b"")
            # Secondary model test kills `<=` mutation, lets `or` survive
            status = 1 if "<=" in src else 0
            return Exit(argv_t, status, b"", b"")

        def tee(self, argv: Sequence[str]) -> Exit:
            raise NotImplementedError

        def start(self, argv: Sequence[str]) -> Running:
            raise NotImplementedError

    proc = TwoPhaseProcess()
    report = run_mutation(root, diff, process=proc, workers=2)
    assert report.total == 3
    assert report.killed == 2
    assert report.survivors == (Survivor("tau.domain.tiny", 2, "`and` → `or`"),)
    # 3 primary calls + only 2 secondary calls (killed mutant skipped secondary)
    assert len(proc.calls) == 5
    assert all("-p" in call and "no:xdist" in call for call in proc.calls)
    assert all("--no-cov" not in call for call in proc.calls)


def test_mutation_run_invokes_real_pytest_with_zero_exit_on_passing_test(
    tmp_path: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from tau.app.pr.bookkeeping import run as run_mutation
    from tau.contracts.process import Exit, Running

    root = Path(str(tmp_path))
    mod = root / "py" / "tau" / "domain" / "tiny.py"
    mod.parent.mkdir(parents=True)
    (root / "py" / "tau" / "__init__.py").write_text("")
    (root / "py" / "tau" / "domain" / "__init__.py").write_text("")
    mod.write_text("def is_one(x: int) -> bool:\n    return x == 1\n")
    tests_dir = root / "py" / "tests"
    tests_dir.mkdir(parents=True)
    # Intentionally weak test that passes even when `==` is mutated to `!=`, so real pytest must
    # return exit code 0 (not 4 from invalid CLI flags).
    (tests_dir / "test_tiny.py").write_text(
        "from tau.domain.tiny import is_one\n\n"
        "def test_smoke() -> None:\n"
        "    assert callable(is_one)\n"
    )
    diff = root / "pr.diff"
    diff.write_text("+++ b/py/tau/domain/tiny.py\n@@ -0,0 +1,2 @@\n+a\n+b\n")

    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.setenv("PYTEST_ADDOPTS", "--noconftest")
    exit_codes: list[int] = []

    class RealSubprocess:
        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: Path | None = None,
            env: Mapping[str, str] | None = None,
            stdin: bytes = b"",
            timeout: float | None = None,
        ) -> Exit:
            cp = subprocess.run(argv, cwd=cwd, capture_output=True, check=False)
            exit_codes.append(cp.returncode)
            return Exit(tuple(argv), cp.returncode, cp.stdout, cp.stderr)

        def tee(self, argv: Sequence[str]) -> Exit:
            raise NotImplementedError

        def start(self, argv: Sequence[str]) -> Running:
            raise NotImplementedError

    report = run_mutation(root, diff, process=RealSubprocess(), workers=1)
    assert exit_codes == [0]
    assert report.total == 1
    assert report.killed == 0


@pytest.mark.parametrize("exit_code", [3, 4])
def test_mutation_run_raises_on_pytest_usage_or_internal_error(
    tmp_path: pytest.TempPathFactory, exit_code: int
) -> None:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from tau.app.pr.bookkeeping import run as run_mutation
    from tau.contracts.process import Exit, Running

    root = Path(str(tmp_path))
    mod = root / "py" / "tau" / "domain" / "tiny.py"
    mod.parent.mkdir(parents=True)
    mod.write_text("def is_one(x: int) -> bool:\n    return x == 1\n")
    tests_dir = root / "py" / "tests"
    tests_dir.mkdir(parents=True)
    (tests_dir / "test_tiny.py").write_text("from tau.domain.tiny import is_one\n")
    diff = root / "pr.diff"
    diff.write_text("+++ b/py/tau/domain/tiny.py\n@@ -0,0 +1,2 @@\n+a\n+b\n")

    class BrokenPytestProcess:
        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: Path | None = None,
            env: Mapping[str, str] | None = None,
            stdin: bytes = b"",
            timeout: float | None = None,
        ) -> Exit:
            return Exit(tuple(argv), exit_code, b"", b"ERROR: unrecognized arguments")

        def tee(self, argv: Sequence[str]) -> Exit:
            raise NotImplementedError

        def start(self, argv: Sequence[str]) -> Running:
            raise NotImplementedError

    with pytest.raises(RuntimeError, match=f"exit code {exit_code}"):
        run_mutation(root, diff, process=BrokenPytestProcess(), workers=1)


def test_mutation_run_marks_timed_out_mutant_as_killed(
    tmp_path: pytest.TempPathFactory,
) -> None:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from tau.app.pr.bookkeeping import run as run_mutation
    from tau.contracts.process import Exit, ProcessTimeoutError, Running

    root = Path(str(tmp_path))
    mod = root / "py" / "tau" / "domain" / "tiny.py"
    mod.parent.mkdir(parents=True)
    mod.write_text("def is_one(x: int) -> bool:\n    return x == 1\n")
    tests_dir = root / "py" / "tests"
    tests_dir.mkdir(parents=True)
    (tests_dir / "test_tiny.py").write_text("from tau.domain.tiny import is_one\n")
    diff = root / "pr.diff"
    diff.write_text("+++ b/py/tau/domain/tiny.py\n@@ -0,0 +1,2 @@\n+a\n+b\n")

    seen_timeouts: list[float | None] = []

    class HangingProcess:
        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: Path | None = None,
            env: Mapping[str, str] | None = None,
            stdin: bytes = b"",
            timeout: float | None = None,
        ) -> Exit:
            seen_timeouts.append(timeout)
            raise ProcessTimeoutError(tuple(argv), timeout or 0.0)

        def tee(self, argv: Sequence[str]) -> Exit:
            raise NotImplementedError

        def start(self, argv: Sequence[str]) -> Running:
            raise NotImplementedError

    report = run_mutation(root, diff, process=HangingProcess(), workers=1, mutant_timeout=5.0)
    assert seen_timeouts == [5.0]
    assert report == MutationReport(("tau.domain.tiny",), 1, 1, ())


def test_mutation_run_kills_real_infinite_loop_mutant_within_timeout(
    tmp_path: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pathlib import Path

    from tau.adapters.config import subprocess_env
    from tau.adapters.process.subprocess import SubprocessProcess
    from tau.app.pr.bookkeeping import run as run_mutation

    root = Path(str(tmp_path))
    mod = root / "py" / "tau" / "domain" / "looper.py"
    mod.parent.mkdir(parents=True)
    (root / "py" / "tau" / "__init__.py").write_text("")
    (root / "py" / "tau" / "domain" / "__init__.py").write_text("")
    mod.write_text(
        "def stop_now() -> int:\n"
        "    keep_going = False\n"
        "    while True:\n"
        "        if not keep_going:\n"
        "            break\n"
        "    return 1\n"
    )
    tests_dir = root / "py" / "tests"
    tests_dir.mkdir(parents=True)
    (tests_dir / "test_looper.py").write_text(
        "from tau.domain.looper import stop_now\n\n"
        "def test_stop_now() -> None:\n"
        "    assert stop_now() == 1\n"
    )
    diff = root / "pr.diff"
    diff.write_text("+++ b/py/tau/domain/looper.py\n@@ -0,0 +1,2 @@\n+a\n+b\n")

    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.setenv("PYTEST_ADDOPTS", "--noconftest")

    report = run_mutation(
        root,
        diff,
        process=SubprocessProcess(subprocess_env),
        workers=1,
        mutant_timeout=0.5,
    )
    assert report.total == 1
    assert report.killed == 1
    assert report.survivors == ()


def test_mutation_run_caps_sandboxes_to_max_mutants_and_skips_copy_for_zero(
    tmp_path: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from tau.app.pr.bookkeeping import run as run_mutation
    from tau.contracts.process import Exit, Running

    root = Path(str(tmp_path))
    mod = root / "py" / "tau" / "domain" / "tiny.py"
    mod.parent.mkdir(parents=True)
    mod.write_text("def noop(x: int) -> int:\n    return x\n")
    (root / "py" / "tests").mkdir(parents=True)
    diff = root / "pr.diff"
    diff.write_text("+++ b/py/tau/domain/tiny.py\n@@ -0,0 +1,2 @@\n+a\n+b\n")

    copied_roots: list[Path] = []
    real_copytree = shutil.copytree

    def counting_copytree(src: object, dst: object, *args: object, **kwargs: object) -> object:
        if Path(str(src)) == root / "py" / "tau":
            copied_roots.append(Path(str(dst)))
        return real_copytree(src, dst, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(shutil, "copytree", counting_copytree)

    class PassProcess:
        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: Path | None = None,
            env: Mapping[str, str] | None = None,
            stdin: bytes = b"",
            timeout: float | None = None,
        ) -> Exit:
            return Exit(tuple(argv), 0, b"", b"")

        def tee(self, argv: Sequence[str]) -> Exit:
            raise NotImplementedError

        def start(self, argv: Sequence[str]) -> Running:
            raise NotImplementedError

    # 0 mutants -> 0 sandbox copies
    zero_report = run_mutation(root, diff, process=PassProcess(), workers=8)
    assert zero_report == MutationReport(("tau.domain.tiny",), 0, 0, ())
    assert len(copied_roots) == 0

    # 1 mutant with workers=8 -> only 1 sandbox copy
    mod.write_text("def is_one(x: int) -> bool:\n    return x == 1\n")
    (root / "py" / "tests" / "test_tiny.py").write_text("from tau.domain.tiny import is_one\n")
    one_report = run_mutation(root, diff, process=PassProcess(), workers=8)
    assert one_report.total == 1
    assert len(copied_roots) == 1


def test_review_section_shows_round_verdict_head_and_movement() -> None:
    same = review_section(
        AgentReview(2, "approved", "gemini", "11b4251999", "11b4251999", head_moved=False)
    )
    assert "Round 2: **approved** at `11b4251` (head unchanged) · reviewer: `gemini`" in same

    moved = review_section(
        AgentReview(1, "changes requested", "gemini", "0c0e999111", "11b4251999", head_moved=True)
    )
    assert "Round 1: **changes requested** at `0c0e999` (head moved to `11b4251`)" in moved

    unknown = review_section(AgentReview(1, "commented", "gemini", "", "11b4251999", False))
    assert "(head unknown)" in unknown
    assert review_section(None).endswith("No agent review yet.")


def test_update_writes_review_section_only_when_review_app_present() -> None:
    pulls = Pulls([PRRef(7, "main", "b7")])
    forge = Thread([])
    update(7, {}, pulls=pulls, thread=forge)
    assert "tau:section review" not in forge.store[1]

    pulls.head_sha = "11b4251999"
    pulls.reviews = [
        {
            "author": {"login": "e0da-review"},
            "body": "Reviewer: gemini\n\nApproved.",
            "state": "APPROVED",
            "submittedAt": "2026-12-11T01:14:52Z",
            "commit": {"oid": "11b4251999"},
        }
    ]
    update(7, {}, pulls=pulls, thread=forge)
    body = forge.store[1]
    assert "tau:section review" in body
    assert "Round 1: **approved** at `11b4251` (head unchanged)" in body
    assert body.index("tau:section records") < body.index("tau:section review")
