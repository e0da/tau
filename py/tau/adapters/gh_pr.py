"""Outbound adapter backed by the `gh` CLI for PR operations."""

from __future__ import annotations

import json
import shlex
import subprocess
from collections.abc import Callable
from typing import cast

from tau.adapters.config import config, subprocess_env
from tau.contracts.pr import PRPayload, Review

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

    def __init__(
        self, run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run
    ) -> None:
        self._run = run

    def view_pr(self, pr_number: int) -> PRPayload:
        fields = (
            "author,baseRefName,baseRefOid,commits,headRefOid,isDraft,reviewDecision,reviews,"
            "statusCheckRollup"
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

    def _api_lines(self, path: str) -> list[dict[str, object]]:
        result = self._run(
            ["gh", "api", "--paginate", path, "--jq", ".[] | tojson"],
            text=True,
            capture_output=True,
            env=_gh_env(),
            check=True,
        )
        return [json.loads(line) for line in result.stdout.splitlines() if line.strip()]

    def reviews(self, pr_number: int) -> list[Review]:
        dismissed: dict[int, str] = {}
        by_push: set[int] = set()
        for event in self._api_lines(f"repos/{{owner}}/{{repo}}/issues/{pr_number}/timeline"):
            if event.get("event") == "review_dismissed":
                review = cast(dict[str, object], event["dismissed_review"])
                dismissed[int(cast(int, review["review_id"]))] = str(review["state"])
                if review.get("dismissal_commit_id"):
                    by_push.add(int(cast(int, review["review_id"])))
        return [
            Review(
                id=int(cast(int, r["id"])),
                url=str(r.get("html_url") or ""),
                login=str(cast(dict[str, object], r.get("user") or {}).get("login") or ""),
                state=dismissed.get(int(cast(int, r["id"])), str(r.get("state") or "")).upper(),
                commit=str(r.get("commit_id") or ""),
                submitted_at=str(r.get("submitted_at") or ""),
                dismissed_by_push=int(cast(int, r["id"])) in by_push,
            )
            for r in self._api_lines(f"repos/{{owner}}/{{repo}}/pulls/{pr_number}/reviews")
        ]

    def approve(self, pr_number: int, *, head_sha: str, body: str) -> int:
        """Approve as the review App, with a token from `pr.review_token_command`."""
        command = str(config.get("pr.review_token_command") or "")
        if not command:
            print("ERROR: pr.review_token_command is not set; cannot approve as the review App.")
            return 1
        token = self._run(
            shlex.split(command), text=True, capture_output=True, check=True
        ).stdout.strip()
        if not token:
            print("ERROR: pr.review_token_command printed no token; refusing to approve.")
            return 1
        res = self._run(
            [
                *("gh", "api", "-X", "POST", f"repos/{{owner}}/{{repo}}/pulls/{pr_number}/reviews"),
                *("-f", f"commit_id={head_sha}", "-f", "event=APPROVE", "-f", f"body={body}"),
            ],
            text=True,
            capture_output=True,
            env=subprocess_env({"GH_TOKEN": token, "NO_COLOR": "1", "GH_FORCE_TTY": "false"}),
            check=False,
        )
        return res.returncode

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
