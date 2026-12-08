"""Outbound adapter for PR review-receipt verification and guarded PR transitions."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from typing import cast

from tau.adapters.config import subprocess_env
from tau.domain.release import is_conventional_title

RECEIPT_MARKERS = ("Two-Axis PR Review", "Review Receipt:", "## Review Receipt")
_VERDICT_RE = re.compile(r"(?im)\bverdict\b[^\n]*?\b(PASS|FAIL)\b")
_VERIFICATION_HEADING_RE = re.compile(r"(?im)^#{1,3}\s+.*(?:verification|receipts?)\b")
NOT_IN_STACK_EXIT = 2


def _gh_env() -> dict[str, str]:
    return subprocess_env({"NO_COLOR": "1", "GH_FORCE_TTY": "false"})


def _collect_entries(payload: dict[str, object]) -> list[tuple[str, str]]:
    """Collect (timestamp_iso, body) tuples from PR comments and reviews in chronological order."""
    entries_out: list[tuple[str, str]] = []
    for field, ts_key in (("comments", "createdAt"), ("reviews", "submittedAt")):
        entries = payload.get(field)
        if isinstance(entries, list):
            for idx, item in enumerate(cast(list[object], entries)):
                if isinstance(item, dict):
                    item_dict = cast(dict[str, object], item)
                    ts = str(item_dict.get(ts_key) or f"{idx:06d}")
                    body = str(item_dict.get("body") or "")
                    entries_out.append((ts, body))
    entries_out.sort(key=lambda pair: pair[0])
    return entries_out


def _extract_verdict(receipt_body: str) -> str | None:
    matches = _VERDICT_RE.findall(receipt_body)
    return matches[-1].upper() if matches else None


def evaluate_pr_merge_payload(payload: dict[str, object]) -> list[str]:
    """Verify non-empty PR body, headRefOid, and latest Review Receipt PASS verdict for HEAD."""
    errors: list[str] = []
    title = str(payload.get("title") or "").strip()
    if not is_conventional_title(title):
        errors.append(
            f"PR title {title!r} is not Conventional Commits "
            "(<type>(<scope>): <summary>, summary <= 72 chars); it becomes the squash commit."
        )
    body_text = str(payload.get("body") or "").strip()
    if not body_text:
        errors.append("PR body is empty; populate Summary, Principles, and Verification first.")
    elif not _VERIFICATION_HEADING_RE.search(body_text):
        errors.append(
            "PR body is missing a Verification/Receipts section; "
            "record checks and Red->Green evidence before Ready/Merge."
        )

    head_sha = str(payload.get("headRefOid") or "").strip()
    if not head_sha:
        errors.append("PR payload is missing headRefOid; cannot verify review freshness.")
        return errors

    short_sha = head_sha[:7]
    receipts = [
        body
        for _, body in _collect_entries(payload)
        if any(marker in body for marker in RECEIPT_MARKERS)
    ]
    if not receipts:
        errors.append("PR has no independent Review Receipt.")
        return errors

    fresh = [body for body in receipts if head_sha in body or short_sha in body]
    if not fresh:
        errors.append(
            f"Review Receipt is stale: none of the receipts reference current HEAD {short_sha}."
        )
        return errors

    if _extract_verdict(fresh[-1]) != "PASS":
        errors.append("Latest Review Receipt for HEAD does not record Verdict: PASS.")
    return errors


def verify_pr_merge_gates(pr_number: int) -> list[str]:
    result = subprocess.run(
        ["gh", "pr", "view", str(pr_number), "--json", "title,body,headRefOid,comments,reviews"],
        text=True,
        capture_output=True,
        env=_gh_env(),
        check=True,
    )
    payload: dict[str, object] = json.loads(result.stdout)
    return evaluate_pr_merge_payload(payload)


def ready_pr_guarded(pr_number: int) -> int:
    """Verify PR body, fresh PASS Review Receipt, and green CI before marking Ready for Review."""
    errors = verify_pr_merge_gates(pr_number)
    checks = subprocess.run(
        ["gh", "pr", "checks", str(pr_number)],
        text=True,
        capture_output=True,
        env=_gh_env(),
        check=False,
    )
    if checks.returncode != 0:
        errors.append("CI checks are not all green (`gh pr checks` returned non-zero).")
    if errors:
        for err in errors:
            print(f"ERROR: PR #{pr_number}: {err}", file=sys.stderr)
        return 1
    ready = subprocess.run(["gh", "pr", "ready", str(pr_number)], env=_gh_env(), check=False)
    return ready.returncode


def merge_stack_guarded(pr_number: int) -> int:
    errors = verify_pr_merge_gates(pr_number)
    if errors:
        for err in errors:
            print(f"ERROR: PR #{pr_number}: {err}", file=sys.stderr)
        return 1

    merged = subprocess.run(
        ["gh", "stack", "merge", str(pr_number), "--yes", "--squash"],
        env=_gh_env(),
        check=False,
    )
    if merged.returncode == NOT_IN_STACK_EXIT:
        single = subprocess.run(
            ["gh", "pr", "merge", str(pr_number), "--squash", "--delete-branch"],
            env=_gh_env(),
            check=False,
        )
        return single.returncode
    return merged.returncode
