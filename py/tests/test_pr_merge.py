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
            "body": "## Summary\nValid",
            "headRefOid": "",
            "comments": [{"body": "Two-Axis PR Review Receipt: Verdict: PASS"}],
        }
    )
    assert len(no_head) == 1 and "missing headRefOid" in no_head[0]


def test_evaluate_pr_merge_payload_rejects_stale_and_revoked_receipt() -> None:
    stale = evaluate_pr_merge_payload(
        {
            "body": "## Summary\nReal PR body",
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
            "body": "## Summary\nReal PR body",
            "headRefOid": "abcdef1234567",
            "comments": [
                {
                    "createdAt": "2026-12-07T01:00:00Z",
                    "body": "Two-Axis PR Review Receipt (abcdef1): Verdict: PASS",
                },
                {
                    "createdAt": "2026-12-07T02:00:00Z",
                    "body": (
                        "Two-Axis PR Review Receipt (abcdef1): "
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
            "body": "## Summary\nReal PR body",
            "headRefOid": "abcdef1234567",
            "comments": [
                {
                    "createdAt": "2026-12-07T01:00:00Z",
                    "body": "Two-Axis PR Review Receipt (abcdef1): Verdict: FAIL",
                },
                {
                    "createdAt": "2026-12-07T02:00:00Z",
                    "body": (
                        "Two-Axis PR Review Receipt (abcdef1)\n"
                        "- Note: previously saw FAIL on earlier check; fixed.\n"
                        "- **Verdict:** **PASS**"
                    ),
                },
            ],
        }
    )
    assert errors == []
