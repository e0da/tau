"""Tests for `tau pr review create` App-authenticated PR review posting (#420)."""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

from tau.adapters.gh_pr_review import GhPrReviews
from tau.app.pr import review as pr_review
from tau.entrypoints.cli import main as cli_main


class _FakePoster:
    def __init__(self, rc: int = 0) -> None:
        self.rc = rc
        self.calls: list[dict[str, Any]] = []

    def create(
        self,
        repo: str,
        pr_number: int,
        *,
        token: str,
        commit_id: str,
        event: str,
        body: str,
    ) -> int:
        self.calls.append(
            {
                "repo": repo,
                "pr_number": pr_number,
                "token": token,
                "commit_id": commit_id,
                "event": event,
                "body": body,
            }
        )
        return self.rc


def test_pr_review_create_fails_loudly_when_app_token_missing(capsys: Any) -> None:
    poster = _FakePoster()
    checks = _FakeChecks()
    ports = pr_review.ReviewPorts(reviews=poster, token=lambda: None, checks=checks)

    rc = pr_review.create(
        repo="e0da/tau",
        pr_number=420,
        commit_id="abc1234",
        event="APPROVE",
        body="LGTM",
        as_check_run=True,
        ports=ports,
    )

    assert rc == pr_review.AUTH_REQUIRED_EXIT
    assert poster.calls == []
    assert checks.calls == []
    assert "broker unset or denied request" in capsys.readouterr().err


def test_pr_review_create_rejects_invalid_event() -> None:
    poster = _FakePoster()
    ports = pr_review.ReviewPorts(reviews=poster, token=lambda: "app-tok")

    with pytest.raises(ValueError, match="Unsupported review event"):
        pr_review.create(
            repo="e0da/tau",
            pr_number=420,
            commit_id="abc1234",
            event="LGTM",
            ports=ports,
        )


def test_pr_review_create_posts_with_app_token(capsys: Any) -> None:
    poster = _FakePoster()
    tok = "ghs_" + "app_tok"
    ports = pr_review.ReviewPorts(reviews=poster, token=lambda: tok)

    rc = pr_review.create(
        repo="e0da/tau",
        pr_number=420,
        commit_id="abc1234",
        event="REQUEST_CHANGES",
        body="Looks clean.",
        ports=ports,
    )

    assert rc == 0
    assert "Posted PR review (REQUEST_CHANGES) on e0da/tau#420@abc1234" in capsys.readouterr().out
    assert poster.calls == [
        {
            "repo": "e0da/tau",
            "pr_number": 420,
            "token": tok,
            "commit_id": "abc1234",
            "event": "REQUEST_CHANGES",
            "body": "Looks clean.",
        }
    ]


def test_gh_pr_reviews_passes_gh_token_and_commit_id() -> None:
    seen: list[tuple[list[str], dict[str, str]]] = []
    tok = "ghs_" + "test_val"

    def _fake_run(argv: list[str], *, env: dict[str, str], **kwargs: Any) -> Any:
        del kwargs
        seen.append((argv, env))
        return subprocess.CompletedProcess(argv, 0, stdout="{}", stderr="")

    poster = GhPrReviews(run=_fake_run)
    rc = poster.create(
        "e0da/tau",
        420,
        token=tok,
        commit_id="deadbeef",
        event="APPROVE",
        body="Approved",
    )

    assert rc == 0
    assert len(seen) == 1
    argv, env = seen[0]
    assert argv[:5] == ["gh", "api", "-X", "POST", "repos/e0da/tau/pulls/420/reviews"]
    assert "commit_id=deadbeef" in argv
    assert "event=APPROVE" in argv
    assert "body=Approved" in argv
    assert env["GH_TOKEN"] == tok


def test_cli_pr_review_create_exits_auth_required_without_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau import composition

    poster = _FakePoster()

    def _fake_ports(*, repo: str | None = None) -> pr_review.ReviewPorts:
        del repo
        return pr_review.ReviewPorts(reviews=poster, token=lambda: None)

    monkeypatch.setattr(composition, "pr_review_ports", _fake_ports)

    with pytest.raises(SystemExit) as exc_info:
        cli_main(
            [
                "pr",
                "review",
                "create",
                "--repo",
                "e0da/tau",
                "--pr",
                "420",
                "--commit-id",
                "abc1234",
                "--event",
                "APPROVE",
                "--check-run",
                "--body",
                "ok",
            ]
        )

    assert exc_info.value.code == pr_review.AUTH_REQUIRED_EXIT
    assert poster.calls == []


class _FakeChecks:
    def __init__(self, rc: int = 0) -> None:
        self.rc = rc
        self.calls: list[dict[str, Any]] = []

    def create(self, repo: str, *, token: str, fields: dict[str, str]) -> int:
        self.calls.append({"repo": repo, "token": token, "fields": fields})
        return self.rc

    def runs(
        self,
        repo: str,
        *,
        ref: str,
        name: str,
        token: str,
        since: Any,
    ) -> list[Any]:
        del repo, ref, name, token, since
        return []


def test_pr_review_create_check_run_prints_confirmation_and_truncates_sha(capsys: Any) -> None:
    sha = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
    poster = _FakePoster()
    checks = _FakeChecks()
    ports = pr_review.ReviewPorts(reviews=poster, token=lambda: "app-tok", checks=checks)

    rc = pr_review.create(
        repo="e0da/tau",
        pr_number=693,
        commit_id=sha,
        event="APPROVE",
        body="Looks good.",
        as_check_run=True,
        authority_mode="three_principal",
        ports=ports,
    )
    assert rc == 0
    assert (
        "Posted check-run 'tau / review' (conclusion=success) on e0da/tau@a1b2c3d4e5f6"
        in capsys.readouterr().out
    )

    rc2 = pr_review.create(
        repo="e0da/tau",
        pr_number=693,
        commit_id=sha,
        event="REQUEST_CHANGES",
        body="Needs fix.",
        as_check_run=True,
        authority_mode="three_principal",
        ports=ports,
    )
    assert rc2 == 0
    out2 = capsys.readouterr().out
    assert "Posted PR review (REQUEST_CHANGES) on e0da/tau#693@a1b2c3d4e5f6" in out2
    assert "Posted check-run 'tau / review' (conclusion=failure) on e0da/tau@a1b2c3d4e5f6" in out2


def test_pr_review_create_failure_prints_nothing_to_stdout(capsys: Any) -> None:
    poster = _FakePoster(rc=1)
    checks = _FakeChecks(rc=1)
    ports = pr_review.ReviewPorts(reviews=poster, token=lambda: "app-tok", checks=checks)

    assert (
        pr_review.create(
            repo="e0da/tau",
            pr_number=693,
            commit_id="deadbeef12345678",
            event="APPROVE",
            body="LGTM",
            ports=ports,
        )
        == 1
    )
    assert (
        pr_review.create(
            repo="e0da/tau",
            pr_number=693,
            commit_id="deadbeef12345678",
            event="APPROVE",
            body="LGTM",
            as_check_run=True,
            authority_mode="three_principal",
            ports=ports,
        )
        == 1
    )
    assert capsys.readouterr().out == ""
