"""Real-code property models (Models 1-3, 5-6) driving tau.app.mutation."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from tau.app.mutation import run_mutation_suite
from tau.contracts.mutation import MutationOptions, MutationReport


def _run_toy(
    project_dir: Path,
    module_prefix: str,
    options: MutationOptions,
) -> MutationReport:
    sys.path.insert(0, str(project_dir))
    try:
        return run_mutation_suite(
            test_path=project_dir / "test_subject.py",
            target_dir=project_dir,
            module_prefix=module_prefix,
            options=options,
        )
    finally:
        sys.path.remove(str(project_dir))
        for name in list(sys.modules):
            if name in ("subject", "callee", "conftest", "test_subject"):
                sys.modules.pop(name, None)


def _verdict(report: MutationReport) -> tuple[int, int, tuple[str, ...]]:
    return (
        report.killed,
        report.survived,
        tuple(sorted(f"{s.spec.qualname}:{s.spec.description}" for s in report.survivors)),
    )


@settings(max_examples=6, deadline=None)
@given(
    edit_kind=st.sampled_from(["callee", "fixture", "subject"]),
    offset=st.integers(min_value=1, max_value=5),
)
def test_model1_differential_oracle_incremental_equals_fresh(
    edit_kind: str,
    offset: int,
) -> None:
    """Model 1: Incremental cached run matches fresh full run after random edits."""
    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        (root / "callee.py").write_text("def helper(x: int) -> int:\n    return x + 1\n")
        (root / "subject.py").write_text(
            "from callee import helper\n\ndef compute(x: int) -> int:\n    return helper(x) + 2\n"
        )
        (root / "conftest.py").write_text(
            "import pytest\n\n@pytest.fixture\ndef base_val() -> int:\n    return 10\n"
        )
        (root / "test_subject.py").write_text(
            "from subject import compute\n\n"
            "def test_compute(base_val: int) -> None:\n"
            "    assert compute(base_val) == base_val + 3\n"
        )
        cache_path = root / "cache.json"
        # Warm cache
        _run_toy(
            root,
            "subject",
            MutationOptions(cache_path=cache_path, repo_root=root),
        )

        # Apply random edit
        if edit_kind == "callee":
            (root / "callee.py").write_text(
                f"def helper(x: int) -> int:\n    return x + {offset}\n"
            )
            (root / "test_subject.py").write_text(
                "from subject import compute\n\n"
                "def test_compute(base_val: int) -> None:\n"
                f"    assert compute(base_val) == base_val + {offset + 2}\n"
            )
        elif edit_kind == "fixture":
            (root / "conftest.py").write_text(
                f"import pytest\n\n@pytest.fixture\ndef base_val() -> int:\n    return {offset}\n"
            )
        else:
            (root / "subject.py").write_text(
                "from callee import helper\n\n"
                f"def compute(x: int) -> int:\n    return helper(x) + {offset}\n"
            )
            (root / "test_subject.py").write_text(
                "from subject import compute\n\n"
                "def test_compute(base_val: int) -> None:\n"
                f"    assert compute(base_val) == base_val + {offset + 1}\n"
            )

        inc = _run_toy(root, "subject", MutationOptions(cache_path=cache_path, repo_root=root))
        fresh = _run_toy(root, "subject", MutationOptions(cache_path=None, repo_root=root))
        assert _verdict(inc) == _verdict(fresh)


def test_model2_cache_key_invalidates_on_callee_change(tmp_path: Path) -> None:
    """Model 2: Editing an executed callee invalidates cache even if subject+test stay same."""
    (tmp_path / "callee.py").write_text("def mult(x: int) -> int:\n    return x * 2\n")
    (tmp_path / "subject.py").write_text(
        "from callee import mult\n\ndef calc(x: int) -> int:\n    return mult(x) + 0\n"
    )
    (tmp_path / "test_subject.py").write_text(
        "from subject import calc\n\ndef test_calc() -> None:\n    assert calc(3) >= 0\n"
    )
    cache_path = tmp_path / "cache.json"
    r1 = _run_toy(tmp_path, "subject", MutationOptions(cache_path=cache_path, repo_root=tmp_path))
    assert r1.cached == 0

    # Mutate callee.py ONLY (subject.py and test_subject.py untouched)
    (tmp_path / "callee.py").write_text("def mult(x: int) -> int:\n    return x * 3\n")
    r2 = _run_toy(tmp_path, "subject", MutationOptions(cache_path=cache_path, repo_root=tmp_path))
    assert r2.cached == 0


def test_model2_cache_key_invalidates_on_data_file_change(tmp_path: Path) -> None:
    """Model 2: Editing a golden/data file opened during a test invalidates cache."""
    (tmp_path / "golden.txt").write_text("expected-v1\n", encoding="utf-8")
    (tmp_path / "subject.py").write_text(
        "from pathlib import Path\n\n"
        "def check(val: str) -> bool:\n"
        '    want = (Path(__file__).parent / "golden.txt").read_text(encoding="utf-8").strip()\n'
        "    return val == want\n"
    )
    (tmp_path / "test_subject.py").write_text(
        "from subject import check\n\n"
        "def test_check() -> None:\n"
        '    assert check("expected-v1") is True\n'
    )
    cache_path = tmp_path / "cache.json"
    r1 = _run_toy(tmp_path, "subject", MutationOptions(cache_path=cache_path, repo_root=tmp_path))
    assert r1.cached == 0

    # Edit golden.txt ONLY (subject.py and test_subject.py untouched)
    (tmp_path / "golden.txt").write_text("expected-v2\n", encoding="utf-8")
    r2 = _run_toy(tmp_path, "subject", MutationOptions(cache_path=cache_path, repo_root=tmp_path))
    assert r2.cached == 0


def test_model2_session_fixture_in_conftest_invalidates_later_test_cache(tmp_path: Path) -> None:
    """Bug 3: Editing a session fixture in conftest invalidates cache for later tests too."""
    (tmp_path / "conftest.py").write_text(
        "import pytest\n\n@pytest.fixture(scope='session')\ndef shared_k() -> int:\n    return 1\n"
    )
    (tmp_path / "subject.py").write_text("def add_k(x: int, k: int) -> int:\n    return x + k\n")
    (tmp_path / "test_subject.py").write_text(
        "from subject import add_k\n\n"
        "def test_first_sets_up_fixture(shared_k: int) -> None:\n"
        "    assert shared_k == 1\n\n"
        "def test_second_uses_subject(shared_k: int) -> None:\n"
        "    assert add_k(2, shared_k) == 3\n"
    )
    cache_path = tmp_path / "cache.json"
    r1 = _run_toy(tmp_path, "subject", MutationOptions(cache_path=cache_path, repo_root=tmp_path))
    assert r1.cached == 0

    (tmp_path / "conftest.py").write_text(
        "import pytest\n\n@pytest.fixture(scope='session')\ndef shared_k() -> int:\n    return 2\n"
    )
    r2 = _run_toy(tmp_path, "subject", MutationOptions(cache_path=cache_path, repo_root=tmp_path))
    assert r2.cached == 0


def test_model5_system_exit_is_counted_as_killed(tmp_path: Path) -> None:
    """Bug 1: A mutant triggering sys.exit() is counted as killed, not crashing the runner."""
    (tmp_path / "subject.py").write_text(
        "import sys\n\ndef guard(x: int) -> None:\n    if x == 0:\n        sys.exit(1)\n"
    )
    (tmp_path / "test_subject.py").write_text(
        "from subject import guard\n\ndef test_guard() -> None:\n    guard(1)\n"
    )
    report = _run_toy(tmp_path, "subject", MutationOptions(repo_root=tmp_path))
    assert report.killed >= 1


def test_model3_in_process_isolation_clears_lru_cache_and_keeps_session_fixture(
    tmp_path: Path,
) -> None:
    """Model 3: @lru_cache is unwrapped & cleared per mutant; session fixture runs once."""
    (tmp_path / "subject.py").write_text(
        "from functools import lru_cache\n\n"
        "@lru_cache(maxsize=None)\n"
        "def cached_add(a: int, b: int) -> int:\n"
        "    return a + b\n"
    )
    (tmp_path / "conftest.py").write_text(
        "from pathlib import Path\n"
        "import pytest\n\n"
        "@pytest.fixture(scope='session')\n"
        "def db_session() -> int:\n"
        f"    p = Path({str(tmp_path / 'builds.txt')!r})\n"
        "    n = int(p.read_text()) + 1 if p.exists() else 1\n"
        "    p.write_text(str(n))\n"
        "    return n\n"
    )
    (tmp_path / "test_subject.py").write_text(
        "from subject import cached_add\n\n"
        "def test_one(db_session: int) -> None:\n"
        "    assert db_session == 1\n"
        "    assert cached_add(2, 3) == 5\n\n"
        "def test_two(db_session: int) -> None:\n"
        "    assert db_session == 1\n"
        "    assert cached_add(2, 3) == 5\n"
    )
    report = _run_toy(tmp_path, "subject", MutationOptions(repo_root=tmp_path))
    assert report.killed >= 1
    assert report.survived == 0
    assert int((tmp_path / "builds.txt").read_text()) == 1


def test_model5_and_6_timeout_kills_infinite_loop_and_emits_jsonl(tmp_path: Path) -> None:
    """Models 5 & 6: Infinite-loop mutant is killed by timeout; JSONL telemetry is emitted."""
    (tmp_path / "subject.py").write_text(
        "def countdown(n: int) -> int:\n    while n > 0:\n        n = n - 1\n    return n\n"
    )
    (tmp_path / "test_subject.py").write_text(
        "from subject import countdown\n\n"
        "def test_countdown() -> None:\n"
        "    assert countdown(3) == 0\n"
    )
    telemetry = tmp_path / "runs.jsonl"
    report = _run_toy(
        tmp_path,
        "subject",
        MutationOptions(repo_root=tmp_path, timeout_s=0.15, telemetry_path=telemetry),
    )
    assert report.killed >= 1
    lines = telemetry.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert {"mutants", "killed", "survived", "unmutatable", "cached", "wall_ms", "p50_ms"}.issubset(
        rec
    )
    for ref_key in ("run", "tree", "engine"):
        ref = rec[ref_key]
        assert set(ref) == {"id", "sha", "at"}
        assert ref["sha"].startswith("sha256:")
        assert ref["at"].endswith("Z")


def test_kill_matrix_records_operator_class_and_all_killers(tmp_path: Path) -> None:
    """--kill-matrix runs all covering tests (no fail-fast) and emits operator class."""
    (tmp_path / "subject.py").write_text(
        'def greet(a: int, b: int) -> str:\n    """Return greeting."""\n    return f"hi {a + b}"\n'
    )
    (tmp_path / "test_subject.py").write_text(
        "from subject import greet\n\n"
        "def test_g1() -> None:\n"
        '    assert greet(1, 2) == "hi 3"\n\n'
        "def test_g2() -> None:\n"
        '    assert greet(2, 3) == "hi 5"\n'
    )
    matrix_path = tmp_path / "matrix.jsonl"
    _run_toy(
        tmp_path,
        "subject",
        MutationOptions(repo_root=tmp_path, kill_matrix_path=matrix_path),
    )
    rows = [json.loads(line) for line in matrix_path.read_text(encoding="utf-8").splitlines()]
    classes = {r["class"] for r in rows}
    assert {"arithmetic", "string"}.issubset(classes)
    assert "docstring" not in classes
    arith = [r for r in rows if r["class"] == "arithmetic"]
    assert arith and len(arith[0]["killing_tests"]) == 2
