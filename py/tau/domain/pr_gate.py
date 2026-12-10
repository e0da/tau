"""Pure PR gate: GitHub's review decision, the latest run of each check at head, draft state."""

from __future__ import annotations

from typing import cast

from tau.contracts.pr import Review

PROTECTED_BASE = "main"
REVIEW_APP = "e0da-review[bot]"
_OK_CONCLUSIONS = frozenset({"SUCCESS", "NEUTRAL", "SKIPPED"})


def _check_key(check: dict[str, object]) -> tuple[str, str]:
    name = str(check.get("name") or check.get("context") or "unnamed check")
    return str(check.get("workflowName") or ""), name


def _recency(check: dict[str, object]) -> str:
    """Sort key for runs of one check; a run that hasn't started yet is the newest."""
    stamp = str(check.get("startedAt") or check.get("createdAt") or "")
    return stamp or "~"


def _latest_runs(checks: list[dict[str, object]]) -> list[dict[str, object]]:
    """Keep only the newest run of each check, so a superseded run never decides."""
    latest: dict[tuple[str, str], dict[str, object]] = {}
    for check in checks:
        key = _check_key(check)
        current = latest.get(key)
        if current is None or _recency(check) >= _recency(current):
            latest[key] = check
    return list(latest.values())


def _check_error(check: dict[str, object]) -> tuple[str | None, bool]:
    """Return `(error, ran_ok)` for one CheckRun or StatusContext entry."""
    name = _check_key(check)[1]
    if "state" in check and "status" not in check:
        state = str(check.get("state") or "").upper()
        ok = state == "SUCCESS"
        return (None if ok else f"CI check {name!r} is {state or 'PENDING'}."), ok
    status = str(check.get("status") or "").upper()
    conclusion = str(check.get("conclusion") or "").upper()
    if status != "COMPLETED":
        return f"CI check {name!r} is {status or 'PENDING'}.", False
    if conclusion not in _OK_CONCLUSIONS:
        return f"CI check {name!r} finished with {conclusion or 'UNKNOWN'}.", False
    return None, conclusion != "SKIPPED"


def _check_errors(payload: dict[str, object]) -> list[str]:
    raw = payload.get("statusCheckRollup")
    items = cast(list[object], raw) if isinstance(raw, list) else []
    checks = [cast(dict[str, object], item) for item in items if isinstance(item, dict)]
    if not checks:
        return ["CI checks: no CI checks reported on this head."]
    errors: list[str] = []
    ran_ok = False
    for check in _latest_runs(checks):
        err, ok = _check_error(check)
        if err is not None:
            errors.append(err)
        ran_ok = ran_ok or ok
    if not errors and not ran_ok:
        errors.append("CI checks: all checks were SKIPPED; nothing ran.")
    return errors


def author_login(item: dict[str, object]) -> str:
    """The login of a PR or review payload's author, or "" when it has none."""
    author = item.get("author")
    return (
        str(cast(dict[str, object], author).get("login") or "") if isinstance(author, dict) else ""
    )


def _approved_at_head(payload: dict[str, object], head: str, same_change: frozenset[str]) -> bool:
    """GitHub's decision, recomputed for a layer whose base isn't protected.

    Each reviewer other than the author counts by their latest approve or change request.
    The PR passes when one of them approved the head, or a commit whose change equals the
    head's (`same_change`, Gerrit's TRIVIAL_REBASE), and none still requests changes.
    """
    raw = payload.get("reviews")
    items = cast(list[object], raw) if isinstance(raw, list) else []
    reviews = [cast(dict[str, object], r) for r in items if isinstance(r, dict)]
    author = author_login(payload)
    latest: dict[str, dict[str, object]] = {}
    for item in sorted(reviews, key=lambda r: str(r.get("submittedAt") or "")):
        login = author_login(item)
        if login and login != author and item.get("state") in ("APPROVED", "CHANGES_REQUESTED"):
            latest[login] = item
    states = [
        (r.get("state"), cast(dict[str, object], r.get("commit") or {})) for r in latest.values()
    ]
    return all(state == "APPROVED" for state, _ in states) and any(
        commit.get("oid") == head or commit.get("oid") in same_change for _, commit in states
    )


