"""Outbound adapter backed by the `gh` CLI for PR operations."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import cast
from urllib.parse import quote

from tau.adapters.config import subprocess_env
from tau.adapters.issue_label import decode_label
from tau.contracts.forge import (
    IssueLabel,
    IssueLabelError,
    IssueLabelUpdate,
    IssueListItem,
    IssueListPage,
    IssueSnapshot,
)
from tau.contracts.pr import (
    Comment,
    PRCheck,
    PRContextError,
    PRRef,
    PullRequest,
    RequiredCheck,
    Review,
)
from tau.domain.pr_readiness import (
    extract_classic_required_check_names,
    extract_classic_required_checks,
    extract_required_check_names,
    extract_required_checks,
)

NOT_IN_STACK_EXIT = 2
_MERGE_METHOD_FLAGS: dict[str, str] = {
    "squash": "--squash",
    "merge": "--merge",
    "rebase": "--rebase",
}
_REVIEWER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?(?:/[A-Za-z0-9_.-]+)?$")
_MERGE_POLL_INTERVAL = 1.0
_MERGE_MAX_POLLS = 60
_GITHUB_ACTIONS_APP_ID = 15368
_GITHUB_ACTIONS_APP_SLUG = "github-actions"
_ISSUES = "repos/{owner}/{repo}/issues"
_LIST_OPEN = ("gh", "pr", "list", "--state", "open", "--limit", "1000")
_CONTEXT_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      number title state isInMergeQueue reviewDecision body
      reviews(first: 100) { pageInfo { hasNextPage }
        nodes { author { login } createdAt state body } }
      reviewThreads(first: 100) { pageInfo { hasNextPage }
        nodes { isResolved isOutdated path line
          comments(first: 100) { pageInfo { hasNextPage }
            nodes { author { login } createdAt body } } } }
      comments(first: 100) { pageInfo { hasNextPage }
        nodes { author { login } createdAt body } }
    }
  }
}
"""


def _pr_ref_key(obj: object) -> tuple[str, str] | None:
    if not isinstance(obj, dict):
        return None
    entry = cast(dict[str, object], obj)
    ref = entry.get("ref")
    repo = entry.get("repo")
    full_name = cast(dict[str, object], repo).get("full_name") if isinstance(repo, dict) else None
    if isinstance(full_name, str) and isinstance(ref, str):
        return (full_name, ref)
    return None


def _walk_chain(
    start: int,
    by_num: dict[int, tuple[tuple[str, str], tuple[str, str]]],
    index: dict[tuple[str, str], list[int]],
    *,
    key_pos: int,
    direction: str,
    seen: set[int],
) -> list[int]:
    chain: list[int] = []
    cur = start
    while True:
        neighbors = [n for n in index.get(by_num[cur][key_pos], []) if n not in seen]
        if not neighbors:
            return chain
        if len(neighbors) > 1:
            raise RuntimeError(f"Ambiguous stack {direction} for PR #{cur}: {neighbors}")
        nxt = neighbors[0]
        seen.add(nxt)
        chain.append(nxt)
        cur = nxt


def _async_merge_terminal(pr_number: int, data: dict[str, object]) -> int | None:
    status = str(data.get("status") or "")
    if status in ("merged", "enqueued"):
        return 0
    if status == "failed":
        msg = str(data.get("failure_message") or data.get("message") or "merge failed")
        print(f"ERROR: PR #{pr_number}: async merge failed: {msg}", file=sys.stderr)
        return 1
    return None


