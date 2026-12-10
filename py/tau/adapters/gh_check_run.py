"""GitHub check runs through `gh api`, authenticated as the review App."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime
from typing import cast

from tau.adapters.config import subprocess_env
from tau.contracts.ci import CheckRun


def _env(token: str) -> dict[str, str]:
    return subprocess_env({"GH_TOKEN": token, "NO_COLOR": "1", "GH_FORCE_TTY": "false"})


class GhCheckRuns:
    def create(self, repo: str, *, token: str, fields: dict[str, str]) -> int:
        args = [arg for key, value in fields.items() for arg in ("-f", f"{key}={value}")]
        res = subprocess.run(
            ["gh", "api", "-X", "POST", f"repos/{repo}/check-runs", *args],
            env=_env(token),
            text=True,
            capture_output=True,
            check=False,
        )
        if res.returncode:
            print(res.stderr.strip())
        return res.returncode

    def latest(self, repo: str, *, ref: str, name: str, token: str) -> CheckRun | None:
        res = subprocess.run(
            [
                *("gh", "api", f"repos/{repo}/commits/{ref}/check-runs"),
                *("-X", "GET", "-f", f"check_name={name}", "-f", "filter=latest"),
            ],
            env=_env(token),
            text=True,
            capture_output=True,
            check=True,
        )
        runs = cast(list[dict[str, str | None]], json.loads(res.stdout)["check_runs"])
        if not runs:
            return None
        run = max(runs, key=lambda r: r.get("started_at") or "")
        done = run.get("completed_at")
        return CheckRun(
            name=str(run["name"]),
            status=str(run["status"]),
            conclusion=str(run.get("conclusion") or ""),
            completed_at=datetime.fromisoformat(done) if done else None,
        )
