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
_REVIEWER_RE = re.compile(r"(?im)^\s*[-*]?\s*(?:\*\*)?reviewer(?:\*\*)?:\s*(.+)$")
_AUTHOR_RE = re.compile(r"(?im)^\s*[-*]?\s*(?:\*\*)?author(?:\*\*)?:\s*(.+)$")
_CLAUDE_SIG_RE = re.compile(r"(?i)generated with \[?claude code\]?")
_GEMINI_SIG_RE = re.compile(r"(?i)\b(?:antigravity|gemini)\b")
_CLAUDE_NAME_RE = re.compile(r"(?i)\bclaude\b")
NOT_IN_STACK_EXIT = 2


class GhPort(Protocol):
    """Port for GitHub CLI operations used by guarded PR ready and merge gates."""

    def view_pr(self, pr_number: int) -> dict[str, object]: ...
    def checks_green(self, pr_number: int) -> bool: ...
    def stack_prs(self, pr_number: int) -> list[int]: ...
    def mark_ready(self, pr_number: int) -> int: ...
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

    def stack_prs(self, pr_number: int) -> list[int]:
        res = subprocess.run(
            ["gh", "stack", "view", str(pr_number), "--json"],
            text=True,
            capture_output=True,
            env=_gh_env(),
            check=False,
        )
        if res.returncode != 0:
            return [pr_number]
        try:
            data = json.loads(res.stdout)
        except json.JSONDecodeError:
            return [pr_number]
        prs = _extract_stack_pr_numbers(data)
        return prs if pr_number in prs else [pr_number]

    def mark_ready(self, pr_number: int) -> int:
        res = subprocess.run(["gh", "pr", "ready", str(pr_number)], env=_gh_env(), check=False)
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


def _agent_family(text: str) -> str | None:
    if _GEMINI_SIG_RE.search(text):
        return "gemini"
    if _CLAUDE_NAME_RE.search(text):
        return "claude"
    return None


def _pr_author_agent(body_text: str) -> str | None:
    match = _AUTHOR_RE.search(body_text)
    if match:
        return _agent_family(match.group(1))
    if _CLAUDE_SIG_RE.search(body_text):
        return "claude"
    return None


def _receipt_reviewer_agent(receipt_body: str) -> str | None:
    match = _REVIEWER_RE.search(receipt_body)
    return _agent_family(match.group(1)) if match else None


def _references_full_sha(body: str, head_sha: str) -> bool:
    """True only when the full head SHA appears as an exact token (never a 7-char substring)."""
    return bool(re.search(rf"(?<![0-9a-f]){re.escape(head_sha)}(?![0-9a-f])", body))


def _check_header(payload: dict[str, object]) -> tuple[list[str], str]:
    errors: list[str] = []
    title = str(payload.get("title") or "").strip()
    if not is_conventional_title(title):
        errors.append(
            f"PR title {title!r} is not Conventional Commits "
            "(<type>(<scope>): <summary>, summary <= 72 chars); it becomes the squash commit."
        )
    if str(payload.get("mergeable") or "").upper() == "CONFLICTING":
        errors.append("PR has merge conflicts; resolve conflicts with base branch first.")
    body_text = str(payload.get("body") or "").strip()
    if not body_text:
        errors.append("PR body is empty; populate Summary, Principles, and Verification first.")
    elif not _VERIFICATION_HEADING_RE.search(body_text):
        errors.append(
            "PR body is missing a Verification/Receipts section; "
            "record checks and Red->Green evidence before Ready/Merge."
        )
    return errors, body_text


def _check_latest_receipt(latest: str, body_text: str) -> str | None:
    pr_agent = _pr_author_agent(body_text)
    rev_agent = _receipt_reviewer_agent(latest)
    if pr_agent is not None and rev_agent == pr_agent:
        return f"Review Receipt is self-authored by {rev_agent}; requires an independent reviewer."
    if _extract_verdict(latest) != "PASS":
        return "Latest Review Receipt for HEAD does not record Verdict: PASS."
    return None


def _check_receipts(payload: dict[str, object], body_text: str, head_sha: str) -> str | None:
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
            "(short SHA not accepted)."
        )
    return _check_latest_receipt(fresh[-1], body_text)


def evaluate_pr_merge_payload(payload: dict[str, object]) -> list[str]:
    """Verify PR title, conflicts, body, full headRefOid, and independent PASS Review Receipt."""
    errors, body_text = _check_header(payload)
    head_sha = str(payload.get("headRefOid") or "").strip()
    if not head_sha:
        errors.append("PR payload is missing headRefOid; cannot verify review freshness.")
        return errors
    receipt_err = _check_receipts(payload, body_text, head_sha)
    if receipt_err is not None:
        errors.append(receipt_err)
    return errors


def verify_pr_merge_gates(pr_number: int, *, gh: GhPort | None = None) -> list[str]:
    port = gh or SubprocessGh()
    return evaluate_pr_merge_payload(port.view_pr(pr_number))


def _verify_pr_full(pr_number: int, port: GhPort) -> tuple[list[str], str]:
    payload = port.view_pr(pr_number)
    errors = evaluate_pr_merge_payload(payload)
    if not port.checks_green(pr_number):
        errors.append("CI checks are not all green (`gh pr checks` returned non-zero).")
    return errors, str(payload.get("headRefOid") or "").strip()


def ready_pr_guarded(pr_number: int, *, gh: GhPort | None = None) -> int:
    """Flip draft PR to ready only when conflicts, CI, body, and independent receipt all pass."""
    port = gh or SubprocessGh()
    errors, _ = _verify_pr_full(pr_number, port)
    if errors:
        for err in errors:
            print(f"ERROR: PR #{pr_number}: {err}", file=sys.stderr)
        return 1
    return port.mark_ready(pr_number)


def merge_stack_guarded(pr_number: int, *, gh: GhPort | None = None) -> int:
    """Verify every PR in the stack (gates + CI + conflicts), then merge each pinned to its HEAD."""
    port = gh or SubprocessGh()
    prs = port.stack_prs(pr_number)
    pinned: list[tuple[int, str]] = []
    all_errors: list[tuple[int, str]] = []
    for num in prs:
        errors, head_sha = _verify_pr_full(num, port)
        all_errors.extend((num, err) for err in errors)
        pinned.append((num, head_sha))
    if all_errors:
        for num, err in all_errors:
            print(f"ERROR: PR #{num}: {err}", file=sys.stderr)
        return 1
    for num, head_sha in pinned:
        rc = port.merge_pr(num, head_sha=head_sha)
        if rc != 0:
            return rc
    return 0
