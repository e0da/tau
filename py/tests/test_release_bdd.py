"""Executable pytest-bdd bindings for docs/specs/release-build.feature."""
# pyright: reportUntypedFunctionDecorator=false, reportUnknownMemberType=false

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tau.adapters.release_build import load_pyproject_scripts
from tau.app import release
from tau.testing.fakes.git import Committed, FakeGit

REPO_ROOT = Path(__file__).resolve().parents[2]
scenarios(str(REPO_ROOT / "docs" / "specs" / "release-build.feature"))


@pytest.fixture
def release_ctx(tmp_path: Path) -> dict[str, object]:
    return {
        "out_dir": tmp_path / "dist",
        "notes_out": tmp_path / "release-notes.md",
        "formula_path": None,
        "error": None,
    }


@given(parsers.parse('the flat py/tau repository exposes "{cli_name}" in pyproject scripts'))
def _repo_exposes_script(cli_name: str) -> None:
    _, scripts = load_pyproject_scripts(REPO_ROOT)
    assert cli_name in scripts


@when(parsers.parse('I build a release for tag "{tag}"'))
def _build_release(
    release_ctx: dict[str, object],
    tag: str,
    built_chatgpt_release: tuple[Path, Path, Path, int],
) -> None:
    if tag == "chatgpt-export/v0.1.0":
        out_dir, notes_out, formula_path, _ = built_chatgpt_release
        release_ctx["out_dir"] = out_dir
        release_ctx["notes_out"] = notes_out
        release_ctx["formula_path"] = formula_path
        return
    out_dir = release_ctx["out_dir"]
    notes_out = release_ctx["notes_out"]
    assert isinstance(out_dir, Path) and isinstance(notes_out, Path)
    formula_path, _ = release.build(
        REPO_ROOT,
        tag=tag,
        out_dir=out_dir,
        notes_out=notes_out,
        repo="e0da/tau",
        git=FakeGit((Committed("build: start"),)),
    )
    release_ctx["formula_path"] = formula_path


@when(parsers.parse('I attempt to build a release for tag "{tag}"'))
def _attempt_build_release(release_ctx: dict[str, object], tag: str) -> None:
    out_dir = release_ctx["out_dir"]
    notes_out = release_ctx["notes_out"]
    assert isinstance(out_dir, Path) and isinstance(notes_out, Path)
    try:
        release.build(
            REPO_ROOT,
            tag=tag,
            out_dir=out_dir,
            notes_out=notes_out,
            repo="e0da/tau",
            git=FakeGit((Committed("build: start"),)),
        )
    except ValueError as err:
        release_ctx["error"] = str(err)


@then(parsers.parse('the output directory contains a wheel, an sdist tarball, and "{rb_name}"'))
def _check_artifacts(release_ctx: dict[str, object], rb_name: str) -> None:
    out_dir = release_ctx["out_dir"]
    assert isinstance(out_dir, Path)
    assert list(out_dir.glob("*.whl"))
    assert list(out_dir.glob("*.tar.gz"))
    assert (out_dir / rb_name).is_file()


@then(parsers.parse('the Homebrew formula pins the exact sdist SHA-256 and tests "{cli_name}"'))
def _check_formula(release_ctx: dict[str, object], cli_name: str) -> None:
    out_dir = release_ctx["out_dir"]
    formula_path = release_ctx["formula_path"]
    assert isinstance(out_dir, Path) and isinstance(formula_path, Path)
    sdist = sorted(out_dir.glob("*.tar.gz"))[0]
    expected_sha = hashlib.sha256(sdist.read_bytes()).hexdigest()
    rb_text = formula_path.read_text(encoding="utf-8")
    assert f'sha256 "{expected_sha}"' in rb_text
    assert f'shell_output("#{{bin}}/{cli_name} --version")' in rb_text


@then(parsers.parse('the release notes header matches "{header}"'))
def _check_notes(release_ctx: dict[str, object], header: str) -> None:
    notes_out = release_ctx["notes_out"]
    assert isinstance(notes_out, Path)
    assert header in notes_out.read_text(encoding="utf-8")


@then("the build fails with an unknown CLI target error")
def _check_unknown_cli_error(release_ctx: dict[str, object]) -> None:
    err = release_ctx["error"]
    assert isinstance(err, str) and "Unknown CLI target" in err


@then("the build fails with an invalid release tag error")
def _check_invalid_tag_error(release_ctx: dict[str, object]) -> None:
    err = release_ctx["error"]
    assert isinstance(err, str) and "Invalid release tag" in err


@then("no artifacts are created in the output directory")
def _check_no_artifacts(release_ctx: dict[str, object]) -> None:
    out_dir = release_ctx["out_dir"]
    assert isinstance(out_dir, Path)
    assert not out_dir.exists()
