"""Tests for repeat-run count evidence lint in PR bodies and flake records (#721)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tau.domain.pr_gate import (
    FLAKE_FIX_PROOF_TEMPLATE,
    pr_body_errors,
    repeat_run_evidence_errors,
)
from tau.entrypoints.cli import main

_VALID_STORY = (
    "As a **maintainer**, I can **reject probabilistic repeat-run claims**, "
    "so that **flake fixes include deterministic interleaving proofs**."
)


def _body(
    verification: str, *, defenses: str = "- Pure domain lint.", principles: str = "- Determinism."
) -> str:
    return (
        f"{_VALID_STORY}\n\n"
        f"## Verification\n{verification}\n\n"
        f"## Defenses\n{defenses}\n\n"
        f"## Principles Cited\n{principles}\n"
    )


@pytest.mark.parametrize(
    "claim",
    [
        "Verified fix: passed 10/10 times locally.",
        "Flake is gone: 5/5 consecutive runs passed.",
        "Ran 20 times without failing on CI.",
        "10x repeat of the test suite stayed green.",
        "Stress loop passed overnight.",
        "100 iterations green after the patch.",
        "Ran `pytest --repeat-each=16 tests/test_race.py`.",
        "Executed `pytest --count 25 tests/test_race.py`.",
        "Verified with `go test -count=50 ./...`.",
        "Confirmed with x5 runs on the worker.",
        "Ran x10 locally with zero flakes.",
        "15/15 runs green in the verification loop.",
        "All runs green after adding the lock.",
        "Saw 5 consecutive passes on the worker.",
        "Ran 20x without flaking.",
        "Got 10 consecutive green runs after the patch.",
        "Ran the test suite 10 times, all green.",
        # Bypass attempts using words like never / avoid / fix / flag
        "Passed 10/10 times, never flaked.",
        "Added lock to avoid race; passed 10/10 times.",
    ],
)
def test_repeat_run_evidence_true_positives(claim: str) -> None:
    errors = repeat_run_evidence_errors(claim)
    assert len(errors) == 1
    assert "Repeat-run count evidence is not valid flake-fix proof" in errors[0]
    assert FLAKE_FIX_PROOF_TEMPLATE in errors[0]


@pytest.mark.parametrize(
    "text",
    [
        "Ran `pytest -q`: 142 passed in 1.2s.",
        "15/15 CI checks green on head commit.",
        "12/12 checks passed before merge.",
        "Passed 5/5 unit tests.",
        "12/12 passed in CI.",
        "All 5/5 green on CI.",
        "Pagination supports --count 20 for page size.",
        "Retry helper caps backoff at 3 attempts before failing.",
        "Deterministic test forces the interleaving red -> green and runs once.",
        "```bash\npytest --repeat-each=16 tests/test_race.py\n# passed 10/10 times\n```",
        "> Example anti-pattern: passed 10/10 times or 5/5 consecutive runs",
        "<!-- passed 10/10 times -->",
        "This lint forbids repeat-run count evidence such as 10/10 times or --repeat-each=16.",
        "Do not cite 5/5 consecutive runs as proof; use a red-green test instead of 10x repeat.",
        "Detects repeat-run count evidence like `stress loop passed` and `100 iterations green`.",
    ],
)
def test_repeat_run_evidence_true_negatives(text: str) -> None:
    assert repeat_run_evidence_errors(text) == []


def test_pr_body_errors_flags_repeat_run_in_verification() -> None:
    body = _body("- Confirmed flake fix: passed 10/10 times with `--repeat-each=10`.")
    errors = pr_body_errors(body)
    assert len(errors) == 1
    assert "Repeat-run count evidence" in errors[0]


def test_pr_body_errors_accepts_deterministic_proof() -> None:
    body = _body(
        "- Classified race: lockless read-modify-write in `queue.py`.\n"
        "- Forced interleaving: red before fix, green after fix (ran once, 142 passed).\n"
        "- 15/15 CI checks green."
    )
    assert pr_body_errors(body) == []


def test_cli_pr_check_body_and_body_file_flag_repeat_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad_body = _body("- Ran 20 times without failing.")
    with pytest.raises(SystemExit) as exc:
        main(["pr", "check", "--body", bad_body])
    assert exc.value.code == 1
    assert "Repeat-run count evidence" in capsys.readouterr().err

    body_file = tmp_path / "pr_body.md"
    body_file.write_text(bad_body, encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        main(["pr", "check", "--body-file", str(body_file)])
    assert exc.value.code == 1
    assert "Repeat-run count evidence" in capsys.readouterr().err

    good_body = _body("- Deterministic barrier test: red before fix, green after fix (142 passed).")
    body_file.write_text(good_body, encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        main(["pr", "check", "--body-file", str(body_file)])
    assert exc.value.code == 0
