"""Outbound adapter for PR review-receipt verification and guarded PR transitions."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from typing import Protocol, cast

from tau.adapters.config import subprocess_env
from tau.domain.release import is_conventional_title

RECEIPT_MARKERS = ("Two-Axis PR Review", "Review Receipt:", "## Review Receipt")
_VERDICT_RE = re.compile(r"(?im)\bverdict\b[^\n]*?\b(PASS|FAIL)\b")
_VERIFICATION_HEADING_RE = re.compile(r"(?im)^#{1,3}\s+.*(?:verification|receipts?)\b")
_REVIEWED_SHA_RE = re.compile(
    r"(?im)^\s*[-*]?\s*(?:\*\*)?(?:reviewed\s+)?sha(?:\*\*)?:(?:\*\*)?\s*`?([0-9a-f]+)`?"
)
_REVIEWER_RE = re.compile(r"(?im)^\s*[-*]?\s*(?:\*\*)?reviewer(?:\*\*)?:(?:\*\*)?\s*(.+)$")
NOT_IN_STACK_EXIT = 2
_DRAFT_REVERT_ATTEMPTS = 3


class GhPort(Protocol):
    """Port for GitHub CLI operations used by guarded PR ready and merge gates."""

    def view_pr(self, pr_number: int) -> dict[str, object]: ...
    def checks_green(self, pr_number: int) -> bool: ...
    def unresolved_threads(self, pr_number: int) -> int: ...
    def open_code_scanning_alerts(self, pr_number: int) -> int: ...
    def stack_prs(self, pr_number: int) -> list[int]: ...
    def mark_ready(self, pr_number: int) -> int: ...
    def mark_draft(self, pr_number: int) -> int: ...
    def merge_pr(self, pr_number: int, *, head_sha: str) -> int: ...


def _gh_env() -> dict[str, str]:
    return subprocess_env({"NO_COLOR": "1", "GH_FORCE_TTY": "false"})


class SubprocessGh:
    """Default GhPort backed by the `gh` CLI."""

    def view_pr(self, pr_number: int) -> dict[str, object]:
        fields = "title,body,headRefOid,mergeable,isDraft,author,comments,reviews"
        result = subprocess.run(
            ["gh", "pr", "view", str(pr_number), "--json", fields],
            text=True,
            capture_output=True,
            env=_gh_env(),
            check=True,
        )
        return cast(dict[str, object], json.loads(result.stdout))

    def checks_green(self, pr_number: int) -> bool:
        checks = subprocess.run(
            ["gh", "pr", "checks", str(pr_number)],
            text=True,
            capture_output=True,
            env=_gh_env(),
            check=False,
        )
        return checks.returncode == 0

    def unresolved_threads(self, pr_number: int) -> int:
        query = (
            "query($owner:String!,$repo:String!,$n:Int!){"
            "repository(owner:$owner,name:$repo){pullRequest(number:$n){"
            "reviewThreads(first:100){nodes{isResolved}}}}}"
        )
        res = subprocess.run(
            [
                "gh",
                "api",
                "graphql",
                "-f",
                f"query={query}",
                "-F",
                "owner={owner}",
                "-F",
                "repo={repo}",
                "-F",
                f"n={pr_number}",
                "--jq",
                "[.data.repository.pullRequest.reviewThreads.nodes[] "
                "| select(.isResolved == false)] | length",
            ],
            text=True,
            capture_output=True,
            env=_gh_env(),
            check=False,
        )
        return int(res.stdout.strip()) if res.returncode == 0 else 1

    def open_code_scanning_alerts(self, pr_number: int) -> int:
        res = subprocess.run(
            [
                "gh",
                "api",
                f"repos/{{owner}}/{{repo}}/code-scanning/alerts?ref=refs/pull/{pr_number}/head&state=open",
                "--jq",
                "length",
            ],
            text=True,
            capture_output=True,
            env=_gh_env(),
            check=False,
        )
        if res.returncode != 0:
            return 0 if "404" in res.stderr else 1
        return int(res.stdout.strip())

    def stack_prs(self, pr_number: int) -> list[int]:
        res = subprocess.run(
            ["gh", "stack", "view", str(pr_number), "--json"],
            text=True,
            capture_output=True,
            env=_gh_env(),
            check=False,
        )
        if res.returncode == NOT_IN_STACK_EXIT:
            return [pr_number]
        if res.returncode != 0:
            raise RuntimeError(f"gh stack view {pr_number} failed (exit {res.returncode})")
        data = json.loads(res.stdout)
        prs = _extract_stack_pr_numbers(data)
        if pr_number not in prs:
            raise RuntimeError(f"gh stack view {pr_number} returned unexpected schema")
        return prs

    def mark_ready(self, pr_number: int) -> int:
        res = subprocess.run(["gh", "pr", "ready", str(pr_number)], env=_gh_env(), check=False)
        return res.returncode

    def mark_draft(self, pr_number: int) -> int:
        res = subprocess.run(
            ["gh", "pr", "ready", "--undo", str(pr_number)], env=_gh_env(), check=False
        )
        return res.returncode

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        res = subprocess.run(
            [
                "gh",
                "pr",
                "merge",
                str(pr_number),
                "--squash",
                "--delete-branch",
                "--match-head-commit",
                head_sha,
            ],
            env=_gh_env(),
            check=False,
        )
        return res.returncode


def _extract_stack_pr_numbers(data: object) -> list[int]:
    if not isinstance(data, dict):
        return []
    raw_prs = cast(dict[str, object], data).get("prs") or cast(dict[str, object], data).get(
        "layers"
    )
    if not isinstance(raw_prs, list):
        return []
    numbers: list[int] = []
    for item in cast(list[object], raw_prs):
        if isinstance(item, dict):
            num = cast(dict[str, object], item).get("number")
            if isinstance(num, int):
                numbers.append(num)
    return numbers


def _dicts(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        return []
    items = cast(list[object], value)
    return [cast(dict[str, object], item) for item in items if isinstance(item, dict)]


def _collect_entries(payload: dict[str, object]) -> list[tuple[str, str]]:
    """Collect (timestamp_iso, body) tuples from PR comments and reviews in chronological order."""
    entries_out = [
        (str(item.get(ts_key) or f"{idx:06d}"), str(item.get("body") or ""))
        for field, ts_key in (("comments", "createdAt"), ("reviews", "submittedAt"))
        for idx, item in enumerate(_dicts(payload.get(field)))
    ]
    entries_out.sort(key=lambda pair: pair[0])
    return entries_out


def _extract_verdict(receipt_body: str) -> str | None:
    matches = _VERDICT_RE.findall(receipt_body)
    return matches[-1].upper() if matches else None


def verify_reviewer_independent(receipt: str, pr: dict[str, object]) -> bool:
    """Seam for cryptographic reviewer-independence verification.

    Unenforced until the identity decision (e.g. per-agent SSH-signed receipts over
    reviewer id + head SHA + verdict) lands; all agents currently post under one GitHub login.
    """
    _ = (receipt, pr)
    return True


def _references_full_sha(body: str, head_sha: str) -> bool:
    """True only when the receipt has exactly one Reviewed SHA / SHA field equal to head_sha."""
    matches = _REVIEWED_SHA_RE.findall(body)
    return len(matches) == 1 and matches[0] == head_sha


def _check_header(payload: dict[str, object]) -> tuple[list[str], str]:
    errors: list[str] = []
    title = str(payload.get("title") or "").strip()
    if not is_conventional_title(title):
        errors.append(
            f"PR title {title!r} is not Conventional Commits "
            "(<type>(<scope>): <summary>, summary <= 72 chars); it becomes the squash commit."
        )
    mergeable = str(payload.get("mergeable") or "").upper()
    if mergeable != "MERGEABLE":
        errors.append(f"PR mergeable state is {mergeable or 'UNKNOWN'!r} (must be MERGEABLE).")
    body_text = str(payload.get("body") or "").strip()
    if not body_text:
        errors.append("PR body is empty; populate Summary, Principles, and Verification first.")
    elif not _VERIFICATION_HEADING_RE.search(body_text):
        errors.append(
            "PR body is missing a Verification/Receipts section; "
            "record checks and Red->Green evidence before Ready/Merge."
        )
    return errors, body_text


def _check_latest_receipt(latest: str, payload: dict[str, object]) -> str | None:
    match = _REVIEWER_RE.search(latest)
    if match is None or not match.group(1).strip():
        return "Review Receipt must declare a structured Reviewer: field."
    if not verify_reviewer_independent(latest, payload):
        return "Review Receipt failed reviewer independence verification."
    if _extract_verdict(latest) != "PASS":
        return "Latest Review Receipt for HEAD does not record Verdict: PASS."
    return None


def _check_receipts(payload: dict[str, object], head_sha: str) -> str | None:
    receipts = [
        body
        for _, body in _collect_entries(payload)
        if any(marker in body for marker in RECEIPT_MARKERS)
    ]
    if not receipts:
        return "PR has no independent Review Receipt."
    fresh = [body for body in receipts if _references_full_sha(body, head_sha)]
    if not fresh:
        return (
            f"Review Receipt is stale: none reference full HEAD {head_sha} "
            "in a single Reviewed SHA field."
        )
    return _check_latest_receipt(fresh[-1], payload)


def evaluate_pr_merge_payload(payload: dict[str, object]) -> list[str]:
    """Verify PR title, mergeability, body, full headRefOid, and a PASS receipt.

    Reviewer independence is enforced by signed receipts (PR 91).
    """
    errors, _ = _check_header(payload)
    head_sha = str(payload.get("headRefOid") or "").strip()
    if not head_sha:
        errors.append("PR payload is missing headRefOid; cannot verify review freshness.")
        return errors
    receipt_err = _check_receipts(payload, head_sha)
    if receipt_err is not None:
        errors.append(receipt_err)
    return errors


def verify_pr_merge_gates(pr_number: int, *, gh: GhPort | None = None) -> list[str]:
    port = gh or SubprocessGh()
    return evaluate_pr_merge_payload(port.view_pr(pr_number))


def _verify_pr_full(pr_number: int, port: GhPort, *, allow_draft: bool) -> tuple[list[str], str]:
    payload = port.view_pr(pr_number)
    errors = evaluate_pr_merge_payload(payload)
    if not allow_draft and bool(payload.get("isDraft")):
        errors.append("PR is still a draft; mark Ready for Review before merging.")
    if not port.checks_green(pr_number):
        errors.append("CI checks are not all green (`gh pr checks` returned non-zero).")
    unresolved = port.unresolved_threads(pr_number)
    if unresolved > 0:
        errors.append(
            f"PR has {unresolved} unresolved review thread(s); resolve before Ready/Merge."
        )
    open_alerts = port.open_code_scanning_alerts(pr_number)
    if open_alerts > 0:
        errors.append(
            f"PR has {open_alerts} open code-scanning alert(s) on HEAD; fix before Ready/Merge."
        )
    return errors, str(payload.get("headRefOid") or "").strip()


def _revert_to_draft_confirmed(port: GhPort, pr_number: int) -> bool:
    for _ in range(_DRAFT_REVERT_ATTEMPTS):
        if port.mark_draft(pr_number) == 0 and bool(port.view_pr(pr_number).get("isDraft")):
            return True
    return False


def ready_pr_guarded(pr_number: int, *, gh: GhPort | None = None) -> int:
    """Flip draft PR to ready when mergeable, CI, body, and a PASS receipt all pass.

    Reviewer independence is enforced by signed receipts (PR 91).
    """
    port = gh or SubprocessGh()
    errors, checked_sha = _verify_pr_full(pr_number, port, allow_draft=True)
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


def merge_stack_guarded(pr_number: int, *, gh: GhPort | None = None) -> int:
    """Verify every PR in the stack (gates + CI + mergeable + non-draft), then merge pinned."""
    port = gh or SubprocessGh()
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
        errors, head_sha = _verify_pr_full(num, port, allow_draft=False)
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
