"""`gh` + `git` process-backed adapter for the `stack` port."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import cast

from tau.adapters.config import subprocess_env
from tau.contracts.pr import PRRef
from tau.contracts.process import Process
from tau.contracts.stack import GraphiteBranchInfo, StackBranch, StackError

_GRAPHITE_ENTRY_LEN = 2


def _parse_graphite_cache(cache_path: Path) -> dict[str, GraphiteBranchInfo]:
    try:
        data: object = json.loads(cache_path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    branches_raw = cast("dict[str, object]", data).get("branches")
    if not isinstance(branches_raw, list):
        return {}
    out: dict[str, GraphiteBranchInfo] = {}
    for raw_entry in cast("list[object]", branches_raw):
        if not isinstance(raw_entry, list):
            continue
        entry = cast("list[object]", raw_entry)
        if not (
            len(entry) == _GRAPHITE_ENTRY_LEN
            and isinstance(entry[0], str)
            and isinstance(entry[1], dict)
        ):
            continue
        name = entry[0]
        meta = cast("dict[str, object]", entry[1])
        parent = meta.get("parentBranchName")
        last_head = meta.get("lastSubmittedVersion")
        out[name] = GraphiteBranchInfo(
            branch=name,
            parent=parent if isinstance(parent, str) else None,
            last_submitted_head=last_head if isinstance(last_head, str) else "",
        )
    return out


class GhStackTool:
    """Implements `StackTool` over `git` and `gh` via `Process`."""

    def __init__(
        self,
        process: Process,
        *,
        repo: str | None = None,
        token_provider: Callable[[], str | None] | None = None,
        env_provider: Callable[[Mapping[str, str]], dict[str, str]] = subprocess_env,
        require_token: bool = True,
    ) -> None:
        self._process = process
        self._repo = repo
        self._token_provider = token_provider
        self._env_provider = env_provider
        self._require_token = require_token
        self._token: str | None = None

    def _write_gh_env(self) -> dict[str, str]:
        overrides: dict[str, str] = {"NO_COLOR": "1", "GH_FORCE_TTY": "false"}
        if self._repo:
            overrides["GH_REPO"] = self._repo
        if self._token is None and self._token_provider is not None:
            self._token = self._token_provider()
        if self._require_token and not self._token:
            raise StackError(
                "control-plane broker token is required for gh stack writes; "
                "refusing to fall back to ambient gh credentials."
            )
        if self._token:
            overrides["GH_TOKEN"] = self._token
        return self._env_provider(overrides)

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
        result = self._process.run(args, env=self._write_gh_env())
        return result.status

    def stack_memberships(self) -> dict[int, str]:
        raw = self._run(
            [
                "gh",
                "pr",
                "list",
                "--state",
                "open",
                "--json",
                "number,labels",
            ]
        )
        try:
            parsed: object = json.loads(raw or "[]")
        except json.JSONDecodeError as exc:
            raise StackError(
                f"Failed to parse gh pr list JSON for stack memberships: {exc}"
            ) from exc
        if not isinstance(parsed, list):
            raise StackError("Expected JSON list from gh pr list for stack memberships.")
        rows = cast("list[dict[str, object]]", parsed)
        memberships: dict[int, str] = {}
        for row in rows:
            num = row.get("number")
            if not isinstance(num, int):
                continue
            raw_labels = row.get("labels")
            labels = cast("list[object]", raw_labels) if isinstance(raw_labels, list) else []
            for lbl in labels:
                if not isinstance(lbl, dict):
                    continue
                name_val = cast("dict[str, object]", lbl).get("name")
                name = name_val if isinstance(name_val, str) else ""
                if name.startswith("stack:"):
                    memberships[num] = name
                    break
        return memberships

    def graphite_branches(self) -> dict[str, GraphiteBranchInfo] | None:
        res = self._process.run(["git", "rev-parse", "--git-common-dir"])
        if res.status != 0:
            return None
        cache_path = Path(res.stdout.decode().strip()) / ".graphite_cache_persist"
        if not cache_path.is_file():
            return None
        return _parse_graphite_cache(cache_path)
