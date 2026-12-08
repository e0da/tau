"""Unit tests for tau.adapters.gh_pr merge and ready gates."""

from __future__ import annotations

from tau.adapters.gh_pr import evaluate_pr_merge_payload


def test_evaluate_pr_merge_payload_rejects_empty_or_null_body_and_missing_head() -> None:
    for body in ("   ", None):
        errors = evaluate_pr_merge_payload(
            {"body": body, "headRefOid": "abcdef1234567", "comments": []}
        )
        assert any("PR body is empty" in e for e in errors)
        assert any("no independent Review Receipt" in e for e in errors)

    no_head = evaluate_pr_merge_payload(
        {
            "title": "docs(repo): x",
            "body": "## Summary\nValid\n\n## Receipts\n- green",
            "headRefOid": "",
            "comments": [{"body": "Two-Axis PR Review Receipt: Verdict: PASS"}],
        }
    )
    assert len(no_head) == 1 and "missing headRefOid" in no_head[0]


def test_evaluate_pr_merge_payload_rejects_stale_and_revoked_receipt() -> None:
    valid_body = "## Summary\nReal PR body\n\n## Receipts\n- mise run check green"
    stale = evaluate_pr_merge_payload(
        {
            "title": "docs(repo): x",
            "body": valid_body,
            "headRefOid": "abcdef1234567",
            "comments": [
                {
                    "createdAt": "2026-12-07T01:00:00Z",
                    "body": "Two-Axis PR Review Receipt (0000000): Verdict: PASS",
                }
            ],
        }
    )
    assert len(stale) == 1 and "stale" in stale[0]

    revoked = evaluate_pr_merge_payload(
        {
            "title": "docs(repo): x",
            "body": valid_body,
            "headRefOid": "abcdef1234567",
            "comments": [
                {
                    "createdAt": "2026-12-07T01:00:00Z",
                    "body": "Two-Axis PR Review Receipt (abcdef1234567): Verdict: PASS",
                },
                {
                    "createdAt": "2026-12-07T02:00:00Z",
                    "body": (
                        "Two-Axis PR Review Receipt (abcdef1234567): "
                        "Verdict: FAIL (fix blockers before PASS)"
                    ),
                },
            ],
        }
    )
    assert len(revoked) == 1 and "Verdict: PASS" in revoked[0]


def test_evaluate_pr_merge_payload_accepts_latest_pass_even_if_notes_mention_fail() -> None:
    errors = evaluate_pr_merge_payload(
        {
            "title": "docs(repo): x",
            "body": "## Summary\nReal PR body\n\n## Verification & Red-Green Receipt\n- green",
            "headRefOid": "abcdef1234567",
            "comments": [
                {
                    "createdAt": "2026-12-07T01:00:00Z",
                    "body": "Two-Axis PR Review Receipt (abcdef1234567): Verdict: FAIL",
                },
                {
                    "createdAt": "2026-12-07T02:00:00Z",
                    "body": (
                        "Two-Axis PR Review Receipt (abcdef1234567)\n"
                        "- Note: previously saw FAIL on earlier check; fixed.\n"
                        "- **Verdict:** **PASS**"
                    ),
                },
            ],
        }
    )
    assert errors == []


def test_evaluate_pr_merge_payload_requires_verification_section_and_accepts_h2_receipt() -> None:
    missing_receipt = evaluate_pr_merge_payload(
        {
            "title": "docs(repo): x",
            "body": "## Summary\nMissing verification section",
            "headRefOid": "abcdef1234567",
            "comments": [
                {
                    "createdAt": "2026-12-07T01:00:00Z",
                    "body": "## Review Receipt\n- SHA: abcdef1234567\n- Verdict: PASS",
                }
            ],
        }
    )
    assert any("Verification/Receipts" in err for err in missing_receipt)

    accepted = evaluate_pr_merge_payload(
        {
            "title": "docs(repo): x",
            "body": "## Summary\nComplete PR\n\n## Receipts\n- Red -> Green verified",
            "headRefOid": "abcdef1234567",
            "comments": [
                {
                    "createdAt": "2026-12-07T01:00:00Z",
                    "body": "## Review Receipt\n- SHA: abcdef1234567\n- Verdict: PASS",
                }
            ],
        }
    )
    assert accepted == []


def _passing(title: str) -> dict[str, object]:
    return {
        "title": title,
        "body": "## Summary\nReal PR body\n\n## Verification & Red-Green Receipt\n- green",
        "headRefOid": "abcdef1234567",
        "comments": [
            {
                "createdAt": "2026-12-08T01:00:00Z",
                "body": "## Review Receipt\nabcdef1234567\nVerdict: PASS",
            }
        ],
    }


def test_evaluate_pr_merge_payload_requires_a_conventional_commit_title() -> None:
    """The PR title becomes the squash commit title, so it must be a Conventional Commit."""
    assert evaluate_pr_merge_payload(_passing("docs(models): add model-0007")) == []
    assert evaluate_pr_merge_payload(_passing("feat(tau-core)!: drop the old mail CLI")) == []
    for bad in ("model bus", "Docs: model", "docs(models) missing colon", "feat: " + "x" * 73, ""):
        errors = evaluate_pr_merge_payload(_passing(bad))
        assert any("Conventional Commits" in err for err in errors), bad
