"""GitHub check runs through `gh api`, authenticated as the review App."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from datetime import datetime
from typing import cast

from tau.adapters.config import subprocess_env
from tau.contracts.ci import CheckRun


def _env(token: str) -> dict[str, str]:
    return subprocess_env({"GH_TOKEN": token, "NO_COLOR": "1", "GH_FORCE_TTY": "false"})


class GhCheckRuns:
    def __init__(self, api: Callable[[str, str, dict[str, str]], object] | None = None) -> None:
        self._api = api or _api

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

    def runs(
        self, repo: str, *, ref: str, name: str, token: str, since: datetime
    ) -> list[CheckRun]:
        """Runs named `name` on `ref`'s first-parent commits since `since`, and on the commit
        `ref` pointed to at `since`, where a run made before a later merge sits."""
        recent = cast(
            list[dict[str, object]],
            self._api(
                token,
                f"repos/{repo}/commits",
                {"sha": ref, "since": since.isoformat(), "per_page": "100"},
            ),
        )
        return [
            run for sha in _first_parents(ref, recent) for run in self._on(repo, sha, name, token)
        ]

    def _on(self, repo: str, sha: str, name: str, token: str) -> list[CheckRun]:
        found = self._api(
            token,
            f"repos/{repo}/commits/{sha}/check-runs",
            {"check_name": name, "filter": "latest"},
        )
        runs = cast(list[dict[str, str | None]], cast(dict[str, object], found)["check_runs"])
        return [
            CheckRun(
                name=str(run["name"]),
                status=str(run["status"]),
                conclusion=str(run.get("conclusion") or ""),
                completed_at=datetime.fromisoformat(done)
                if (done := run.get("completed_at"))
                else None,
            )
            for run in runs
        ]


def _first_parents(ref: str, recent: list[dict[str, object]]) -> list[str]:
    if not recent:
        return [ref]
    by_sha = {str(c["sha"]): c for c in recent}
    chain = [str(recent[0]["sha"])]
    while chain[-1] in by_sha:
        parents = cast(list[dict[str, str]], by_sha[chain[-1]].get("parents") or [])
        if not parents:
            break
        chain.append(parents[0]["sha"])
    return chain


def _api(token: str, path: str, query: dict[str, str]) -> object:
    params = [arg for key, value in query.items() for arg in ("-f", f"{key}={value}")]
    res = subprocess.run(
        ["gh", "api", "-X", "GET", path, *params],
        env=_env(token),
        text=True,
        capture_output=True,
        check=True,
    )
    return json.loads(res.stdout)
