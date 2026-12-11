from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tau.adapters.gh_pr import SubprocessGh
from tau.app.pr.context import get, render
from tau.contracts.pr import PRCheck, PRContextError, PRPayload
from tau.domain.pr_context import parse_repo
from tau.domain.pr_context import render as render_domain
from tau.entrypoints.cli import main

Json = dict[str, object]


def _page(nodes: list[Json], *, more: bool = False) -> Json:
    return {"pageInfo": {"hasNextPage": more}, "nodes": nodes}


def _comment(login: str | None, at: str, body: str) -> Json:
    author = {"login": login} if login is not None else None
    return {"author": author, "createdAt": at, "body": body}


def _pr(**overrides: object) -> PRPayload:
    pr: Json = {
        "number": 12345,
        "title": "feat: a field",
        "state": "OPEN",
        "isInMergeQueue": True,
        "reviewDecision": "APPROVED",
        "body": "Body text.",
        "reviews": _page(
            [
                {
                    **_comment("alice", "2026-12-08T16:49:00Z", "Nothing blocking."),
                    "state": "APPROVED",
                },
                {
                    **_comment("reviewer-bot", "2026-12-08T17:43:24Z", "[BLOCK] PR template"),
                    "state": "COMMENTED",
                },
            ]
        ),
        "reviewThreads": _page(
            [
                {
                    "isResolved": True,
                    "isOutdated": False,
                    "path": "a.py",
                    "line": 1,
                    "comments": _page([_comment("bot", "2026-12-08T06:00:00Z", "old and fixed")]),
                },
                {
                    "isResolved": False,
                    "isOutdated": True,
                    "path": "b.py",
                    "line": 51,
                    "comments": _page(
                        [
                            _comment("reviewer-bot", "2026-12-08T17:43:19Z", "docstring gap"),
                            _comment("e0da", "2026-12-08T17:50:00Z", "Fixed upstack"),
                        ]
                    ),
                },
            ]
        ),
        "comments": _page([_comment("e0da", "2026-12-08T02:51:26Z", "On the script note")]),
    }
    pr.update(overrides)
    return {"data": {"repository": {"pullRequest": pr}}}


class FakeReviewContext:
    def __init__(self, payload: PRPayload, checks: list[PRCheck]) -> None:
        self.payload = payload
        self.checks = checks
        self.calls: list[tuple[str, int]] = []

    def pr_context_graphql(self, repo: str, pr_number: int) -> PRPayload:
        self.calls.append((repo, pr_number))
        return self.payload

    def pr_checks(self, repo: str, pr_number: int) -> list[PRCheck]:
        return self.checks


def test_every_review_unresolved_thread_comment_and_unpassed_check_is_printed_whole() -> None:
    checks = [
        PRCheck("lint", "pass", "https://example/lint"),
        PRCheck("optional", "skipping", "https://example/opt"),
        PRCheck("unit", "fail", "https://example/unit"),
        PRCheck("e2e", "pending", "https://example/e2e"),
    ]
    out = render_domain(_pr(), checks)

    for text in (
        "# PR 12345: feat: a field",
        "OPEN, in merge queue, review decision APPROVED",
        "Body text.",
        "Nothing blocking.",
        "[BLOCK] PR template",
        "### b.py:51 (outdated)",
        "docstring gap",
        "Fixed upstack",
        "On the script note",
        "## Checks not passed (2)",
        "- fail unit https://example/unit",
        "- pending e2e https://example/e2e",
    ):
        assert text in out
    assert "lint" not in out
    assert "optional" not in out
    assert "old and fixed" not in out
    assert "1 resolved thread(s) not shown" in out


