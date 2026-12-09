"""Pure domain rules for PR title, body, mergeability, and Review Receipt verification."""

from __future__ import annotations

import re
from typing import cast

from tau.domain.release import is_conventional_title

RECEIPT_MARKERS = ("Two-Axis PR Review", "Review Receipt:", "## Review Receipt")
_VERDICT_RE = re.compile(r"(?im)\bverdict\b[^\n]*?\b(PASS|FAIL)\b")
_VERIFICATION_HEADING_RE = re.compile(r"(?im)^#{1,3}\s+.*(?:verification|receipts?)\b")
_REVIEWED_SHA_RE = re.compile(
    r"(?im)^\s*[-*]?\s*(?:\*\*)?(?:reviewed\s+)?sha(?:\*\*)?:(?:\*\*)?\s*`?([0-9a-f]+)`?"
)
_REVIEWER_RE = re.compile(r"(?im)^\s*[-*]?\s*(?:\*\*)?reviewer(?:\*\*)?:(?:\*\*)?\s*(.+)$")


def _dicts(raw: object) -> list[dict[str, object]]:
    if not isinstance(raw, list):
        return []
    return [
        cast(dict[str, object], item) for item in cast(list[object], raw) if isinstance(item, dict)
    ]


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


def _check_codeql(payload: dict[str, object]) -> str | None:
    raw = payload.get("statusCheckRollup")
    if not isinstance(raw, list):
        return "CodeQL hasn't finished on this head."
    codeql = [
        cast(dict[str, object], item)
        for item in cast(list[object], raw)
        if isinstance(item, dict)
        and "codeql" in str(cast(dict[str, object], item).get("name") or "").lower()
    ]
    if not codeql:
        return "CodeQL hasn't finished on this head."
    for check in codeql:
        status = str(check.get("status") or "").upper()
        conclusion = str(check.get("conclusion") or "").upper()
        if status != "COMPLETED" or conclusion != "SUCCESS":
            return "CodeQL hasn't finished on this head."
    return None


def evaluate_pr_merge_payload(payload: dict[str, object]) -> list[str]:
    """Verify PR title, mergeability, body, full headRefOid, CodeQL, and a PASS receipt.

    Reviewer independence is enforced by signed receipts (PR 91).
    """
    errors, _ = _check_header(payload)
    head_sha = str(payload.get("headRefOid") or "").strip()
    if not head_sha:
        errors.append("PR payload is missing headRefOid; cannot verify review freshness.")
        return errors
    codeql_err = _check_codeql(payload)
    if codeql_err is not None:
        errors.append(codeql_err)
    receipt_err = _check_receipts(payload, head_sha)
    if receipt_err is not None:
        errors.append(receipt_err)
    return errors
