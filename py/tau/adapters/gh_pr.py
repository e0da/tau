"""Outbound adapter backed by the `gh` CLI for PR operations."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from typing import cast

from tau.adapters.config import subprocess_env
from tau.contracts.pr import Comment, PRPayload, PRRef

NOT_IN_STACK_EXIT = 2
_ISSUES = "repos/{owner}/{repo}/issues"
_LIST_OPEN = ("gh", "pr", "list", "--state", "open", "--limit", "1000")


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
    """Default Forge backed by the `gh` CLI."""

    def __init__(
        self, run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run
    ) -> None:
        self._run = run

    def view_pr(self, pr_number: int) -> PRPayload:
        fields = (
            "author,baseRefName,baseRefOid,commits,files,headRefOid,isDraft,reviewDecision,"
            "reviews,statusCheckRollup"
        )
        result = self._run(
            ["gh", "pr", "view", str(pr_number), "--json", fields],
            text=True,
            capture_output=True,
            env=_gh_env(),
            check=True,
        )
        payload = cast(PRPayload, json.loads(result.stdout))
        payload["unresolvedThreads"] = self._unresolved_threads(pr_number)
        return payload

    def _unresolved_threads(self, pr_number: int) -> int:
        query = (
            "query($owner:String!,$repo:String!,$n:Int!,$cursor:String){"
            "repository(owner:$owner,name:$repo){pullRequest(number:$n){"
            "reviewThreads(first:100,after:$cursor){"
            "pageInfo{hasNextPage endCursor} nodes{isResolved}}}}}"
        )
        total = 0
        cursor: list[str] = []
        while True:
            result = self._run(
                ["gh", "api", "graphql", "-f", f"query={query}", "-F", "owner={owner}"]
                + ["-F", "repo={repo}", "-F", f"n={pr_number}"]
                + [arg for c in cursor for arg in ("-f", f"cursor={c}")],
                text=True,
                capture_output=True,
                env=_gh_env(),
                check=True,
            )
            page = json.loads(result.stdout)["data"]["repository"]["pullRequest"]["reviewThreads"]
            total += sum(1 for node in page["nodes"] if not node["isResolved"])
            if not page["pageInfo"]["hasNextPage"]:
                return total
            cursor = [str(page["pageInfo"]["endCursor"])]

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

    def comments(self, pr_number: int) -> list[Comment]:
        result = self._run(
            [
                "gh",
                "api",
                "--paginate",
                "--slurp",
                f"{_ISSUES}/{pr_number}/comments",
            ],
            text=True,
            capture_output=True,
            env=_gh_env(),
            check=True,
        )
        pages = cast(list[list[dict[str, object]]], json.loads(result.stdout))
        return [Comment(int(cast(int, c["id"])), str(c["body"])) for page in pages for c in page]

    def add_comment(self, pr_number: int, body: str) -> None:
        self._run(
            ["gh", "api", f"{_ISSUES}/{pr_number}/comments", "-f", f"body={body}"],
            text=True,
            capture_output=True,
            env=_gh_env(),
            check=True,
        )

    def edit_comment(self, comment_id: int, body: str) -> None:
        self._run(
            ["gh", "api", "-X", "PATCH", f"{_ISSUES}/comments/{comment_id}", "-f", f"body={body}"],
            text=True,
            capture_output=True,
            env=_gh_env(),
            check=True,
        )

    def open_prs(self) -> list[PRRef]:
        result = self._run(
            [*_LIST_OPEN, "--json", "number,baseRefName,headRefName,isCrossRepository"],
            text=True,
            capture_output=True,
            env=_gh_env(),
            check=True,
        )
        rows = cast(list[dict[str, object]], json.loads(result.stdout))
        return [
            PRRef(int(cast(int, r["number"])), str(r["baseRefName"]), str(r["headRefName"]))
            for r in rows
            if not r.get("isCrossRepository")
        ]
