"""Batched `gh api graphql` adapter for docs migration issue creation and updates."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Sequence
from typing import cast

from tau.adapters.config import subprocess_env
from tau.contracts.docs_migration import (
    CreatedIssue,
    CreateIssueSpec,
    ExistingIssue,
    RepoMetadata,
    UpdateIssueSpec,
)

_BATCH_SIZE = 15

_REPO_META_QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    id
    labels(first: 100) {
      nodes { id name }
    }
  }
}
"""

_LIST_ISSUES_QUERY = """
query($owner: String!, $name: String!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    issues(first: 100, after: $cursor, states: [OPEN]) {
      pageInfo { hasNextPage endCursor }
      nodes { number id title body }
    }
  }
}
"""


def _split_repo(repo: str) -> tuple[str, str]:
    owner, sep, name = repo.partition("/")
    if not sep or not owner or not name or "/" in name:
        raise ValueError(f"Expected OWNER/REPO, got {repo!r}")
    return owner, name


def _gh_env() -> dict[str, str]:
    return subprocess_env({"NO_COLOR": "1", "GH_FORCE_TTY": "false"})


class GhDocsIssueStore:
    """Batched GitHub GraphQL adapter backed by `gh api graphql`."""

    def __init__(
        self,
        run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
        *,
        batch_size: int = _BATCH_SIZE,
    ) -> None:
        self._run = run
        self._batch_size = batch_size

    def _graphql(
        self,
        query: str,
        variables: dict[str, object],
    ) -> dict[str, object]:
        payload = json.dumps({"query": query, "variables": variables})
        proc = self._run(
            ["gh", "api", "graphql", "--input", "-"],
            input=payload,
            text=True,
            capture_output=True,
            env=_gh_env(),
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"gh api graphql failed: {proc.stderr.strip()}")
        parsed = cast(dict[str, object], json.loads(proc.stdout))
        if parsed.get("errors"):
            raise RuntimeError(f"GraphQL errors: {parsed['errors']}")
        return cast(dict[str, object], parsed["data"])

    def repo_metadata(self, repo: str) -> RepoMetadata:
        owner, name = _split_repo(repo)
        data = self._graphql(_REPO_META_QUERY, {"owner": owner, "name": name})
        repo_obj = cast(dict[str, object], data["repository"])
        labels_conn = cast(dict[str, object], repo_obj["labels"])
        nodes = cast(list[dict[str, object]], labels_conn["nodes"])
        label_ids = {str(n["name"]): str(n["id"]) for n in nodes}
        return RepoMetadata(repo_id=str(repo_obj["id"]), label_ids=label_ids)

    def list_existing_issues(self, repo: str) -> tuple[ExistingIssue, ...]:
        owner, name = _split_repo(repo)
        cursor: str | None = None
        issues: list[ExistingIssue] = []
        while True:
            data = self._graphql(
                _LIST_ISSUES_QUERY,
                {"owner": owner, "name": name, "cursor": cursor},
            )
            repo_obj = cast(dict[str, object], data["repository"])
            conn = cast(dict[str, object], repo_obj["issues"])
            for node in cast(list[dict[str, object]], conn["nodes"]):
                issues.append(
                    ExistingIssue(
                        number=int(cast(int, node["number"])),
                        node_id=str(node["id"]),
                        title=str(node["title"]),
                        body=str(node.get("body") or ""),
                    )
                )
            page_info = cast(dict[str, object], conn["pageInfo"])
            if not page_info.get("hasNextPage"):
                break
            cursor = str(page_info["endCursor"])
        return tuple(issues)

    def create_issues_batch(
        self,
        repo_id: str,
        specs: Sequence[CreateIssueSpec],
    ) -> tuple[CreatedIssue, ...]:
        created: list[CreatedIssue] = []
        for start in range(0, len(specs), self._batch_size):
            chunk = specs[start : start + self._batch_size]
            created.extend(self._create_chunk(repo_id, chunk))
        return tuple(created)

    def _create_chunk(
        self,
        repo_id: str,
        chunk: Sequence[CreateIssueSpec],
    ) -> list[CreatedIssue]:
        var_decls: list[str] = []
        mutations: list[str] = []
        variables: dict[str, object] = {}
        for idx, spec in enumerate(chunk):
            var_decls.append(f"$in{idx}: CreateIssueInput!")
            mutations.append(f"c{idx}: createIssue(input: $in{idx}) {{ issue {{ number id }} }}")
            item: dict[str, object] = {
                "repositoryId": repo_id,
                "title": spec.title,
                "body": spec.body,
            }
            if spec.label_ids:
                item["labelIds"] = list(spec.label_ids)
            variables[f"in{idx}"] = item
        query = f"mutation({', '.join(var_decls)}) {{\n" + "\n".join(mutations) + "\n}"
        data = self._graphql(query, variables)
        results: list[CreatedIssue] = []
        for idx in range(len(chunk)):
            entry = cast(dict[str, object], data[f"c{idx}"])
            issue = cast(dict[str, object], entry["issue"])
            results.append(
                CreatedIssue(number=int(cast(int, issue["number"])), node_id=str(issue["id"]))
            )
        return results

    def update_issues_batch(self, updates: Sequence[UpdateIssueSpec]) -> None:
        for start in range(0, len(updates), self._batch_size):
            chunk = updates[start : start + self._batch_size]
            self._update_chunk(chunk)

    def _update_chunk(self, chunk: Sequence[UpdateIssueSpec]) -> None:
        var_decls: list[str] = []
        mutations: list[str] = []
        variables: dict[str, object] = {}
        for idx, upd in enumerate(chunk):
            var_decls.append(f"$in{idx}: UpdateIssueInput!")
            mutations.append(f"u{idx}: updateIssue(input: $in{idx}) {{ issue {{ id }} }}")
            variables[f"in{idx}"] = {"id": upd.node_id, "body": upd.body}
        query = f"mutation({', '.join(var_decls)}) {{\n" + "\n".join(mutations) + "\n}"
        self._graphql(query, variables)
