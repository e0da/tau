"""docs check: GLOSSARY.md is the registry's rendering, no tracked file uses a retired word, and
every governed directory exists."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from tau.adapters.vocabulary import load_glossary
from tau.app import docs
from tau.domain.docs import KIND_BY_DIR, render_index
from tau.domain.glossary import Entry, Forbidden, Glossary, Group, forbidden, lint, render_glossary
from tau.domain.vocabulary import Resource
from tau.entrypoints.cli import cli_command_summary, main

REPO_ROOT = Path(__file__).resolve().parents[2]

SMALL = Glossary(
    primitives=(Entry("log", "An append-only sequence.", ("Kreps",)),),
    groups=(
        Group(
            "Architecture", "Use only the layers you need.", (Entry("domain/", "Pure logic.", ()),)
        ),
        Group(
            "Runtime",
            None,
            (
                Entry(
                    "Package kind",
                    "A package's shape.",
                    (),
                    hidden_labels=("blueprint",),
                    never=(Forbidden(r"\b(shape|form) tiers?\b", "package kind"),),
                ),
            ),
        ),
    ),
    resources=(Resource("bus", plural="buses"), Resource("message", parent="bus")),
    verbs=(("get", "standard", "Fetch one."),),
    events=(("created", "A resource was made."),),
    initialisms=(("CI", "continuous integration"),),
)


def test_render_lays_out_the_registry_in_reader_order() -> None:
    text = render_glossary(SMALL)

    headings = [line for line in text.splitlines() if line.startswith("#")]
    assert headings == [
        "# Glossary",
        "## Primitives",
        "## Architecture",
        "## Runtime",
        "## Resources",
        "## Verbs",
        "## Event words",
        "## Initialisms",
        "## Retired words",
    ]
    assert "| **log** | An append-only sequence. | Kreps |" in text
    assert "## Architecture\n\nUse only the layers you need.\n\n| Term | Meaning |" in text
    assert "| **`domain/`** | Pure logic. |" in text
    assert "| `bus` | — | `buses` |" in text
    assert "| `message` | `bus` | `messages` |" in text
    assert "| `get` | Standard | Fetch one. |" in text
    assert "| blueprint | Package kind |" in text
    assert r"| `\b(shape\|form) tiers?\b` | package kind |" in text
    assert text.startswith("<!-- Rendered from schemas/vocabulary.cue")
    assert text.endswith("|\n") and not text.endswith("\n\n")


def test_a_retired_pattern_holding_backticks_renders_as_one_code_span() -> None:
    entry = Entry("gadget/", "Gadgets.", (), never=(Forbidden("`widget`", "`gadget`"),))
    text = render_glossary(Glossary((), (Group("Architecture", None, (entry,)),), (), (), (), ()))

    assert "| `` `widget` `` | `gadget` |" in text


@pytest.fixture
def glossary_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_local_env = subprocess.check_output(["git", "rev-parse", "--local-env-vars"], text=True)
    for name in git_local_env.splitlines():
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "mise.toml").touch()
    (tmp_path / "schemas").symlink_to(REPO_ROOT / "schemas", target_is_directory=True)
    for directory in KIND_BY_DIR:
        (tmp_path / "docs" / directory).mkdir(parents=True)
    (tmp_path / "docs" / "INDEX.md").write_text(render_index([]), encoding="utf-8")
    shutil.copy(REPO_ROOT / "GLOSSARY.md", tmp_path)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    return tmp_path


STALE = "GLOSSARY.md is missing or stale. Run `mise run docs:glossary`."


def test_docs_check_fails_on_a_stale_or_missing_glossary(glossary_repo: Path) -> None:
    root = glossary_repo
    assert docs.check(root).ok

    glossary = root / "GLOSSARY.md"
    glossary.write_text(glossary.read_text(encoding="utf-8") + "\nHand edit.\n", encoding="utf-8")
    stale = docs.check(root)
    assert (stale.ok, stale.glossary_errors, stale.stale) == (False, (STALE,), False)

    glossary.unlink()
    assert docs.check(root).glossary_errors == (STALE,)


def test_glossary_render_writes_what_docs_check_expects(
    glossary_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = glossary_repo
    shutil.copy(REPO_ROOT / "README.md", root)
    assert docs.render(root, cli_commands=cli_command_summary()).ok
    (root / "GLOSSARY.md").write_text("stale\n", encoding="utf-8")
    monkeypatch.chdir(root)

    with pytest.raises(SystemExit) as rendered:
        main(["docs", "glossary", "render"])
    assert rendered.value.code == 0
    assert capsys.readouterr().out == "wrote GLOSSARY.md\n"

    with pytest.raises(SystemExit) as checked:
        main(["docs", "check"])
    assert checked.value.code == 0


def test_docs_check_fails_when_a_governed_directory_is_missing(glossary_repo: Path) -> None:
    root = glossary_repo
    (root / "docs" / "adrs").rmdir()

    assert "docs/adrs/ is missing" in docs.check(root).errors


def test_lint_names_each_retired_word_outside_a_blockquote() -> None:
    text = (
        "A blueprint.\n> A quoted blueprint.\n  > Quoted, indented.\nOne shape tier.\nBlueprint.\n"
    )

    assert lint("a.md", text, forbidden(SMALL)) == (
        "a.md:1: 'blueprint' is retired; use Package kind",
        "a.md:4: 'shape tier' is retired; use package kind",
        "a.md:5: 'Blueprint' is retired; use Package kind",
    )


def _a_retired_word() -> tuple[str, str]:
    """A retired word read from the registry, so no source file has to hold one."""
    glossary = load_glossary(REPO_ROOT / "schemas" / "vocabulary.cue")
    return next(
        (term.name, word)
        for group in glossary.groups
        for term in group.terms
        for word in term.hidden_labels
    )


def test_docs_check_fails_on_a_retired_word_in_a_tracked_file(glossary_repo: Path) -> None:
    root = glossary_repo
    readme = root / "README.md"
    text = "A tracked document.\n"
    entry, word = _a_retired_word()
    readme.write_text(f"{text}\nOne more {word}.\n", encoding="utf-8")

    subprocess.run(["git", "-C", str(root), "add", "README.md"], check=True)

    result = docs.check(root)

    line = len(text.splitlines()) + 2
    assert result.glossary_errors == (f"README.md:{line}: {word!r} is retired; use {entry}",)
    assert not result.ok


def _first_retired_label() -> str:
    glossary = load_glossary(REPO_ROOT / "schemas" / "vocabulary.cue")
    entries = (*glossary.primitives, *(t for g in glossary.groups for t in g.terms))
    return next(label for entry in entries for label in entry.hidden_labels)


def _setup_glossary_lint_root(tmp_path: Path) -> Path:
    (tmp_path / "schemas").mkdir(parents=True)
    shutil.copy(REPO_ROOT / "schemas" / "vocabulary.cue", tmp_path / "schemas" / "vocabulary.cue")
    (tmp_path / "README.md").write_text("# Demo\n\nClean overview.\n", encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text("# Agents\n\nClean instructions.\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("# Guide\n\nClean prose.\n", encoding="utf-8")
    (tmp_path / "plan").mkdir()
    (tmp_path / "plan" / "notes.md").write_text("# Plan\n\nClean plan.\n", encoding="utf-8")
    return tmp_path


def test_glossary_lint_cli_clean_pass(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import json

    root = _setup_glossary_lint_root(tmp_path)

    with pytest.raises(SystemExit) as clean:
        main(["docs", "glossary", "lint", "--root", str(root)])
    assert clean.value.code == 0
    assert "passed" in capsys.readouterr().out.lower()

    with pytest.raises(SystemExit) as clean_json:
        main(["docs", "glossary", "lint", "--root", str(root), "--json"])
    assert clean_json.value.code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"ok": True, "files_checked": 4, "hits": [], "errors": []}


def test_glossary_lint_cli_forbidden_term_fails_with_path_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    root = _setup_glossary_lint_root(tmp_path)
    retired = _first_retired_label()
    (root / "docs" / "bad.md").write_text(
        f"# Bad\n\nDo not use {retired} here.\n", encoding="utf-8"
    )

    with pytest.raises(SystemExit) as failed:
        main(["docs", "glossary", "lint", "--root", str(root)])
    assert failed.value.code != 0
    err = capsys.readouterr().err
    assert "docs/bad.md:3:" in err
    assert retired in err

    with pytest.raises(SystemExit) as failed_json:
        main(["docs", "glossary", "lint", "--root", str(root), "--json"])
    assert failed_json.value.code != 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert any("docs/bad.md:3:" in hit for hit in payload["hits"])


def test_glossary_lint_cli_exclude_prefix_and_glob(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _setup_glossary_lint_root(tmp_path)
    (root / "plan" / "sources").mkdir(parents=True)
    retired = _first_retired_label()
    (root / "plan" / "sources" / "legacy.md").write_text(f"Uses {retired}.\n", encoding="utf-8")
    (root / "harness" / "drafts").mkdir(parents=True)
    (root / "harness" / "drafts" / "old.md").write_text(f"Uses {retired}.\n", encoding="utf-8")

    with pytest.raises(SystemExit) as unexcluded:
        main(["docs", "glossary", "lint", "--root", str(root)])
    assert unexcluded.value.code != 0
    capsys.readouterr()

    with pytest.raises(SystemExit) as excluded:
        main(
            [
                "docs",
                "glossary",
                "lint",
                "--root",
                str(root),
                "--exclude",
                "plan/sources",
                "--exclude",
                "harness/drafts/*.md",
            ]
        )
    assert excluded.value.code == 0


def test_glossary_lint_cli_broken_vocabulary_fails_loud(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _setup_glossary_lint_root(tmp_path)
    (root / "schemas" / "vocabulary.cue").write_text(
        "package broken\nvocabulary: { invalid: [ }\n", encoding="utf-8"
    )

    with pytest.raises(SystemExit) as broken:
        main(["docs", "glossary", "lint", "--root", str(root)])
    assert broken.value.code == 1
    err = capsys.readouterr().err
    assert "cue vet" in err.lower()
