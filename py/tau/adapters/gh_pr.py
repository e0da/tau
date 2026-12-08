"""Outbound adapter backed by the `gh` CLI for PR operations."""

from __future__ import annotations

import json
import subprocess
from typing import cast

from tau.adapters.config import subprocess_env
from tau.contracts.pr import PRPayload

NOT_IN_STACK_EXIT = 2


def _gh_env() -> dict[str, str]:
    return subprocess_env({"NO_COLOR": "1", "GH_FORCE_TTY": "false"})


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


class SubprocessGh:
    """Default GhPort backed by the `gh` CLI."""

    def view_pr(self, pr_number: int) -> PRPayload:
        fields = "title,body,headRefOid,mergeable,isDraft,author,comments,reviews"
        result = subprocess.run(
            ["gh", "pr", "view", str(pr_number), "--json", fields],
            text=True,
            capture_output=True,
            env=_gh_env(),
            check=True,
        )
        return cast(PRPayload, json.loads(result.stdout))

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
