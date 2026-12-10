"""Resource-oriented PR actions (`pr.ready`, `pr.merge`) over GitHub's own verdicts."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import cast

from tau.adapters.gh_pr import SubprocessGh
from tau.adapters.git_patch import SubprocessPatchIds
from tau.contracts.pr import GhPort, PatchPort, PRPayload
from tau.domain.pr_gate import (
    PROTECTED_BASE,
    approved_commits,
    carried_review_body,
    carry_candidate,
    evaluate_pr,
)


def _report(pr_number: int, errors: list[str]) -> None:
    for err in errors:
        print(f"ERROR: PR #{pr_number}: {err}", file=sys.stderr)


def _same_change(payload: PRPayload, patches: PatchPort) -> frozenset[str]:
    """Approved commits of a stacked layer whose change equals the head's, so a restack keeps
    its approval. On main, GitHub's own stale-review dismissal already decides this."""
    head = str(payload.get("headRefOid") or "")
    base = str(payload.get("baseRefOid") or "")
    raw = payload.get("commits")
    if payload.get("baseRefName") == PROTECTED_BASE or not base or not isinstance(raw, list):
        return frozenset()
    commits = len(cast(list[object], raw))
    same: set[str] = set()
    for reviewed in set(approved_commits(payload)) - {head}:
        try:
            if patches.same_change(base=base, head=head, reviewed=reviewed, commits=commits):
                same.add(reviewed)
        except subprocess.CalledProcessError:
            continue
    return frozenset(same)


def _carry(pr_number: int, gh: GhPort, patches: PatchPort) -> int:
    """Re-approve an unchanged layer at its head, so GitHub itself sees a current approval."""
    payload = gh.view_pr(pr_number)
    head = str(payload.get("headRefOid") or "")
    author = payload.get("author")
    login = (
        str(cast(dict[str, object], author).get("login") or "") if isinstance(author, dict) else ""
    )
    review = carry_candidate(gh.reviews(pr_number), author=login, head=head)
    raw = payload.get("commits")
    if review is None or not head or not isinstance(raw, list):
        return 0
    try:
        reviewed_id, head_id = patches.change_ids(
            base=str(payload.get("baseRefOid") or ""),
            head=head,
            reviewed=review.commit,
            commits=len(cast(list[object], raw)),
        )
    except subprocess.CalledProcessError:
        return 0
    if not head_id or head_id != reviewed_id:
        return 0
    body = carried_review_body(review, head=head, reviewed_id=reviewed_id, head_id=head_id)
    rc = gh.approve(pr_number, head_sha=head, body=body)
    if rc != 0:
        _report(pr_number, [f"carrying approval {review.url} failed (exit {rc})."])
    return rc


def sync(pr_number: int, *, gh: GhPort | None = None, patches: PatchPort | None = None) -> int:
    """Carry the review App's approval to each layer whose change a restack left unchanged."""
    port = gh or SubprocessGh()
    diffs = patches or SubprocessPatchIds(Path.cwd())
    return max((_carry(num, port, diffs) for num in port.stack_prs(pr_number)), default=0)


def _evaluate(payload: PRPayload, patches: PatchPort, *, allow_draft: bool) -> list[str]:
    return evaluate_pr(payload, allow_draft=allow_draft, same_change=_same_change(payload, patches))


def ready(pr_number: int, *, gh: GhPort | None = None, patches: PatchPort | None = None) -> int:
    """Mark a PR ready once it has a current approval and green checks at its head."""
    port = gh or SubprocessGh()
    diffs = patches or SubprocessPatchIds(Path.cwd())
    _carry(pr_number, port, diffs)
    errors = _evaluate(port.view_pr(pr_number), diffs, allow_draft=True)
    if errors:
        _report(pr_number, errors)
        return 1
    return port.mark_ready(pr_number)


def merge(pr_number: int, *, gh: GhPort | None = None, patches: PatchPort | None = None) -> int:
    """Check every layer of the stack, then squash-merge each from the bottom, pinned to its head.

    GitHub re-checks the ruleset at each merge, and `--match-head-commit` refuses a moved head.
    """
    port = gh or SubprocessGh()
    diffs = patches or SubprocessPatchIds(Path.cwd())
    try:
        prs = port.stack_prs(pr_number)
    except (RuntimeError, json.JSONDecodeError) as err:
        _report(pr_number, [f"stack lookup failed ({err}); refusing merge."])
        return 1
    pinned: list[tuple[int, str]] = []
    failed = False
    for num in prs:
        _carry(num, port, diffs)
        payload = port.view_pr(num)
        errors = _evaluate(payload, diffs, allow_draft=False)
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