def test_empty_fields_deleted_author_and_checks_not_fetched() -> None:
    payload = _pr(
        isInMergeQueue=False,
        reviewDecision=None,
        body="",
        reviews=_page([{**_comment(None, "2026-12-08T00:00:00Z", ""), "state": "COMMENTED"}]),
        reviewThreads=_page([]),
        comments=_page([]),
    )
    out = render(payload, None)

    assert "OPEN, review decision None\n" in out
    assert "## Body\n(empty)\n" in out
    assert "[ghost 2026-12-08T00:00:00Z] COMMENTED\n(no body)\n" in out
    assert out.endswith("## Checks not fetched (--from-json)\n")


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("reviews", _page([], more=True), "reviews"),
        ("reviewThreads", _page([], more=True), "reviewThreads"),
        ("comments", _page([], more=True), "comments"),
        (
            "reviewThreads",
            _page(
                [
                    {
                        "isResolved": False,
                        "isOutdated": False,
                        "path": "x.py",
                        "line": 9,
                        "comments": _page([], more=True),
                    }
                ]
            ),
            "thread on x.py",
        ),
    ],
)
def test_a_truncated_list_raises_without_partial_output(
    field: str, value: object, expected: str
) -> None:
    with pytest.raises(PRContextError, match=expected):
        render_domain(_pr(**{field: value}), None)


@pytest.mark.parametrize("bad", ["", "noslash", "/name", "owner/", "a/b/c"])
def test_parse_repo_rejects_malformed_owner_repo(bad: str) -> None:
    with pytest.raises(ValueError, match="owner/repo"):
        parse_repo(bad)


def test_app_get_fetches_graphql_and_checks_through_port() -> None:
    fake = FakeReviewContext(_pr(), [PRCheck("ci", "fail", "https://example/ci")])
    out = get("e0da/tau", 12345, review_context=fake)

    assert fake.calls == [("e0da/tau", 12345)]
    assert "- fail ci https://example/ci" in out


def test_gh_driver_fetches_context_graphql_and_checks() -> None:
    seen: list[list[str]] = []

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        if argv[1] == "api":
            return subprocess.CompletedProcess(argv, 0, json.dumps(_pr()), "")
        return subprocess.CompletedProcess(
            argv,
            1,
            json.dumps([{"name": "ci", "bucket": "fail", "link": "https://example/ci"}]),
            "",
        )

    gh = SubprocessGh(run)
    payload = gh.pr_context_graphql("e0da/tau", 42)
    checks = gh.pr_checks("e0da/tau", 42)

    assert payload["data"] is not None
    assert checks == [PRCheck("ci", "fail", "https://example/ci")]
    assert "owner=e0da" in seen[0] and "name=tau" in seen[0] and "number=42" in seen[0]
    assert seen[1][:6] == ["gh", "pr", "checks", "42", "-R", "e0da/tau"]


def test_gh_driver_refuses_empty_checks_output() -> None:
    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 1, "", "no checks reported")

    with pytest.raises(PRContextError, match="no checks reported"):
        SubprocessGh(run).pr_checks("e0da/tau", 42)


def test_cli_from_json_renders_saved_payload_and_refuses_truncation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "pr.json"
    source.write_text(json.dumps(_pr()), encoding="utf-8")

    with pytest.raises(SystemExit) as ok:
        main(["pr", "context", "get", "--from-json", str(source)])
    assert ok.value.code == 0
    stdout = capsys.readouterr().out
    assert "# PR 12345: feat: a field" in stdout
    assert "## Checks not fetched (--from-json)" in stdout

    source.write_text(json.dumps(_pr(comments=_page([], more=True))), encoding="utf-8")
    with pytest.raises(SystemExit) as fail:
        main(["pr", "context", "get", "--from-json", str(source)])
    assert fail.value.code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "comments" in captured.err


@pytest.mark.parametrize(
    "argv",
    [
        ["pr", "context", "get"],
        ["pr", "context", "get", "e0da/tau"],
        ["pr", "context", "get", "badrepo", "42"],
        ["pr", "context", "get", "e0da/tau", "notanint"],
        ["pr", "context", "get", "e0da/tau", "0"],
        ["pr", "context", "get", "--from-json", "/no/such/file.json"],
        ["pr", "context", "get", "e0da/tau", "42", "--from-json", "x.json"],
    ],
)
def test_cli_rejects_bad_arguments(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(argv)
    assert exc.value.code == 2
    assert capsys.readouterr().err
