"""Resource-oriented PR actions (`pr.ready`, `pr.merge`) over GitHub's own verdicts."""

from __future__ import annotations

import json
import sys
from typing import cast

from tau.adapters.gh_pr import SubprocessGh
from tau.contracts.git import Git, GitError
from tau.contracts.pr import Forge, NewPR, PRCreator, PRPayload, Pulls, WipCapError
from tau.domain.pr_gate import PROTECTED_BASE, approved_commits, evaluate_pr
from tau.domain.pr_state import DEFAULT_WIP_CAP, wip_status


def _report(pr_number: int, errors: list[str]) -> None:
    for err in errors:
        print(f"ERROR: PR #{pr_number}: {err}", file=sys.stderr)


def _same_patch(git: Git, *, base: str, head: str, reviewed: str, commits: int) -> bool:
    """True when the PR's change at `reviewed` (its last `commits` commits) equals head's.

    An empty change is never the same change: it would match any other empty change.
    """
    for revision in (base, head, reviewed):
        if not git.has_commit(revision):
            git.fetch(revision)
    head_id = git.patch_id(git.merge_base(base, head), head)
    return bool(head_id) and head_id == git.patch_id(f"{reviewed}~{commits}", reviewed)


def _same_change(payload: PRPayload, git: Git) -> frozenset[str]:
    """Approved commits of a stacked layer whose change equals the head's, so a restack keeps
    its approval. On main, GitHub's own stale-review dismissal already decides this."""
    head = str(payload.get("headRefOid") or "")
    base = str(payload.get("baseRefOid") or "")
    raw = payload.get("commits")
    if payload.get("baseRefName") == PROTECTED_BASE or not base or not isinstance(raw, list):
        return frozenset()
    commits = len(cast(list[object], raw))
    same: set[str] = set()
    for reviewed in [c for c in dict.fromkeys(approved_commits(payload)) if c != head]:
        try:
            if _same_patch(git, base=base, head=head, reviewed=reviewed, commits=commits):
                same.add(reviewed)
        except GitError:
            continue
    return frozenset(same)


def _evaluate(payload: PRPayload, git: Git, *, allow_draft: bool) -> list[str]:
    return evaluate_pr(payload, allow_draft=allow_draft, same_change=_same_change(payload, git))


def ready(pr_number: int, *, gh: Forge | None = None, git: Git) -> int:
    """Mark a PR ready once it has a current approval and green checks at its head."""
    port = gh or SubprocessGh()
    errors = _evaluate(port.view_pr(pr_number), git, allow_draft=True)
    if errors:
        _report(pr_number, errors)
        return 1
    return port.mark_ready(pr_number)


def create(
    spec: NewPR,
    *,
    cap: int = DEFAULT_WIP_CAP,
    pulls: Pulls | None = None,
    creator: PRCreator | None = None,
) -> int:
    """Open a PR through tau unless units waiting on human review are at or above `cap`."""
    status = wip_status((pulls or SubprocessGh()).open_prs(), cap=cap)
    if status.capped:
        raise WipCapError(status.message("opening a PR"))
    return (creator or SubprocessGh()).create_pr(
        title=spec.title, body=spec.body, base=spec.base, draft=spec.draft
    )


def merge(pr_number: int, *, gh: Forge | None = None, git: Git) -> int:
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
        errors = _evaluate(payload, git, allow_draft=False)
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
