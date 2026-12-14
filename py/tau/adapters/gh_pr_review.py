"""GitHub PR review posting through `gh api`, authenticated as the review App (#420)."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from typing import Any

from tau.adapters.config import subprocess_env


def _env(token: str) -> dict[str, str]:
    return subprocess_env({"GH_TOKEN": token, "NO_COLOR": "1", "GH_FORCE_TTY": "false"})


class GhPrReviews:
    """Posts a PR review via `gh api` using the review App's installation token."""

    def __init__(self, run: Callable[..., Any] = subprocess.run) -> None:
        self._run = run

    def create(
        self,
        repo: str,
        pr_number: int,
        *,
        token: str,
        commit_id: str,
        event: str,
        body: str,
    ) -> int:
        res = self._run(
            [
                "gh",
                "api",
                "-X",
                "POST",
                f"repos/{repo}/pulls/{pr_number}/reviews",
                "-f",
                f"commit_id={commit_id}",
                "-f",
                f"event={event}",
                "-f",
                f"body={body}",
            ],
            env=_env(token),
            text=True,
            capture_output=True,
            check=False,
        )
        if res.returncode:
            print(str(res.stderr).strip(), file=sys.stderr)
        return int(res.returncode)
