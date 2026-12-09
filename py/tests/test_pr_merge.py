"""Unit tests for tau.adapters.gh_pr merge and ready gates."""

from __future__ import annotations

from tau.domain.pr_gate import evaluate_pr_merge_payload

SHA = "a" * 40


def _receipt(sha: str = SHA, reviewer: str = "gemini", verdict: str = "PASS") -> str:
    return (
        f"## Review Receipt\n- Reviewed SHA: `{sha}`\n- Reviewer: {reviewer}\n- Verdict: {verdict}"
    )


def _passing(title: str = "docs(repo): x") -> dict[str, object]:
    return {
        "title": title,
        "mergeable": "MERGEABLE",
        "body": (
            "## Summary\nReal PR body\n\n"
            "## Verification & Red-Green Receipt\n- green\nAuthor: claude"
        ),
        "headRefOid": SHA,
        "statusCheckRollup": [
            {"name": "Repo Checks", "status": "COMPLETED", "conclusion": "SUCCESS"},
            {"name": "CodeQL", "status": "COMPLETED", "conclusion": "SUCCESS"},
        ],
        "comments": [{"createdAt": "2026-12-08T01:00:00Z", "body": _receipt()}],
    }


def test_evaluate_pr_merge_payload_rejects_empty_or_null_body_and_missing_head() -> None:
    for body in ("   ", None):
        errors = evaluate_pr_merge_payload(
            {"body": body, "mergeable": "MERGEABLE", "headRefOid": SHA, "comments": []}
        )
        assert any("PR body is empty" in e for e in errors)
        assert any("no independent Review Receipt" in e for e in errors)

    no_head = evaluate_pr_merge_payload(
        {
            "title": "docs(repo): x",
            "mergeable": "MERGEABLE",
            "body": "## Summary\nValid\n\n## Receipts\n- green",
            "headRefOid": "",
            "comments": [{"body": _receipt()}],
        }
    )
    assert len(no_head) == 1 and "missing headRefOid" in no_head[0]


def test_evaluate_pr_merge_payload_rejects_stale_and_revoked_receipt() -> None:
    stale = _passing()
    stale["comments"] = [{"createdAt": "2026-12-07T01:00:00Z", "body": _receipt(sha="0" * 40)}]
    errors_stale = evaluate_pr_merge_payload(stale)
    assert len(errors_stale) == 1 and "stale" in errors_stale[0]

    revoked = _passing()
    revoked["comments"] = [
        {"createdAt": "2026-12-07T01:00:00Z", "body": _receipt(verdict="PASS")},
        {"createdAt": "2026-12-07T02:00:00Z", "body": _receipt(verdict="FAIL")},
    ]
    errors_revoked = evaluate_pr_merge_payload(revoked)
    assert len(errors_revoked) == 1 and "Verdict: PASS" in errors_revoked[0]


def test_evaluate_pr_merge_payload_accepts_latest_pass_even_if_notes_mention_fail() -> None:
    payload = _passing()
    payload["comments"] = [
        {"createdAt": "2026-12-07T01:00:00Z", "body": _receipt(verdict="FAIL")},
        {
            "createdAt": "2026-12-07T02:00:00Z",
            "body": (
                f"## Review Receipt\n- Reviewed SHA: `{SHA}`\n- Reviewer: gemini\n"
                "- Note: previously saw FAIL; fixed.\n- **Verdict:** **PASS**"
            ),
        },
    ]
    assert evaluate_pr_merge_payload(payload) == []


def test_evaluate_pr_merge_payload_requires_all_checks_completed_and_green() -> None:
    # Exact rollup shape from d697e8a: Analyze (python) IN_PROGRESS while CodeQL is SUCCESS.
    in_progress = _passing()
    in_progress["statusCheckRollup"] = [
        {"name": "Repo Checks", "status": "COMPLETED", "conclusion": "SUCCESS"},
        {"name": "Analyze (actions)", "status": "COMPLETED", "conclusion": "SUCCESS"},
        {"name": "Analyze (python)", "status": "IN_PROGRESS", "conclusion": ""},
        {"name": "CodeQL", "status": "COMPLETED", "conclusion": "SUCCESS"},
    ]
    errs = evaluate_pr_merge_payload(in_progress)
    assert any("Analyze (python)" in e for e in errs)

    empty = _passing()
    empty["statusCheckRollup"] = []
    assert any("no CI checks" in e for e in evaluate_pr_merge_payload(empty))

    failed = _passing()
    failed["statusCheckRollup"] = [
        {"name": "Repo Checks", "status": "COMPLETED", "conclusion": "FAILURE"},
        {"name": "CodeQL", "status": "COMPLETED", "conclusion": "SUCCESS"},
    ]
    assert any("Repo Checks" in e for e in evaluate_pr_merge_payload(failed))

    neutral_ok = _passing()
    neutral_ok["statusCheckRollup"] = [
        {"name": "Repo Checks", "status": "COMPLETED", "conclusion": "SUCCESS"},
        {"name": "Optional", "status": "COMPLETED", "conclusion": "SKIPPED"},
    ]
    assert evaluate_pr_merge_payload(neutral_ok) == []


def test_evaluate_pr_merge_payload_requires_verification_section_and_accepts_h2_receipt() -> None:
    missing = _passing()
    missing["body"] = "## Summary\nMissing verification section"
    assert any("Verification/Receipts" in err for err in evaluate_pr_merge_payload(missing))
    assert evaluate_pr_merge_payload(_passing()) == []


def test_evaluate_pr_merge_payload_requires_a_conventional_commit_title() -> None:
    """The PR title becomes the squash commit title, so it must be a Conventional Commit."""
    assert evaluate_pr_merge_payload(_passing("docs(models): add model-0007")) == []
    assert evaluate_pr_merge_payload(_passing("feat(tau-core)!: drop the old mail CLI")) == []
    for bad in ("model bus", "Docs: model", "docs(models) missing colon", "feat: " + "x" * 73, ""):
        errors = evaluate_pr_merge_payload(_passing(bad))
        assert any("Conventional Commits" in err for err in errors), bad
