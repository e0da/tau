"""`gh` + `git` process-backed adapter for the `stack` port."""

from __future__ import annotations

import json
from typing import cast

from tau.contracts.pr import PRRef
from tau.contracts.process import Process
from tau.contracts.stack import StackBranch, StackError


class GhStackTool:
    """Implements `StackTool` over `git` and `gh` via `Process`."""

    def __init__(self, process: Process) -> None:
        self._process = process

    def _run(self, args: list[str]) -> str:
        result = self._process.run(args)
        if result.status != 0:
            err = result.stderr.decode().strip() or result.stdout.decode().strip()
            raise StackError(err or f"failed: {args}")
        return result.stdout.decode().strip()

    def current_branch(self) -> str:
        return self._run(["git", "rev-parse", "--abbrev-ref", "HEAD"])

    def stack_branches(self) -> tuple[StackBranch, ...]:
        raw = self._run(
            [
                "gh",
                "pr",
                "list",
                "--state",
                "open",
                "--json",
                "number,baseRefName,headRefName,headRefOid,isDraft,reviewDecision,statusCheckRollup",
            ]
        )
        rows: list[dict[str, object]] = json.loads(raw or "[]")
        branches: list[StackBranch] = []
        for row in rows:
            raw_checks = row.get("statusCheckRollup")
            checks: list[dict[str, object]] = (
                cast("list[dict[str, object]]", raw_checks) if isinstance(raw_checks, list) else []
            )
            ci_green = bool(checks) and all(
                str(c.get("conclusion") or c.get("state") or "").upper()
                in {"SUCCESS", "NEUTRAL", "SKIPPED"}
                for c in checks
            )
            num = row.get("number")
            branches.append(
                StackBranch(
                    name=str(row.get("headRefName") or ""),
                    base=str(row.get("baseRefName") or ""),
                    pr_number=int(num) if isinstance(num, int) else None,
                    head_oid=str(row.get("headRefOid") or ""),
                    ci_green=ci_green,
                    approved=str(row.get("reviewDecision") or "").upper() == "APPROVED",
                    draft=bool(row.get("isDraft", False)),
                )
            )
        return tuple(branches)

    def open_prs(self) -> tuple[PRRef, ...]:
        raw = self._run(
            [
                "gh",
                "pr",
                "list",
                "--state",
                "open",
                "--json",
                "number,baseRefName,headRefName,isDraft",
            ]
        )
        rows = json.loads(raw or "[]")
        return tuple(
            PRRef(
                number=int(row["number"]),
                base=str(row.get("baseRefName") or ""),
                head=str(row.get("headRefName") or ""),
                draft=bool(row.get("isDraft", False)),
            )
            for row in rows
        )

    def remote_head(self, branch: str) -> str:
        res = self._process.run(["git", "rev-parse", f"origin/{branch}"])
        return res.stdout.decode().strip() if res.status == 0 else ""

    def last_pushed_head(self, branch: str) -> str:
        res = self._process.run(["git", "rev-parse", f"refs/remotes/origin/{branch}"])
        return res.stdout.decode().strip() if res.status == 0 else ""

    def downstack_merging(self, branch: str) -> bool:
        _ = branch
        return False

    def rebase_onto(self, branch: str, target_base: str) -> None:
        self._run(["git", "rebase", "--onto", target_base, branch])

    def sync_local_after_merge(self, merged_branch: str, upstack_branches: tuple[str, ...]) -> None:
        _ = merged_branch
        self._run(["git", "fetch", "origin", "main"])
        for branch in upstack_branches:
            self._run(["git", "branch", "--set-upstream-to=origin/main", branch])

    def link_branch(self, branch: str, parent: str) -> None:
        self._run(["git", "branch", f"--set-upstream-to={parent}", branch])

    def submit_pr(
        self,
        *,
        branch: str,
        base: str,
        title: str,
        body: str = "",
        draft: bool = False,
    ) -> int:
        args = ["gh", "pr", "create", "--head", branch, "--base", base, "--title", title]
        if body:
            args.extend(["--body", body])
        if draft:
            args.append("--draft")
        result = self._process.run(args)
        return result.status
