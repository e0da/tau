"""Resource-oriented guarded PR actions (`pr.merge`, `pr.ready`)."""

from __future__ import annotations

from tau.adapters.gh_pr import merge_stack_guarded, ready_pr_guarded


def merge(pr_number: int) -> int:
    """Verify a PASS receipt (independence enforced by signed receipts, PR 91), then merge stack."""
    return merge_stack_guarded(pr_number)


def ready(pr_number: int) -> int:
    """Verify PR body, fresh PASS Review Receipt, and green CI, then mark Ready."""
    return ready_pr_guarded(pr_number)