def approved_commits(payload: dict[str, object]) -> list[str]:
    """Commits that non-author reviewers approved, for the caller to compare with the head."""
    raw = payload.get("reviews")
    items = cast(list[object], raw) if isinstance(raw, list) else []
    author = author_login(payload)
    reviews = [cast(dict[str, object], i) for i in items if isinstance(i, dict)]
    oids = [
        str(cast(dict[str, object], r.get("commit") or {}).get("oid") or "")
        for r in reviews
        if r.get("state") == "APPROVED" and author_login(r) not in ("", author)
    ]
    return [oid for oid in oids if oid]


def carry_candidate(reviews: list[Review], *, author: str, head: str) -> Review | None:
    """The review App's approval to carry to `head`, if every reviewer's latest verdict allows it.

    Only an approval by the review App carries, and only one GitHub dismissed for a push: one
    dismissed by hand stays dismissed. Each reviewer other than the author counts by their
    latest verdict, dismissed or not, and any that requests changes blocks the carry.
    """
    latest: dict[str, Review] = {}
    for r in sorted(reviews, key=lambda r: r.submitted_at):
        if r.login not in ("", author) and r.state in ("APPROVED", "CHANGES_REQUESTED"):
            latest[r.login] = r
    if any(r.state == "CHANGES_REQUESTED" for r in latest.values()):
        return None
    app = latest.get(REVIEW_APP)
    if app is None or app.commit == head or not app.dismissed_by_push:
        return None
    return app


def carried_review_body(review: Review, *, head: str, reviewed_id: str, head_id: str) -> str:
    """An auditable body: the original review and both patch-ids it was carried by."""
    return "\n".join(
        (
            "Reviewer: carried",
            "",
            f"Carried approval {review.url} from {review.commit} to {head}: the pull request's "
            "own change has the same `git patch-id --verbatim` at both commits.",
            "",
            f"- reviewed patch-id: {reviewed_id}",
            f"- head patch-id: {head_id}",
        )
    )


def evaluate_pr(
    payload: dict[str, object],
    *,
    allow_draft: bool,
    same_change: frozenset[str] = frozenset(),
) -> list[str]:
    """Errors that block a PR, read from GitHub's own verdicts at its head.

    GitHub's `reviewDecision` already applies the ruleset: it is APPROVED only when a current
    approval exists, stale approvals are dismissed and no reviewer still requests changes. It is
    null for a stacked layer, whose base isn't protected, so only there the reviews are read
    instead; the ruleset still judges each layer when it merges into main. Unresolved review
    threads block on any base, so "ready" means ready for a human.
    """
    head = str(payload.get("headRefOid") or "").strip()
    if not head:
        return ["PR payload has no head SHA; cannot pin the merge."]
    errors: list[str] = []
    decision = str(payload.get("reviewDecision") or "").upper()
    stacked = str(payload.get("baseRefName") or "") != PROTECTED_BASE
    approved = decision == "APPROVED" or (
        stacked and not decision and _approved_at_head(payload, head, same_change)
    )
    if not approved:
        errors.append(
            f"Review decision is {decision or 'NONE'}; the PR needs a current approval "
            "(GitHub can report NONE while a review thread is unresolved)."
        )
    threads = payload.get("unresolvedThreads")
    if not isinstance(threads, int) or threads:
        errors.append(f"PR has {threads} unresolved review thread(s); resolve them first.")
    errors.extend(_check_errors(payload))
    if not allow_draft and bool(payload.get("isDraft")):
        errors.append("PR is still a draft; mark it ready for review before merging.")
    return errors