def _issue_label_names(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise IssueLabelError("GitHub did not return issue labels.")
    return tuple(decode_label(label).name for label in cast(list[object], value))


def _issue_snapshot(value: object) -> IssueSnapshot:
    if not isinstance(value, dict):
        raise IssueLabelError("GitHub did not return an issue.")
    fields = cast(dict[str, object], value)
    if "pull_request" in fields:
        raise IssueLabelError("Expected an issue number; GitHub returned a pull request.")
    number, url, body = fields.get("number"), fields.get("html_url"), fields.get("body")
    if (
        not isinstance(number, int)
        or not isinstance(url, str)
        or not isinstance(body, (str, type(None)))
    ):
        raise IssueLabelError("GitHub returned invalid issue metadata.")
    return IssueSnapshot(number, url, body or "", _issue_label_names(fields.get("labels")))


def _dict_tuple(value: object) -> tuple[dict[str, object], ...]:
    if not isinstance(value, list):
        return ()
    return tuple(
        cast(dict[str, object], item)
        for item in cast(list[object], value)
        if isinstance(item, dict)
    )


def _check_run_workflow_name(raw: dict[str, object]) -> str:
    app = raw.get("app")
    if not isinstance(app, dict):
        return "unknown"
    app_dict = cast(dict[str, object], app)
    slug = str(app_dict.get("slug") or "").strip().lower()
    app_id = app_dict.get("id")
    if slug == _GITHUB_ACTIONS_APP_SLUG or app_id == _GITHUB_ACTIONS_APP_ID:
        return str(app_dict.get("name") or "").strip() or "GitHub Actions"
    if slug or (isinstance(app_id, int) and not isinstance(app_id, bool) and app_id > 0):
        return ""
    return "unknown"


def _check_run_app_id(raw: dict[str, object]) -> int | None:
    app = raw.get("app")
    if not isinstance(app, dict):
        return None
    app_id = cast(dict[str, object], app).get("id")
    if isinstance(app_id, int) and not isinstance(app_id, bool) and app_id > 0:
        return app_id
    return None


def _check_run_app_slug(raw: dict[str, object]) -> str | None:
    app = raw.get("app")
    if not isinstance(app, dict):
        return None
    slug = str(cast(dict[str, object], app).get("slug") or "").strip().lower()
    if not slug or slug == _GITHUB_ACTIONS_APP_SLUG:
        return None
    return slug


def _check_run_output(raw: dict[str, object]) -> dict[str, str] | None:
    output = raw.get("output")
    if not isinstance(output, dict):
        return None
    out_dict = cast(dict[str, object], output)
    projected: dict[str, str] = {}
    for key in ("title", "summary", "text"):
        val = out_dict.get(key)
        if isinstance(val, str) and val.strip():
            projected[key] = val
    return projected or None


def _project_check_run(raw: dict[str, object]) -> dict[str, object]:
    projected: dict[str, object] = {
        "__typename": "CheckRun",
        "name": str(raw.get("name") or ""),
        "workflowName": _check_run_workflow_name(raw),
        "appId": _check_run_app_id(raw),
        "status": str(raw.get("status") or "").upper(),
        "conclusion": str(raw.get("conclusion") or "").upper(),
        "startedAt": str(raw.get("started_at") or ""),
        "completedAt": str(raw.get("completed_at") or ""),
        "detailsUrl": str(raw.get("details_url") or raw.get("html_url") or ""),
    }
    app_slug = _check_run_app_slug(raw)
    if app_slug is not None:
        projected["appSlug"] = app_slug
    head_sha = raw.get("head_sha")
    if isinstance(head_sha, str) and head_sha.strip():
        projected["headSha"] = head_sha.strip()
    output = _check_run_output(raw)
    if output is not None:
        projected["output"] = output
    return projected


def _changed_file_count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _parse_pull_request(
    raw: dict[str, object],
    *,
    unresolved_threads: int | None,
    status_check_rollup: tuple[dict[str, object], ...] | None = None,
) -> PullRequest:
    author = raw.get("author")
    author_login = (
        str(cast(dict[str, object], author).get("login") or "") if isinstance(author, dict) else ""
    )
    commits = raw.get("commits")
    commit_count = len(cast(list[object], commits)) if isinstance(commits, list) else None
    rollup = (
        status_check_rollup
        if status_check_rollup is not None
        else _dict_tuple(raw.get("statusCheckRollup"))
    )
    return PullRequest(
        author_login=author_login,
        base_ref_name=str(raw.get("baseRefName") or ""),
        base_ref_oid=str(raw.get("baseRefOid") or ""),
        head_ref_name=str(raw.get("headRefName") or ""),
        head_ref_oid=str(raw.get("headRefOid") or ""),
        is_draft=bool(raw.get("isDraft")),
        merge_state_status=str(raw.get("mergeStateStatus") or ""),
        mergeable=str(raw.get("mergeable") or ""),
        review_decision=str(raw.get("reviewDecision") or ""),
        state=str(raw.get("state") or "OPEN"),
        unresolved_threads=unresolved_threads,
        commit_count=commit_count,
        reviews=_dict_tuple(raw.get("reviews")),
        files=_dict_tuple(raw.get("files")),
        status_check_rollup=rollup,
        body=str(raw.get("body") or ""),
        auto_merge_enabled=bool(raw.get("autoMergeRequest")),
        title=str(raw.get("title") or ""),
        changed_file_count=_changed_file_count(raw.get("changedFiles")),
    )


def parse_github_repo_slug(remote_url: str) -> str | None:
    match = re.fullmatch(
        r"(?:git@github\.com:|https://github\.com/|ssh://git@github\.com/)"
        r"([A-Za-z0-9-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?",
        remote_url.strip(),
    )
    return match[1] if match else None


def origin_repo_slug() -> str | None:
    result = subprocess.run(
        ["git", "remote", "get-url", "origin"], capture_output=True, text=True, check=False
    )
    return parse_github_repo_slug(result.stdout) if result.returncode == 0 else None


class SubprocessGh:
    """Default Forge backed by the `gh` CLI."""

    def __init__(
        self,
        run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
        *,
        repo: str | None = None,
        sleep: Callable[[float], None] = time.sleep,
        max_merge_polls: int = _MERGE_MAX_POLLS,
        token_provider: Callable[[], str | None] | None = None,
        require_token: bool = False,
    ) -> None:
        self._run = run
        self._repo = repo
        self._sleep = sleep
        self._max_merge_polls = max_merge_polls
        self._token_provider = token_provider
        self._token: str | None = None
        self._require_token = require_token

    def _env(self) -> dict[str, str]:
        overrides: dict[str, str] = {"NO_COLOR": "1", "GH_FORCE_TTY": "false"}
        if self._repo:
            overrides["GH_REPO"] = self._repo
        if self._token is None and self._token_provider is not None:
            self._token = self._token_provider()
        if self._require_token and not self._token:
            raise RuntimeError(
                "control-plane broker token is required; "
                "refusing to fall back to ambient gh credentials."
            )
        if self._token:
            overrides["GH_TOKEN"] = self._token
        return subprocess_env(overrides)

    def _repo_args(self) -> list[str]:
        return ["-R", self._repo] if self._repo else []

    def _repo_slug(self) -> str:
        return self._repo or "{owner}/{repo}"

    def repo_slug(self) -> str:
        """Resolve the GitHub `owner/repo` slug for this adapter."""
        if self._repo:
            return self._repo
        res = self._run(
            ["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"],
            text=True,
            capture_output=True,
            env=self._env(),
            check=False,
        )
        slug = res.stdout.strip() if res.returncode == 0 else ""
        return slug if "/" in slug else ""

    def view_pr_metadata(self, pr_number: int) -> PullRequest:
        """Fetch PR metadata and paginated changed files via REST (`pull_requests: read`)."""
        slug = self._validated_repo_slug()
        env = self._env()
        pr_res = self._run(
            ["gh", "api", f"repos/{slug}/pulls/{pr_number}"],
            text=True,
            capture_output=True,
            env=env,
            check=True,
        )
        raw_pr = json.loads(pr_res.stdout)
        if not isinstance(raw_pr, dict):
            raise RuntimeError(f"GitHub pulls API returned non-object payload for PR #{pr_number}.")
        pr_dict = cast(dict[str, object], raw_pr)
        user = pr_dict.get("user")
        author_login = (
            str(cast(dict[str, object], user).get("login") or "") if isinstance(user, dict) else ""
        )
        head = pr_dict.get("head")
        head_ref_oid = (
            str(cast(dict[str, object], head).get("sha") or "") if isinstance(head, dict) else ""
        )
        files_res = self._run(
            [
                "gh",
                "api",
                "--paginate",
                f"repos/{slug}/pulls/{pr_number}/files?per_page=100",
                "--jq",
                ".[] | tojson",
            ],
            text=True,
            capture_output=True,
            env=env,
            check=True,
        )
        files: list[dict[str, object]] = []
        for line in files_res.stdout.splitlines():
            if not line.strip():
                continue
            entry = json.loads(line)
            if not isinstance(entry, dict):
                raise RuntimeError(
                    f"GitHub pulls files API returned non-object entry for PR #{pr_number}."
                )
            filename = cast(dict[str, object], entry).get("filename")
            if not isinstance(filename, str) or not filename:
                raise RuntimeError(
                    f"GitHub pulls files API returned entry without filename for PR #{pr_number}."
                )
            files.append({"path": filename})
        return PullRequest(
            author_login=author_login,
            body=str(pr_dict.get("body") or ""),
            head_ref_oid=head_ref_oid,
            is_draft=bool(pr_dict.get("draft")),
            state=str(pr_dict.get("state") or "OPEN").upper(),
            files=tuple(files),
            title=str(pr_dict.get("title") or ""),
            changed_file_count=_changed_file_count(pr_dict.get("changed_files")),
        )

    def view_pr(self, pr_number: int) -> PullRequest:
        """Fetch PR metadata via `gh pr view` and head check runs via REST (`Checks: read`)."""
        fields = (
            "author,autoMergeRequest,baseRefName,baseRefOid,body,changedFiles,commits,files,headRefName,"
            "headRefOid,isDraft,mergeStateStatus,mergeable,reviewDecision,reviews,state,title"
        )
        result = self._run(
            ["gh", "pr", "view", str(pr_number), *self._repo_args(), "--json", fields],
            text=True,
            capture_output=True,
            env=self._env(),
            check=True,
        )
        raw = cast(dict[str, object], json.loads(result.stdout))
        head_sha = str(raw.get("headRefOid") or "").strip()
        check_runs = self._commit_check_runs(head_sha) if head_sha else ()
        return _parse_pull_request(
            raw,
            unresolved_threads=self._unresolved_threads(pr_number),
            status_check_rollup=check_runs,
        )

    def _commit_check_runs(self, head_sha: str) -> tuple[dict[str, object], ...]:
        slug = self._validated_repo_slug()
        path = f"repos/{slug}/commits/{quote(head_sha, safe='')}/check-runs?per_page=100"
        result = self._run(
            ["gh", "api", "--paginate", path, "--jq", ".check_runs[] | tojson"],
            text=True,
            capture_output=True,
            env=self._env(),
            check=True,
        )
        raw_items: list[tuple[int, dict[str, object]]] = []
        for idx, line in enumerate(result.stdout.splitlines()):
            if not line.strip():
                continue
            item = json.loads(line)
            if not isinstance(item, dict):
                raise RuntimeError("GitHub check-runs API returned a non-object check run entry.")
            raw_items.append((idx, cast(dict[str, object], item)))

        def _sort_key(pair: tuple[int, dict[str, object]]) -> tuple[int, int]:
            idx, item = pair
            raw_id = item.get("id")
            if isinstance(raw_id, int) and not isinstance(raw_id, bool):
                return (0, raw_id)
            return (1, idx)

        raw_items.sort(key=_sort_key)
        return tuple(_project_check_run(item) for _, item in raw_items)

    def view_pr_packet(self, pr_number: int) -> PullRequest:
        """Read the packet and its head together, without asking GitHub for checks or reviews."""
        fields = "body,changedFiles,files,headRefOid,state,title"
        result = self._run(
            ["gh", "pr", "view", str(pr_number), *self._repo_args(), "--json", fields],
            text=True,
            capture_output=True,
            env=self._env(),
            check=True,
        )
        raw = json.loads(result.stdout)
        if not isinstance(raw, dict):
            raise RuntimeError(f"GitHub returned a non-object review packet for PR #{pr_number}.")
        payload = cast(dict[str, object], raw)
        head, state = payload.get("headRefOid"), payload.get("state")
        title, body = payload.get("title"), payload.get("body")
        if not isinstance(head, str) or not isinstance(state, str):
            raise RuntimeError(f"GitHub returned invalid head or state for PR #{pr_number}.")
        if not isinstance(title, str) or not isinstance(body, str):
            raise RuntimeError(f"GitHub returned invalid title or body for PR #{pr_number}.")
        files = payload.get("files")
        if not isinstance(files, list) or not all(
            isinstance(row, dict) for row in cast(list[object], files)
        ):
            raise RuntimeError(f"GitHub returned invalid changed-file records for PR #{pr_number}.")
        return PullRequest(
            head_ref_oid=head,
            state=state,
            title=title,
            body=body,
            files=tuple(cast(list[dict[str, object]], files)),
            changed_file_count=_changed_file_count(payload.get("changedFiles")),
            unresolved_threads=None,
        )

    def view_pr_body_and_files(self, pr_number: int) -> tuple[str, tuple[str, ...]]:
        """Read only PR body and changed file paths (requires only `pull-requests: read`)."""
        result = self._run(
            ["gh", "pr", "view", str(pr_number), *self._repo_args(), "--json", "body,files"],
            text=True,
            capture_output=True,
            env=self._env(),
            check=True,
        )
        raw = cast(dict[str, object], json.loads(result.stdout))
        body = str(raw.get("body") or "")
        files = tuple(
            str(entry.get("path") or "")
            for entry in _dict_tuple(raw.get("files"))
            if entry.get("path")
        )
        return body, files

    def _unresolved_threads(self, pr_number: int) -> int:
        query = (
            "query($owner:String!,$repo:String!,$n:Int!,$cursor:String){"
            "repository(owner:$owner,name:$repo){pullRequest(number:$n){"
            "reviewThreads(first:100,after:$cursor){"
            "pageInfo{hasNextPage endCursor} nodes{isResolved}}}}}"
        )
        owner_val, repo_val = (
            self._repo.split("/", 1) if self._repo and "/" in self._repo else ("{owner}", "{repo}")
        )
        total = 0
        cursor: list[str] = []
        while True:
            result = self._run(
                ["gh", "api", "graphql", "-f", f"query={query}", "-F", f"owner={owner_val}"]
                + ["-F", f"repo={repo_val}", "-F", f"n={pr_number}"]
                + [arg for c in cursor for arg in ("-f", f"cursor={c}")],
                text=True,
                capture_output=True,
                env=self._env(),
                check=True,
            )
            page = json.loads(result.stdout)["data"]["repository"]["pullRequest"]["reviewThreads"]
            total += sum(1 for node in page["nodes"] if not node["isResolved"])
            if not page["pageInfo"]["hasNextPage"]:
                return total
            cursor = [str(page["pageInfo"]["endCursor"])]

    def pr_stack_id(self, pr_number: int, *, repo: str | None = None) -> str | None:
        """Return the GitHub PullRequestStack node ID for `pr_number`, or None if unstacked."""
        query = (
            "query($owner:String!,$repo:String!,$n:Int!){"
            "repository(owner:$owner,name:$repo){pullRequest(number:$n){"
            "stack{id}}}}"
        )
        target_repo = repo if repo is not None else self._repo
        if target_repo is not None:
            if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+", target_repo) is None:
                raise ValueError(
                    f"Invalid GitHub repository {target_repo!r}; expected 'owner/name'."
                )
            owner_val, repo_val = target_repo.split("/", 1)
            owner_flag, repo_flag = "-f", "-f"
        else:
            owner_val, repo_val = "{owner}", "{repo}"
            owner_flag, repo_flag = "-F", "-F"
        result = self._run(
            [
                "gh",
                "api",
                "graphql",
                "-f",
                f"query={query}",
                owner_flag,
                f"owner={owner_val}",
                repo_flag,
                f"repo={repo_val}",
                "-F",
                f"n={pr_number}",
            ],
            text=True,
            capture_output=True,
            env=self._env(),
            check=True,
        )
        payload = cast(dict[str, object], json.loads(result.stdout))
        errors = payload.get("errors")
        if isinstance(errors, list) and errors:
            raise RuntimeError(f"GitHub GraphQL error querying stack for PR #{pr_number}: {errors}")
        data = payload.get("data")
        repository = (
            cast(dict[str, object], data).get("repository") if isinstance(data, dict) else None
        )
        pr = (
            cast(dict[str, object], repository).get("pullRequest")
            if isinstance(repository, dict)
            else None
        )
        if not isinstance(pr, dict):
            raise RuntimeError(f"PR #{pr_number} not found in GitHub GraphQL response.")
        stack = cast(dict[str, object], pr).get("stack")
        if not isinstance(stack, dict):
            return None
        stack_id = cast(dict[str, object], stack).get("id")
        return str(stack_id) if isinstance(stack_id, str) and stack_id.strip() else None

    def stack_prs(self, pr_number: int) -> list[int]:
        raw = self._api_lines("repos/{owner}/{repo}/pulls?state=open&per_page=100")
        by_num: dict[int, tuple[tuple[str, str], tuple[str, str]]] = {}
        by_head: dict[tuple[str, str], list[int]] = {}
        by_base: dict[tuple[str, str], list[int]] = {}
        for item in raw:
            num = item.get("number")
            head_key = _pr_ref_key(item.get("head"))
            base_key = _pr_ref_key(item.get("base"))
            if isinstance(num, int) and head_key is not None and base_key is not None:
                by_num[num] = (head_key, base_key)
                by_head.setdefault(head_key, []).append(num)
                by_base.setdefault(base_key, []).append(num)
        if pr_number not in by_num:
            raise RuntimeError(f"PR #{pr_number} not found among open PRs")
        seen = {pr_number}
        down = _walk_chain(pr_number, by_num, by_head, key_pos=1, direction="parents", seen=seen)
        down.reverse()
        up = _walk_chain(pr_number, by_num, by_base, key_pos=0, direction="children", seen=seen)
        return [*down, pr_number, *up]

    def _api_lines(self, path: str) -> list[dict[str, object]]:
        result = self._run(
            ["gh", "api", "--paginate", path, "--jq", ".[] | tojson"],
            text=True,
            capture_output=True,
            env=self._env(),
            check=True,
        )
        return [json.loads(line) for line in result.stdout.splitlines() if line.strip()]

    def _repository_path(self, repository: str) -> str:
        if re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repository) is None:
            raise IssueLabelError("Expected a GitHub repository in owner/name form.")
        return f"repos/{repository}"

    def list_issue_labels(self, repository: str) -> tuple[IssueLabel, ...]:
        try:
            observed = self._api_lines(self._repository_path(repository) + "/labels")
        except subprocess.CalledProcessError as err:
            raise IssueLabelError(
                f"Cannot list issue labels for {repository}: {err.stderr.strip()}"
            ) from err
        except json.JSONDecodeError as err:
            raise IssueLabelError(f"Invalid issue label response for {repository}.") from err
        return tuple(decode_label(entry) for entry in observed)

    def create_issue_label(self, repository: str, label: IssueLabel) -> None:
        self._write_issue_label(
            "POST", self._repository_path(repository) + "/labels", "name", label
        )

    def update_issue_label(self, repository: str, change: IssueLabelUpdate) -> None:
        path = f"{self._repository_path(repository)}/labels/{quote(change.before.name, safe='')}"
        self._write_issue_label("PATCH", path, "new_name", change.after)

    def _write_issue_label(
        self, method: str, path: str, name_field: str, label: IssueLabel
    ) -> None:
        try:
            self._run(
                [
                    "gh",
                    "api",
                    "--method",
                    method,
                    path,
                    "-f",
                    f"{name_field}={label.name}",
                    "-f",
                    f"color={label.color}",
                    "-f",
                    f"description={label.description}",
                ],
                text=True,
                capture_output=True,
                env=self._env(),
                check=True,
            )
        except subprocess.CalledProcessError as err:
            raise IssueLabelError(
                f"Cannot write issue label {label.name!r}: {err.stderr.strip()}"
            ) from err

    def _issue_api(self, path: str, payload: dict[str, object]) -> object:
        args = ["gh", "api", path, "--method", "POST", "--input", "-"]
        data = json.dumps(payload)
        try:
            result = self._run(
                args, input=data, text=True, capture_output=True, env=self._env(), check=True
            )
            return json.loads(result.stdout)
        except subprocess.CalledProcessError as err:
            raise IssueLabelError(
                f"GitHub issue request failed for {path}: {err.stderr.strip()}"
            ) from err
        except json.JSONDecodeError as err:
            raise IssueLabelError(f"Invalid GitHub issue response for {path}.") from err

    def create_issue(self, repository: str, title: str, body: str, label: str) -> IssueSnapshot:
        path = f"{self._repository_path(repository)}/issues"
        return _issue_snapshot(
            self._issue_api(path, {"title": title, "body": body, "labels": [label]})
        )

    def list_issues(
        self,
        repository: str,
        *,
        state: str = "all",
        limit: int = 100,
    ) -> IssueListPage:
        per_page = max(1, min(limit, 100))
        path = f"{self._repository_path(repository)}/issues?state={state}&per_page={per_page}"
        args = ["gh", "api", path]
        try:
            result = self._run(args, text=True, capture_output=True, env=self._env(), check=True)
            raw: object = json.loads(result.stdout)
        except subprocess.CalledProcessError as err:
            raise IssueLabelError(
                f"GitHub issue list request failed for {repository}: {err.stderr.strip()}"
            ) from err
        except json.JSONDecodeError as err:
            raise IssueLabelError(f"Invalid GitHub issue list response for {repository}.") from err

        if not isinstance(raw, list):
            raise IssueLabelError(f"Unexpected GitHub issue list payload for {repository}.")

        raw_list = cast(list[object], raw)
        items: list[IssueListItem] = []
        for raw_entry in raw_list:
            if not isinstance(raw_entry, dict) or "pull_request" in raw_entry:
                continue
            entry = cast(dict[str, object], raw_entry)
            labels_obj = entry.get("labels")
            labels_list = cast(list[object], labels_obj) if isinstance(labels_obj, list) else []
            labels = tuple(
                str(cast(dict[str, object], lbl)["name"])
                for lbl in labels_list
                if isinstance(lbl, dict) and cast(dict[str, object], lbl).get("name")
            )
            number_obj = entry.get("number")
            if not isinstance(number_obj, int) or isinstance(number_obj, bool):
                continue
            items.append(
                IssueListItem(
                    repo=repository,
                    number=number_obj,
                    title=str(entry.get("title") or ""),
                    state=str(entry.get("state") or "open").lower(),
                    canonical_url=str(entry.get("html_url") or ""),
                    updated_at=str(entry.get("updated_at") or ""),
                    labels=labels,
                )
            )
        truncated = len(raw_list) >= per_page
        as_of = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        return IssueListPage(
            items=tuple(items),
            as_of=as_of,
            truncated=truncated,
            incomplete_reason="pagination_limit_reached" if truncated else "",
        )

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
                dismissal=(
                    "push"
                    if int(cast(int, r["id"])) in by_push
                    else "hand"
                    if int(cast(int, r["id"])) in dismissed
                    else "none"
                ),
            )
            for r in self._api_lines(f"repos/{{owner}}/{{repo}}/pulls/{pr_number}/reviews")
        ]

    def approve(self, pr_number: int, *, head_sha: str, body: str) -> int:
        """Approve as the review App, with a broker-minted token."""
        from tau.adapters.gh_app import review_token

        repo = self._repo or origin_repo_slug()
        token = review_token(repo)
        if not token:
            print("ERROR: review App token is unavailable; refusing to approve.", file=sys.stderr)
            return 1
        res = self._run(
            [
                *(
                    "gh",
                    "api",
                    "-X",
                    "POST",
                    f"repos/{self._repo_slug()}/pulls/{pr_number}/reviews",
                ),
                *("-f", f"commit_id={head_sha}", "-f", "event=APPROVE", "-f", f"body={body}"),
            ],
            text=True,
            capture_output=True,
            env=subprocess_env({"GH_TOKEN": token, "NO_COLOR": "1", "GH_FORCE_TTY": "false"}),
            check=False,
        )
        return res.returncode

    def mark_ready(self, pr_number: int) -> int:
        res = self._run(
            ["gh", "pr", "ready", str(pr_number), *self._repo_args()],
            env=self._env(),
            check=False,
        )
        return res.returncode

    def request_reviewer(self, pr_number: int, reviewer: str) -> int:
        if ".." in reviewer or not _REVIEWER_RE.fullmatch(reviewer):
            raise ValueError(f"Invalid GitHub reviewer login or team slug: {reviewer!r}")
        res = self._run(
            ["gh", "pr", "edit", str(pr_number), *self._repo_args(), "--add-reviewer", reviewer],
            env=self._env(),
            check=False,
        )
        return res.returncode

    def enable_auto_merge(self, pr_number: int, *, merge_method: str = "squash") -> int:
        flag = _MERGE_METHOD_FLAGS.get(merge_method)
        if flag is None:
            raise ValueError(
                f"Invalid merge_method {merge_method!r}; "
                f"expected one of {sorted(_MERGE_METHOD_FLAGS)}."
            )
        res = self._run(
            [
                "gh",
                "pr",
                "merge",
                str(pr_number),
                *self._repo_args(),
                "--auto",
                flag,
            ],
            env=self._env(),
            check=False,
        )
        return res.returncode

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        path = f"repos/{self._repo_slug()}/pulls/{pr_number}/merge-async"
        res = self._run(
            [
                "gh",
                "api",
                "-X",
                "PUT",
                path,
                "-f",
                "merge_method=squash",
                "-f",
                f"sha={head_sha}",
            ],
            text=True,
            capture_output=True,
            env=self._env(),
            check=False,
        )
        if res.returncode != 0:
            if res.stderr:
                print(res.stderr.strip(), file=sys.stderr)
            return res.returncode
        data = cast(dict[str, object], json.loads(res.stdout))
        if (terminal := _async_merge_terminal(pr_number, data)) is not None:
            return terminal
        uuid = data.get("uuid")
        if not isinstance(uuid, str) or not uuid:
            print(f"ERROR: PR #{pr_number}: async merge returned no uuid.", file=sys.stderr)
            return 1
        return self._poll_async_merge(pr_number, f"{path}/{uuid}")

    def _poll_async_merge(self, pr_number: int, poll_path: str) -> int:
        for _ in range(self._max_merge_polls):
            res = self._run(
                ["gh", "api", poll_path],
                text=True,
                capture_output=True,
                env=self._env(),
                check=False,
            )
            if res.returncode != 0:
                if res.stderr:
                    print(res.stderr.strip(), file=sys.stderr)
                return res.returncode
            data = cast(dict[str, object], json.loads(res.stdout))
            if (terminal := _async_merge_terminal(pr_number, data)) is not None:
                return terminal
            self._sleep(_MERGE_POLL_INTERVAL)
        print(
            f"ERROR: PR #{pr_number}: async merge timed out after {self._max_merge_polls} polls.",
            file=sys.stderr,
        )
        return 1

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
            env=self._env(),
            check=True,
        )
        pages = cast(list[list[dict[str, object]]], json.loads(result.stdout))
        return [Comment(int(cast(int, c["id"])), str(c["body"])) for page in pages for c in page]

    def add_comment(self, pr_number: int, body: str) -> None:
        self._run(
            ["gh", "api", f"{_ISSUES}/{pr_number}/comments", "-f", f"body={body}"],
            text=True,
            capture_output=True,
            env=self._env(),
            check=True,
        )

    def edit_comment(self, comment_id: int, body: str) -> None:
        self._run(
            ["gh", "api", "-X", "PATCH", f"{_ISSUES}/comments/{comment_id}", "-f", f"body={body}"],
            text=True,
            capture_output=True,
            env=self._env(),
            check=True,
        )

    def open_prs(self) -> list[PRRef]:
        result = self._run(
            [
                *_LIST_OPEN,
                *self._repo_args(),
                "--json",
                "number,baseRefName,headRefName,isCrossRepository,isDraft,autoMergeRequest",
            ],
            text=True,
            capture_output=True,
            env=self._env(),
            check=True,
        )
        rows = cast(list[dict[str, object]], json.loads(result.stdout))
        return [
            PRRef(
                int(cast(int, r["number"])),
                str(r["baseRefName"]),
                str(r["headRefName"]),
                draft=bool(r.get("isDraft")),
                auto_merge_enabled=bool(r.get("autoMergeRequest")),
            )
            for r in rows
            if not r.get("isCrossRepository")
        ]

    def _validated_repo_slug(self) -> str:
        if self._repo is None:
            return "{owner}/{repo}"
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+", self._repo) is None:
            raise ValueError(f"Invalid GitHub repository {self._repo!r}; expected 'owner/name'.")
        _, name = self._repo.split("/", 1)
        if name in (".", "..") or ".." in name:
            raise ValueError(f"Invalid GitHub repository {self._repo!r}; expected 'owner/name'.")
        return self._repo

    def list_open_prs(self, *, author: str | None = "@me") -> list[tuple[int, PullRequest]]:
        """List open same-repo PRs with readiness fields (read-only)."""
        self._validated_repo_slug()
        fields = (
            "number,author,autoMergeRequest,baseRefName,baseRefOid,headRefName,headRefOid,"
            "isCrossRepository,isDraft,mergeStateStatus,mergeable,reviewDecision,state,"
            "statusCheckRollup"
        )
        argv = [*_LIST_OPEN, *self._repo_args()]
        if author:
            argv.extend(["--author", author])
        argv.extend(["--json", fields])
        result = self._run(
            argv,
            text=True,
            capture_output=True,
            env=self._env(),
            check=True,
        )
        rows = cast(list[dict[str, object]], json.loads(result.stdout))
        return [
            (
                int(cast(int, r["number"])),
                _parse_pull_request(r, unresolved_threads=0),
            )
            for r in rows
            if isinstance(r.get("number"), int) and not r.get("isCrossRepository")
        ]

    def _fetch_classic_branch_protection(
        self, slug: str, encoded_branch: str
    ) -> dict[str, object] | None:
        path = f"repos/{slug}/branches/{encoded_branch}/protection/required_status_checks"
        result = self._run(
            ["gh", "api", path],
            text=True,
            capture_output=True,
            env=self._env(),
            check=False,
        )
        if result.returncode != 0:
            err = result.stderr
            if any(tok in err for tok in ("404", "403", "Not Found", "Forbidden", "not protected")):
                return None
            raise RuntimeError(
                f"GitHub classic branch protection API GET {path} failed: {err.strip()}"
            )
        if not result.stdout.strip():
            return None
        raw = json.loads(result.stdout)
        return cast(dict[str, object], raw) if isinstance(raw, dict) else None

    def _fetch_branch_rules(self, slug: str, encoded_branch: str) -> list[dict[str, object]] | None:
        path = f"repos/{slug}/rules/branches/{encoded_branch}"
        result = self._run(
            ["gh", "api", path],
            text=True,
            capture_output=True,
            env=self._env(),
            check=False,
        )
        if result.returncode != 0:
            if "404" in result.stderr or "Not Found" in result.stderr:
                return None
            raise RuntimeError(
                f"GitHub branch rules API GET {path} failed: {result.stderr.strip()}"
            )
        if not result.stdout.strip():
            return []
        raw = json.loads(result.stdout)
        if not isinstance(raw, list):
            return []
        return [
            cast(dict[str, object], item)
            for item in cast(list[object], raw)
            if isinstance(item, dict)
        ]

    def _classic_branch_required_checks(self, slug: str, encoded_branch: str) -> tuple[str, ...]:
        raw = self._fetch_classic_branch_protection(slug, encoded_branch)
        return extract_classic_required_check_names(raw) if raw is not None else ()

    def branch_required_checks(self, branch: str) -> tuple[str, ...]:
        """Return required status check names from branch rulesets or classic protection."""
        slug = self._validated_repo_slug()
        encoded = quote(branch, safe="")
        rules = self._fetch_branch_rules(slug, encoded)
        checks = extract_required_check_names(rules) if rules else ()
        if checks:
            return checks
        return self._classic_branch_required_checks(slug, encoded)

    def branch_required_check_specs(self, branch: str) -> tuple[RequiredCheck, ...]:
        """Return required checks with pinned integration_id from rulesets or classic rules."""
        slug = self._validated_repo_slug()
        encoded = quote(branch, safe="")
        rules = self._fetch_branch_rules(slug, encoded)
        specs = extract_required_checks(rules) if rules else ()
        if specs:
            return specs
        raw = self._fetch_classic_branch_protection(slug, encoded)
        return extract_classic_required_checks(raw) if raw is not None else ()

    def pr_context_graphql(self, repo: str, pr_number: int) -> dict[str, object]:
        owner, name = repo.split("/", 1)
        result = self._run(
            [
                "gh",
                "api",
                "graphql",
                "-f",
                f"query={_CONTEXT_QUERY}",
                "-F",
                f"owner={owner}",
                "-F",
                f"name={name}",
                "-F",
                f"number={pr_number}",
            ],
            text=True,
            capture_output=True,
            env=self._env(),
            check=True,
        )
        return cast(dict[str, object], json.loads(result.stdout))

    def pr_checks(self, repo: str, pr_number: int) -> list[PRCheck]:
        result = self._run(
            ["gh", "pr", "checks", str(pr_number), "-R", repo, "--json", "name,bucket,link"],
            text=True,
            capture_output=True,
            env=self._env(),
            check=False,
        )
        if not result.stdout.strip():
            raise PRContextError(f"pr-context: gh pr checks gave nothing: {result.stderr.strip()}")
        rows = cast(list[dict[str, object]], json.loads(result.stdout))
        return [PRCheck(str(r["name"]), str(r["bucket"]), str(r["link"])) for r in rows]

    def create_pr(self, *, title: str, body: str = "", base: str = "", draft: bool = False) -> int:
        argv = ["gh", "pr", "create", *self._repo_args(), "--title", title, "--body", body]
        if base:
            argv.extend(["--base", base])
        if draft:
            argv.append("--draft")
        return self._run(argv, env=self._env(), check=False).returncode
