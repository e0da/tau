"""Tests for bare GFM issue/PR reference lint in PR and issue bodies (#740)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tau.app.issue import create as create_issue
from tau.contracts.forge import (
    Forge,
    IssueLabel,
    IssueLabelUpdate,
    IssueListPage,
    IssueSnapshot,
)
from tau.domain.issue import issue_body_errors
from tau.domain.pr_gate import gfm_reference_errors, pr_body_errors
from tau.entrypoints.cli import main

_VALID_STORY = (
    "As a **maintainer**, I can **enforce bare GFM issue and PR references**, "
    "so that **GitHub autolinks and cross-reference timelines always work**."
)


def _pr_body(
    verification: str,
    *,
    defenses: str = "- Pure domain lint.",
    principles: str = "- Determinism.",
) -> str:
    return (
        f"{_VALID_STORY}\n\n"
        f"## Verification\n{verification}\n\n"
        f"## Defenses\n{defenses}\n\n"
        f"## Principles Cited\n{principles}\n"
    )


class _StubForge(Forge):
    def __init__(self, catalog: tuple[str, ...] = ("miss",)) -> None:
        self.catalog = tuple(IssueLabel(name, "ffffff", name) for name in catalog)
        self.created = 0
        self.listed_labels = 0
        self.issue = IssueSnapshot(740, "https://github.com/example/repo/issues/740", "", ())

    def list_issue_labels(self, repository: str) -> tuple[IssueLabel, ...]:
        self.listed_labels += 1
        return self.catalog

    def create_issue(self, repository: str, title: str, body: str, label: str) -> IssueSnapshot:
        self.created += 1
        self.issue = IssueSnapshot(self.issue.number, self.issue.url, body, (label,))
        return self.issue

    def create_issue_label(self, repository: str, label: IssueLabel) -> None:
        raise NotImplementedError

    def update_issue_label(self, repository: str, change: IssueLabelUpdate) -> None:
        raise NotImplementedError

    def list_issues(
        self, repository: str, *, state: str = "all", limit: int = 100
    ) -> IssueListPage:
        raise NotImplementedError


@pytest.mark.parametrize(
    "text",
    [
        "Related to `#123`.",
        "See `#404`, `#417`, and `#490`.",
        "Cross-repo reference `owner/repo#123` in prose.",
        "Depends on `example/tau-core#99`.",
        "Multi-backtick span `` #123 `` in prose.",
        "Nested backtick span `` `#123` `` in prose.",
        "Fixes the anti-pattern from `#123`.",
        "Do not link against libssl (see `#123`).",
        "Never wrap errors twice (`#123`).",
        "Use automated sync instead of manual steps (`#123`).",
    ],
)
def test_gfm_reference_errors_flags_backticked_refs(text: str) -> None:
    errors = gfm_reference_errors(text)
    assert len(errors) == 1
    assert "Backticked issue/PR references break GitHub autolinking" in errors[0]


@pytest.mark.parametrize(
    "text",
    [
        "See [#123](https://github.com/owner/repo/issues/123) for context.",
        "Follow-up to [#456](https://github.com/owner/repo/pull/456).",
        "Tracks [owner/repo#123](https://github.com/owner/repo/issues/123).",
        "Merged in [owner/repo#789](https://github.com/owner/repo/pull/789).",
        "Backticked link [`#123`](https://github.com/owner/repo/issues/123).",
    ],
)
def test_gfm_reference_errors_flags_redundant_manual_links(text: str) -> None:
    errors = gfm_reference_errors(text)
    assert len(errors) == 1
    assert "Redundant manual Markdown links for issue/PR numbers" in errors[0]


def test_gfm_reference_errors_reports_both_categories() -> None:
    text = "See `#123` and [owner/repo#456](https://github.com/owner/repo/pull/456)."
    errors = gfm_reference_errors(text)
    assert len(errors) == 2
    assert "Backticked" in errors[0]
    assert "Redundant manual Markdown links" in errors[1]


@pytest.mark.parametrize(
    "text",
    [
        "Related to #123 and #456.",
        "Cross-repo reference owner/repo#123 works natively.",
        "```markdown\n`#123` and [#123](https://github.com/owner/repo/issues/123)\n```",
        "~~~markdown\n`owner/repo#123`\n~~~",
        "<!-- `#123` and [#123](https://github.com/owner/repo/issues/123) -->",
        "> Example: `#123` and [#123](https://github.com/owner/repo/issues/123)",
        "Use hex color `#123456` or `color: #123456` or `#ffffff`.",
        "Macro `#define` and symbol `tau#foo` are valid inline code.",
        "See [the design doc](https://github.com/owner/repo/issues/123#issuecomment-999).",
        "See [#123](https://github.com/owner/repo/issues/123#issuecomment-999).",
        "See [the commit](https://github.com/owner/repo/commit/abcdef1234).",
        "See [pr_gate.py](https://github.com/owner/repo/blob/main/py/tau/domain/pr_gate.py).",
        "See [v1.0.0](https://github.com/owner/repo/releases/tag/v1.0.0).",
        "This lint rejects backticked `#123` and manual [#123](https://github.com/owner/repo/issues/123).",
        "Enforce bare GFM references instead of backticked `#123`.",
    ],
)
def test_gfm_reference_errors_true_negatives(text: str) -> None:
    assert gfm_reference_errors(text) == ()


def test_pr_body_errors_flags_bad_gfm_refs_and_accepts_bare_refs() -> None:
    bad_body = _pr_body("- Related to `#123` and [#456](https://github.com/owner/repo/pull/456).")
    errors = pr_body_errors(bad_body)
    assert len(errors) == 2
    assert "Backticked" in errors[0]
    assert "Redundant manual Markdown links" in errors[1]

    good_body = _pr_body("- Related to #123 and owner/repo#456.")
    assert pr_body_errors(good_body) == []


def test_issue_body_errors_and_app_create_enforce_bare_gfm_refs() -> None:
    assert len(issue_body_errors("See `#123`.")) == 1
    assert issue_body_errors("See #123.") == ()

    forge = _StubForge(("miss",))
    with pytest.raises(ValueError, match="Backticked issue/PR references"):
        create_issue("example/repo", "miss", "Title", "Related to `#123`.", forge=forge)
    assert forge.created == 0
    assert forge.listed_labels == 0


def test_cli_pr_check_body_and_body_file_flag_bad_gfm_refs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad_body = _pr_body("- Related to `#123`.")
    with pytest.raises(SystemExit) as exc:
        main(["pr", "check", "--body", bad_body])
    assert exc.value.code == 1
    assert "Backticked issue/PR references" in capsys.readouterr().err

    body_file = tmp_path / "pr_body.md"
    body_file.write_text(bad_body, encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        main(["pr", "check", "--body-file", str(body_file)])
    assert exc.value.code == 1
    assert "Backticked issue/PR references" in capsys.readouterr().err


def test_cli_issue_create_rejects_bad_gfm_refs_and_accepts_bare_refs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    forge = _StubForge(("miss",))
    monkeypatch.setattr("tau.composition.forge", lambda: forge)

    bad_file = tmp_path / "bad_issue.md"
    bad_file.write_text(
        "Follow-up to [#123](https://github.com/owner/repo/issues/123).", encoding="utf-8"
    )
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "issue",
                "create",
                "example/repo",
                "--kind",
                "miss",
                "--title",
                "Enforce bare GFM refs",
                "--body-file",
                str(bad_file),
            ]
        )
    assert exc.value.code == 1
    assert "Redundant manual Markdown links" in capsys.readouterr().err
    assert forge.created == 0

    good_file = tmp_path / "good_issue.md"
    good_file.write_text("Follow-up to #123 and owner/repo#456.", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "issue",
                "create",
                "example/repo",
                "--kind",
                "miss",
                "--title",
                "Enforce bare GFM refs",
                "--body-file",
                str(good_file),
            ]
        )
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == forge.issue.url
    assert forge.created == 1
