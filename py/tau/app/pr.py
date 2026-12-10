"""Resource-oriented PR actions (`pr.ready`, `pr.merge`) over GitHub's own verdicts."""

from __future__ import annotations

import json
import sys

from tau.adapters.gh_pr import SubprocessGh
from tau.contracts.pr import GhPort
from tau.domain.pr_gate import evaluate_pr


def _report(pr_number: int, errors: list[str]) -> None:
    for err in errors:
        print(f"ERROR: PR #{pr_number}: {err}", file=sys.stderr)


def ready_pr_guarded(pr_number: int, *, gh: GhPort | None = None) -> int:
    """Mark a PR ready once it has a current approval and green checks at its head."""
    port = gh or SubprocessGh()
    errors = evaluate_pr(port.view_pr(pr_number), allow_draft=True)
    if errors:
        _report(pr_number, errors)
        return 1
    return port.mark_ready(pr_number)


def merge_stack_guarded(pr_number: int, *, gh: GhPort | None = None) -> int:
    """Check every layer of the stack, then squash-merge each from the bottom, pinned to its head.

    GitHub re-checks the ruleset at each merge, and `--match-head-commit` refuses a moved head.
    """
    port = gh or SubprocessGh()
    try:
        prs = port.stack_prs(pr_number)
    except (RuntimeError, json.JSONDecodeError) as err:
        _report(pr_number, [f"stack lookup failed ({err}); refusing merge."])
        return 1
    pinned: list[tuple[int, str]] = []
    failed = False
    for num in prs:
        payload = port.view_pr(num)
        errors = evaluate_pr(payload, allow_draft=False)
        _report(num, errors)
        failed = failed or bool(errors)
        pinned.append((num, str(payload.get("headRefOid") or "")))
    if failed:
        return 1
    merged: list[int] = []
    for num, head_sha in pinned:
        rc = port.merge_pr(num, head_sha=head_sha)
        if rc != 0:
            remaining = [n for n, _ in pinned if n not in merged]
            print(
                f"ERROR: stack merge stopped at PR #{num} (exit {rc}). "
                f"Merged: {merged}; remaining: {remaining}. "
                f"Next: `gh stack rebase`, get the remaining layers approved, "
                f"then `tau pr merge {pr_number}`.",
                file=sys.stderr,
            )
            return rc
        merged.append(num)
    return 0


def merge(pr_number: int) -> int:
    """Merge a stack whose every layer is approved, green and ready."""
    return merge_stack_guarded(pr_number)


def ready(pr_number: int) -> int:
    """Mark a PR ready once it is approved and green."""
    return ready_pr_guarded(pr_number)
