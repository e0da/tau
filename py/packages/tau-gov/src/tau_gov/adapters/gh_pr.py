"""Outbound adapter for PR review-receipt verification and guarded stack merges."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import cast

RECEIPT_MARKERS = ("Two-Axis PR Review", "Review Receipt:")
NOT_IN_STACK_EXIT = 2


def has_review_receipt(pr_number: int) -> bool:
    gh_env = {**os.environ, "NO_COLOR": "1", "GH_FORCE_TTY": "false"}
    result = subprocess.run(
        ["gh", "pr", "view", str(pr_number), "--json", "comments,reviews"],
        text=True,
        capture_output=True,
        env=gh_env,
        check=True,
    )
    payload: dict[str, object] = json.loads(result.stdout)
    texts: list[str] = []
    for field in ("comments", "reviews"):
        entries = payload.get(field)
        if isinstance(entries, list):
            for item in cast(list[object], entries):
                if isinstance(item, dict):
                    item_dict = cast(dict[str, object], item)
                    texts.append(str(item_dict.get("body", "")))
    return any(marker in text for text in texts for marker in RECEIPT_MARKERS)


def merge_stack_guarded(pr_number: int) -> int:
    if not has_review_receipt(pr_number):
        print(
            f"ERROR: PR #{pr_number} has no independent Review Receipt.\n"
            "Run an independent Two-Axis Review (docs/workflows/pr-review.md) and post the "
            "receipt on the PR before merging.",
            file=sys.stderr,
        )
        return 1

    merged = subprocess.run(
        ["gh", "stack", "merge", str(pr_number), "--yes", "--squash"],
        check=False,
    )
    if merged.returncode == NOT_IN_STACK_EXIT:
        single = subprocess.run(
            ["gh", "pr", "merge", str(pr_number), "--squash", "--delete-branch"],
            check=False,
        )
        return single.returncode
    return merged.returncode
