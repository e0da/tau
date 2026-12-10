"""Resource-oriented guarded PR actions (`pr.merge`, `pr.ready`)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from tau.adapters.gh_pr import SubprocessGh
from tau.adapters.git_review import SubprocessChangeDiffs
from tau.contracts.pr import ChangeDiffPort, GhPort, PRPayload
from tau.domain.pr_gate import carry_forward_candidate, evaluate_pr_merge_payload

_DRAFT_REVERT_ATTEMPTS = 3


def verify_pr_merge_gates(pr_number: int, *, gh: GhPort | None = None) -> list[str]:
    port = gh or SubprocessGh()
    return evaluate_pr_merge_payload(port.view_pr(pr_number))


def _check_threads_and_alerts(pr_number: int, port: GhPort) -> list[str]:
    errors: list[str] = []
    try:
        unresolved = port.unresolved_threads(pr_number)
    except (RuntimeError, ValueError, KeyError) as err:
        errors.append(f"Cannot verify review threads ({err}); failing closed.")
    else:
        if unresolved > 0:
            errors.append(
                f"PR has {unresolved} unresolved review thread(s); resolve before Ready/Merge."
            )
    try:
        open_alerts = port.open_code_scanning_alerts(pr_number)
    except (RuntimeError, ValueError) as err:
        errors.append(f"Cannot verify code-scanning alerts ({err}); failing closed.")
    else:
        if open_alerts > 0:
            errors.append(
                f"PR has {open_alerts} open code-scanning alert(s) on merge ref; "
                "fix before Ready/Merge."
            )
    return errors


def _carry_forward_error(
    payload: PRPayload, head: str, reviewed: str, git: ChangeDiffPort
) -> str | None:
    base = str(payload.get("baseRefOid") or "").strip()
    if not base:
        return "needs a new review: payload has no baseRefOid to diff against."
    try:
        new_diff, commits = git.change_diff(base, head)
        old_diff = git.reviewed_diff(reviewed, commits)
        in_base = git.boundary_in_base(reviewed, commits, base)
    except RuntimeError as err:
        return f"needs a new review: cannot compare {reviewed} with {head} ({err})."
    if not in_base:
        why = f"{reviewed}~{commits} is not in the base, so the PR's commits differ"
    elif old_diff != new_diff:
        why = f"the diff at {head} differs from the reviewed diff at {reviewed}"
    else:
        return None
    return f"needs a new review: {why}."


def _carried_receipt(payload: PRPayload, git: ChangeDiffPort) -> tuple[str | None, list[str]]:
    """S-106: carry a receipt across a rebase only when the PR's diff is byte-identical."""
    head = str(payload.get("headRefOid") or "").strip()
    reviewed = carry_forward_candidate(payload, head)
    if reviewed is None:
        return None, []
    err = _carry_forward_error(payload, head, reviewed, git)
    return (None, [err]) if err else (reviewed, [])


def _verify_pr_full(
    pr_number: int, port: GhPort, git: ChangeDiffPort, *, allow_draft: bool
) -> tuple[list[str], str]:
    payload = port.view_pr(pr_number)
    carried, errors = _carried_receipt(payload, git)
    errors.extend(evaluate_pr_merge_payload(payload, carried_sha=carried))
    if not allow_draft and bool(payload.get("isDraft")):
        errors.append("PR is still a draft; mark Ready for Review before merging.")
    if not port.checks_green(pr_number):
        errors.append("CI checks are not all green (`gh pr checks` returned non-zero).")
    errors.extend(_check_threads_and_alerts(pr_number, port))
    return errors, str(payload.get("headRefOid") or "").strip()


def _revert_to_draft_confirmed(port: GhPort, pr_number: int) -> bool:
    for _ in range(_DRAFT_REVERT_ATTEMPTS):
        if port.mark_draft(pr_number) == 0 and bool(port.view_pr(pr_number).get("isDraft")):
            return True
    return False


def ready_pr_guarded(
    pr_number: int, *, gh: GhPort | None = None, git: ChangeDiffPort | None = None
) -> int:
    """Flip draft PR to ready when mergeable, CI, body, and a PASS receipt all pass.

    Reviewer independence is enforced by signed receipts (PR 91).
    """
    port = gh or SubprocessGh()
    diffs = git or SubprocessChangeDiffs(Path.cwd())
    errors, checked_sha = _verify_pr_full(pr_number, port, diffs, allow_draft=True)
    if errors:
        for err in errors:
            print(f"ERROR: PR #{pr_number}: {err}", file=sys.stderr)
        return 1
    rc = port.mark_ready(pr_number)
    if rc != 0:
        print(
            f"ERROR: PR #{pr_number}: mark_ready failed (exit {rc}); state remains draft.",
            file=sys.stderr,
        )
        return rc
    after_sha = str(port.view_pr(pr_number).get("headRefOid") or "").strip()
    if after_sha != checked_sha:
        reverted = _revert_to_draft_confirmed(port, pr_number)
        state = "reverted to draft" if reverted else "FAILED to revert (PR is still READY)"
        print(
            f"ERROR: PR #{pr_number}: head moved ({checked_sha} -> {after_sha}); {state}.",
            file=sys.stderr,
        )
        return 1
    return 0


def _merge_pinned_layer(port: GhPort, num: int, head_sha: str) -> int:
    current = port.view_pr(num)
    if str(current.get("headRefOid") or "").strip() != head_sha:
        return 1
    if str(current.get("mergeable") or "").upper() != "MERGEABLE":
        return 1
    return port.merge_pr(num, head_sha=head_sha)


def merge_stack_guarded(
    pr_number: int, *, gh: GhPort | None = None, git: ChangeDiffPort | None = None
) -> int:
    """Verify every PR in the stack (gates + CI + mergeable + non-draft), then merge pinned."""
    port = gh or SubprocessGh()
    diffs = git or SubprocessChangeDiffs(Path.cwd())
    try:
        prs = port.stack_prs(pr_number)
    except (RuntimeError, json.JSONDecodeError) as err:
        print(
            f"ERROR: PR #{pr_number}: stack lookup failed ({err}); refusing merge.",
            file=sys.stderr,
        )
        return 1
    pinned: list[tuple[int, str]] = []
    all_errors: list[tuple[int, str]] = []
    for num in prs:
        errors, head_sha = _verify_pr_full(num, port, diffs, allow_draft=False)
        all_errors.extend((num, err) for err in errors)
        pinned.append((num, head_sha))
    if all_errors:
        for num, err in all_errors:
            print(f"ERROR: PR #{num}: {err}", file=sys.stderr)
        return 1
    merged: list[int] = []
    for num, head_sha in pinned:
        rc = _merge_pinned_layer(port, num, head_sha)
        if rc != 0:
            remaining = [n for n, _ in pinned if n not in merged]
            print(
                f"ERROR: stack merge stopped at PR #{num} (exit {rc}). "
                f"Merged: {merged}; remaining: {remaining}. "
                "Next: run `gh stack rebase`, re-verify remaining PRs, "
                f"then `tau pr merge {pr_number}`.",
                file=sys.stderr,
            )
            return rc
        merged.append(num)
    return 0


def merge(pr_number: int) -> int:
    """Verify a PASS receipt (independence enforced by signed receipts, PR 91), then merge stack."""
    return merge_stack_guarded(pr_number)


def ready(pr_number: int) -> int:
    """Verify PR body, fresh PASS Review Receipt, and green CI, then mark Ready."""
    return ready_pr_guarded(pr_number)
