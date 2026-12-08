"""Tests for survivor workflow: reasoned pragmas, diff rendering, and D-094 survivor JSONL."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from tau.app.mutation import run_mutation_suite
from tau.contracts.mutation import MutationOptions
from tau.domain.mutation import (
    generate_mutant_specs,
    parse_no_mutate_pragmas,
    render_mutant_diff,
)


def test_reasoned_pragma_skips_line_and_bare_pragma_fails() -> None:
    good_src = (
        "def f(a: int, b: int) -> int:\n"
        "    return a + b  # pragma: no mutate - equivalent under caller invariant\n"
    )
    valid, bare = parse_no_mutate_pragmas(good_src)
    assert valid == {2: "equivalent under caller invariant"}
    assert bare == []
    assert generate_mutant_specs(good_src, "m", "m.py") == []

    bare_src = "def f(a: int, b: int) -> int:\n    return a + b  # pragma: no mutate\n"
    valid_b, bare_b = parse_no_mutate_pragmas(bare_src)
    assert valid_b == {}
    assert bare_b == [2]
    with pytest.raises(ValueError, match="Bare '# pragma: no mutate'"):
        generate_mutant_specs(bare_src, "m", "m.py")


def test_render_mutant_diff_shows_unified_diff() -> None:
    src = "def add(a: int, b: int) -> int:\n    return a + b\n"
    specs = generate_mutant_specs(src, "m", "m.py")
    diff = render_mutant_diff(src, specs[0])
    assert "-    return a + b" in diff
    assert "+    return a - b" in diff


def test_survivors_jsonl_emits_d094_references(tmp_path: Path) -> None:
    (tmp_path / "subject.py").write_text(
        "def clamp(x: int, limit: int) -> int:\n"
        "    if x <= limit:\n"
        "        return x\n"
        "    return limit\n",
        encoding="utf-8",
    )
    (tmp_path / "test_subject.py").write_text(
        "from subject import clamp\n\ndef test_clamp() -> None:\n    assert clamp(1, 10) == 1\n",
        encoding="utf-8",
    )
    surv_out = tmp_path / "survivors.jsonl"
    sys.path.insert(0, str(tmp_path))
    try:
        report = run_mutation_suite(
            test_path=tmp_path / "test_subject.py",
            target_dir=tmp_path,
            module_prefix="subject",
            options=MutationOptions(repo_root=tmp_path, survivors_out_path=surv_out),
        )
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("subject", None)
        sys.modules.pop("test_subject", None)

    assert report.survived >= 1
    rows = [json.loads(line) for line in surv_out.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == report.survived
    row = rows[0]
    for key in ("survivor", "tree", "engine"):
        assert set(row[key]) == {"id", "sha", "at"}
        assert row[key]["sha"].startswith("sha256:")
    assert row["module"] == "subject"
    assert row["function"] == "clamp"
    assert row["diff"]


def test_check_pragmas_and_show_recorded_killed_and_survived(tmp_path: Path) -> None:
    from tau.app.mutation import check_pragmas, show_recorded_mutant

    (tmp_path / "bad.py").write_text("x = 1  # pragma: no mutate\n", encoding="utf-8")
    errs = check_pragmas(tmp_path)
    assert len(errs) == 1 and "bad.py:1" in errs[0]

    (tmp_path / "bad.py").unlink()
    (tmp_path / "subject.py").write_text(
        "def f(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8"
    )
    (tmp_path / "test_subject.py").write_text(
        "from subject import f\n\ndef test_f() -> None:\n    assert f(2, 3) == 5\n",
        encoding="utf-8",
    )
    cache_path = tmp_path / "mut-cache.json"
    sys.path.insert(0, str(tmp_path))
    try:
        run_mutation_suite(
            test_path=tmp_path / "test_subject.py",
            target_dir=tmp_path,
            module_prefix="subject",
            options=MutationOptions(cache_path=cache_path, repo_root=tmp_path),
        )
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("subject", None)
        sys.modules.pop("test_subject", None)

    rec = show_recorded_mutant(tmp_path / "mut-last-run.json", "subject:2")
    assert rec is not None
    assert rec["status"] == "killed"
    assert len(rec["killing_tests"]) == 1
    assert "-    return a + b" in rec["diff"]


def test_mut_show_cli_marks_unexecuted_covering_tests_not_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from tau.entrypoints import cli

    (tmp_path / "subject.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8"
    )
    (tmp_path / "test_subject.py").write_text(
        "from subject import add\n\n"
        "def test_first_kills() -> None:\n"
        "    assert add(2, 3) == 5\n\n"
        "def test_second_unrun() -> None:\n"
        "    assert add(1, 1) == 2\n",
        encoding="utf-8",
    )
    cache_path = tmp_path / "mut-cache.json"
    sys.path.insert(0, str(tmp_path))
    try:
        run_mutation_suite(
            test_path=tmp_path / "test_subject.py",
            target_dir=tmp_path,
            module_prefix="subject",
            options=MutationOptions(cache_path=cache_path, repo_root=tmp_path),
        )
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("subject", None)
        sys.modules.pop("test_subject", None)

    monkeypatch.setattr("tau.app.repo.find_root", lambda: tmp_path)
    with pytest.raises(SystemExit) as exc:
        cli.main(["mut", "show", "subject:2", "--cache", str(cache_path)])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "FAILED (killed)" in out
    assert "NOT RUN" in out
    assert "PASSED" not in out
