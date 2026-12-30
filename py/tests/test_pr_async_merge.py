"""Behavior tests for asynchronous PR merge over GitHub's merge-async REST API."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field

import pytest

from tau.adapters.gh_pr import SubprocessGh
from tau.app.pr import merge
from tau.domain.attack_lenses import FalsificationEvidence
from tau.domain.verdict_record import (
    VERDICT_RECORD_VERSION,
    Axis12Check,
    ModelEvidenceChecklist,
    VerdictRecord,
    pr_body_digest,
    render_verdict_record_block,
)
from tau.testing.fakes.git import FakeGit

SHA_BOTTOM = "a" * 40
SHA_TOP = "b" * 40
NO_GIT = FakeGit(())


_PR_BODY = (
    "As a **maintainer**, I can **merge stacks asynchronously**, "
    "so that **stacked PRs land cleanly**.\n\n"
    "## Verification\n\n- **Passing checks (Green):** `mise run check`\n\n"
    "## Defenses\n\n- Defense: none added\n\n"
    "## Principles Cited\n\n- **Prove It Works:** tested end-to-end.\n"
)


def _verdict_summary(pr_num: int, sha: str) -> str:
    return "Reviewer: e0da-review[bot]\n\n" + render_verdict_record_block(
        VerdictRecord(
            schema_version=VERDICT_RECORD_VERSION,
            pr_number=pr_num,
            head_sha=sha,
            reviewer="e0da-review[bot]",
            reviewer_harness="cold-review",
            verdict="APPROVE",
            pr_body_sha256=pr_body_digest(_PR_BODY),
            axis_1_2=Axis12Check(checked=True, summary="Checked."),
            model_evidence_checklist=ModelEvidenceChecklist(
                model_checked=True,
                tests_verified=True,
                negative_controls_verified=True,
            ),
            axis_3_falsification=FalsificationEvidence(verdict="pass"),
            unresolved_blockers=0,
        )
    )


def _view_payload(pr_num: int) -> dict[str, object]:
    sha = SHA_BOTTOM if pr_num == 481 else SHA_TOP
    return {
        "author": {"login": "alice"},
        "baseRefName": "main" if pr_num == 481 else "branch-1",
        "baseRefOid": "0" * 40,
        "body": _PR_BODY,
        "commits": [{"oid": sha}],
        "files": [],
        "headRefName": "branch-1" if pr_num == 481 else "branch-2",
        "headRefOid": sha,
        "isDraft": False,
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "CLEAN",
        "reviewDecision": "APPROVED",
        "reviews": [
            {
                "author": {"login": "e0da-review[bot]"},
                "state": "COMMENTED",
                "body": _verdict_summary(pr_num, sha),
                "commit": {"oid": sha},
                "submittedAt": "2026-12-17T01:00:05Z",
            }
        ],
        "state": "OPEN",
    }


def _threads_payload() -> dict[str, object]:
    return {
        "data": {
            "repository": {
                "pullRequest": {
                    "reviewThreads": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [],
                    }
                }
            }
        }
    }


def _extract_sha(args: list[str]) -> str:
    for i, arg in enumerate(args):
        if arg == "-f" and i + 1 < len(args) and args[i + 1].startswith("sha="):
            return args[i + 1].removeprefix("sha=")
    return ""


@dataclass
class FakeAsyncForge:
    """Fake `gh` CLI that rejects GraphQL `gh pr merge` for stack members and serves merge-async."""

    stack_members: set[int] = field(default_factory=lambda: {481, 482})
    put_responses: dict[int, tuple[int, str, str]] = field(default_factory=dict)
    poll_sequences: dict[str, list[tuple[int, str, str]]] = field(default_factory=dict)
    calls: list[list[str]] = field(default_factory=list)
    merged_order: list[tuple[int, str]] = field(default_factory=list)

    def _handle_gh_pr_merge(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        if int(args[3]) in self.stack_members:
            return subprocess.CompletedProcess(
                args,
                1,
                stdout="",
                stderr=(
                    "GraphQL: This pull request is part of a stack and must be merged "
                    "using the asynchronous merge REST API"
                ),
            )
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    def _handle_paginate(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        path = args[3]
        if path.startswith("repos/{owner}/{repo}/pulls?state=open"):
            items = [
                {
                    "number": 481,
                    "head": {"ref": "branch-1", "repo": {"full_name": "e0da/tau"}},
                    "base": {"ref": "main", "repo": {"full_name": "e0da/tau"}},
                },
                {
                    "number": 482,
                    "head": {"ref": "branch-2", "repo": {"full_name": "e0da/tau"}},
                    "base": {"ref": "branch-1", "repo": {"full_name": "e0da/tau"}},
                },
            ]
            return subprocess.CompletedProcess(
                args, 0, stdout="\n".join(json.dumps(i) for i in items), stderr=""
            )
        if "/commits/" in path and "/check-runs?per_page=100" in path:
            pr_num, sha = (481, SHA_BOTTOM) if SHA_BOTTOM in path else (482, SHA_TOP)
            checks = [
                {
                    "id": 1,
                    "name": "Repo Checks",
                    "head_sha": sha,
                    "status": "completed",
                    "conclusion": "success",
                    "started_at": "2026-12-17T01:00:00Z",
                    "completed_at": "2026-12-17T01:01:00Z",
                    "app": {"id": 15368, "slug": "github-actions", "name": "GitHub Actions"},
                },
                {
                    "id": 2,
                    "name": "tau / review",
                    "head_sha": sha,
                    "status": "completed",
                    "conclusion": "success",
                    "started_at": "2026-12-17T01:00:00Z",
                    "completed_at": "2026-12-17T01:00:05Z",
                    "app": {"id": 999001, "slug": "e0da-review", "name": "e0da-review"},
                    "output": {"summary": _verdict_summary(pr_num, sha)},
                },
            ]
            return subprocess.CompletedProcess(
                args, 0, stdout="\n".join(json.dumps(c) for c in checks), stderr=""
            )
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    def _handle_put_merge(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        pr_num = int(args[4].split("/pulls/")[1].split("/")[0])
        if pr_num in self.put_responses:
            rc, out, err = self.put_responses[pr_num]
            return subprocess.CompletedProcess(args, rc, stdout=out, stderr=err)
        self.merged_order.append((pr_num, _extract_sha(args)))
        return subprocess.CompletedProcess(
            args, 0, stdout=json.dumps({"uuid": f"uuid-{pr_num}", "status": "pending"}), stderr=""
        )

    def _handle_poll_merge(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        uuid = args[2].rsplit("/merge-async/", 1)[1]
        seq = self.poll_sequences.get(uuid)
        if seq:
            rc, out, err = seq.pop(0)
            return subprocess.CompletedProcess(args, rc, stdout=out, stderr=err)
        return subprocess.CompletedProcess(
            args, 0, stdout=json.dumps({"uuid": uuid, "status": "merged"}), stderr=""
        )

    def __call__(
        self,
        args: list[str],
        *,
        text: bool = True,
        capture_output: bool = True,
        env: dict[str, str] | None = None,
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        prefix = tuple(args[:3])
        if prefix == ("gh", "pr", "merge"):
            return self._handle_gh_pr_merge(args)
        if prefix == ("gh", "pr", "view"):
            return subprocess.CompletedProcess(
                args, 0, stdout=json.dumps(_view_payload(int(args[3]))), stderr=""
            )
        if prefix == ("gh", "api", "graphql"):
            return subprocess.CompletedProcess(
                args, 0, stdout=json.dumps(_threads_payload()), stderr=""
            )
        return self._handle_api(args)

    def _handle_branch_rules(self, args: list[str]) -> subprocess.CompletedProcess[str] | None:
        if args[:2] == ["gh", "api"] and "/rules/branches/" in args[2]:
            return subprocess.CompletedProcess(args, 0, stdout="[]", stderr="")
        if args[:2] == ["gh", "api"] and "/protection/required_status_checks" in args[2]:
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="HTTP 403: Forbidden")
        return None

    def _handle_api(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        if args[:3] == ["gh", "api", "--paginate"]:
            return self._handle_paginate(args)
        if args[:4] == ["gh", "api", "-X", "PUT"] and args[4].endswith("/merge-async"):
            return self._handle_put_merge(args)
        if args[:2] == ["gh", "api"] and "/merge-async/" in args[2]:
            return self._handle_poll_merge(args)
        if (rules_resp := self._handle_branch_rules(args)) is not None:
            return rules_resp
        raise AssertionError(f"Unexpected gh invocation: {args}")


def test_merge_stack_uses_async_rest_api_and_never_graphql() -> None:
    """Given an approved 2-PR stack where GraphQL merge is rejected,
    When `tau pr merge 482` runs,
    Then both PRs merge bottom-up via PUT .../merge-async and poll GET .../merge-async/{uuid}."""
    forge = FakeAsyncForge(
        poll_sequences={
            "uuid-481": [
                (0, json.dumps({"uuid": "uuid-481", "status": "pending"}), ""),
                (0, json.dumps({"uuid": "uuid-481", "status": "merged"}), ""),
            ],
            "uuid-482": [
                (0, json.dumps({"uuid": "uuid-482", "status": "merged"}), ""),
            ],
        }
    )
    sleeps: list[float] = []
    gh = SubprocessGh(run=forge, sleep=sleeps.append)

    rc = merge(482, gh=gh, git=NO_GIT)

    assert rc == 0
    assert forge.merged_order == [(481, SHA_BOTTOM), (482, SHA_TOP)]
    assert not any(c[:3] == ["gh", "pr", "merge"] for c in forge.calls)
    assert len(sleeps) == 1


def test_merge_pr_succeeds_immediately_when_already_merged_or_enqueued() -> None:
    forge = FakeAsyncForge(
        put_responses={
            481: (0, json.dumps({"status": "merged"}), ""),
            482: (0, json.dumps({"status": "enqueued"}), ""),
        }
    )
    gh = SubprocessGh(run=forge, sleep=lambda _: None)

    assert gh.merge_pr(481, head_sha=SHA_BOTTOM) == 0
    assert gh.merge_pr(482, head_sha=SHA_TOP) == 0
    assert not any("/merge-async/" in " ".join(c) for c in forge.calls)


def test_merge_pr_fails_when_async_status_is_failed(capsys: pytest.CaptureFixture[str]) -> None:
    forge = FakeAsyncForge(
        poll_sequences={
            "uuid-481": [
                (
                    0,
                    json.dumps(
                        {
                            "uuid": "uuid-481",
                            "status": "failed",
                            "failure_message": "Head branch was modified",
                        }
                    ),
                    "",
                )
            ]
        }
    )
    gh = SubprocessGh(run=forge, sleep=lambda _: None)

    rc = gh.merge_pr(481, head_sha=SHA_BOTTOM)

    assert rc == 1
    assert "Head branch was modified" in capsys.readouterr().err


def test_merge_pr_propagates_put_error(capsys: pytest.CaptureFixture[str]) -> None:
    forge = FakeAsyncForge(
        put_responses={
            481: (1, "", "gh: HTTP 409 Conflict: Head SHA mismatch"),
        }
    )
    gh = SubprocessGh(run=forge, sleep=lambda _: None)

    rc = gh.merge_pr(481, head_sha=SHA_BOTTOM)

    assert rc == 1
    assert "409 Conflict" in capsys.readouterr().err


def test_merge_pr_times_out_when_pending_never_resolves(capsys: pytest.CaptureFixture[str]) -> None:
    pending = (0, json.dumps({"uuid": "uuid-481", "status": "pending"}), "")
    forge = FakeAsyncForge(poll_sequences={"uuid-481": [pending] * 5})
    sleeps: list[float] = []
    gh = SubprocessGh(run=forge, sleep=sleeps.append, max_merge_polls=3)

    rc = gh.merge_pr(481, head_sha=SHA_BOTTOM)

    assert rc == 1
    assert "timed out" in capsys.readouterr().err.lower()
    assert len(sleeps) == 3
