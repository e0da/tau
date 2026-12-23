"""Tests for ISO 24495-1 plain-language guide and `## Related` list hygiene (#741)."""

from __future__ import annotations

from pathlib import Path

from tau.domain.pr_gate import pr_body_errors, related_section_errors

REPO_ROOT = Path(__file__).resolve().parents[2]
GUIDE_PATH = REPO_ROOT / "docs" / "guides" / "plain-language.md"
INDEX_PATH = REPO_ROOT / "docs" / "INDEX.md"


def test_plain_language_guide_exists_and_is_indexed() -> None:
    content = GUIDE_PATH.read_text(encoding="utf-8")
    assert "id: guide-plain-language" in content
    assert "kind: guide" in content
    assert "status: active" in content
    for principle in ("Relevant", "Findable", "Understandable", "Usable"):
        assert principle in content
    assert "bare `#N`" in content
    assert "owner/repo#N" in content
    assert "[#123](" not in content
    index_content = INDEX_PATH.read_text(encoding="utf-8")
    assert "guide-plain-language" in index_content


def test_related_section_flags_comma_packed_issue_refs() -> None:
    body = """## Summary
Short summary.

## Related
- #404, #417, #490
- e0da/tau#10, e0da/tau#20
1. #501, #502
"""
    errors = related_section_errors(body)
    assert len(errors) == 3
    assert "#404, #417, #490" in errors[0]
    assert "e0da/tau#10, e0da/tau#20" in errors[1]
    assert "#501, #502" in errors[2]


def test_related_section_allows_one_ref_per_bullet_and_ignores_urls() -> None:
    body = """## Related
- #404
- #417
- e0da/tau#490
1. #741 see https://example.com/page?#123
"""
    assert related_section_errors(body) == ()


def test_related_section_ignores_other_sections_fences_and_comments() -> None:
    body = """## Summary
- Discussed in #404, #417, #490

## Related
<!-- - #1, #2 -->
```markdown
- #10, #20
```
- #741
"""
    assert related_section_errors(body) == ()


def test_pr_body_errors_wires_related_section_hygiene() -> None:
    base = (
        "As a **maintainer**, I can **enforce plain-language hygiene**, "
        "so that **PRs stay scannable**.\n\n"
        "## Verification\n- ran pytest\n\n"
        "## Defenses\n- unit tests\n\n"
        "## Principles Cited\n- ISO 24495-1\n\n"
    )
    bad = base + "## Related\n- #740, #741\n"
    good = base + "## Related\n- #740\n- #741\n"

    bad_errors = pr_body_errors(bad)
    assert any("packs multiple issue references" in err for err in bad_errors)
    assert pr_body_errors(good) == []
