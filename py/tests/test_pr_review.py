"""Tests for `tau pr review create` App-authenticated PR review posting (#420)."""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

from tau.adapters.gh_pr_review import GhPrReviews
from tau.app.pr import review as pr_review
from tau.domain.attack_lenses import FalsificationEvidence
from tau.domain.verdict_record import (
    VERDICT_RECORD_VERSION,
    Axis12Check,
    ModelEvidenceChecklist,
    VerdictRecord,
    pr_body_digest,
    render_verdict_record_block,
)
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


_TEST_HEAD_SHA = "a" * 40


def _valid_approve_body(pr_number: int = 420, head_sha: str = _TEST_HEAD_SHA) -> str:
    return render_verdict_record_block(
        VerdictRecord(
            schema_version=VERDICT_RECORD_VERSION,
            pr_number=pr_number,
            head_sha=head_sha,
            reviewer="e0da-review[bot]",
            reviewer_harness="cold-review",
            verdict="APPROVE",
            pr_body_sha256=pr_body_digest("PR body"),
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


def test_pr_review_create_fails_loudly_when_app_token_missing(capsys: Any) -> None:
    poster = _FakePoster()
    checks = _FakeChecks()
    ports = pr_review.ReviewPorts(reviews=poster, token=lambda: None, checks=checks)

    rc = pr_review.create(
        repo="e0da/tau",
        pr_number=420,
        commit_id=_TEST_HEAD_SHA,
        event="APPROVE",
        body=_valid_approve_body(),
        as_check_run=True,
        ports=ports,
    )

    assert rc == pr_review.AUTH_REQUIRED_EXIT
    assert poster.calls == []
    assert checks.calls == []
    assert "broker unset or blank token" in capsys.readouterr().err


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
    from tau.contracts.pr import PullRequest

    poster = _FakePoster()

    class _FakeForge:
        def view_pr(self, pr_number: int) -> PullRequest:
            del pr_number
            return PullRequest(
                author_login="e0da-tau[bot]",
                head_ref_oid=_TEST_HEAD_SHA,
                body="PR body",
                files=(),
            )

    def _fake_ports(*, repo: str | None = None) -> pr_review.ReviewPorts:
        del repo
        return pr_review.ReviewPorts(reviews=poster, token=lambda: None)

    def _fake_forge(*, repo: str | None = None, authority_mode: str | None = None) -> _FakeForge:
        del repo, authority_mode
        return _FakeForge()

    monkeypatch.setattr(composition, "pr_review_ports", _fake_ports)
    monkeypatch.setattr(composition, "pr_forge", _fake_forge)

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
                _TEST_HEAD_SHA,
                "--event",
                "APPROVE",
                "--check-run",
                "--body",
                _valid_approve_body(),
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


@pytest.mark.parametrize(
    ("authority_mode", "as_check_run", "native_event"),
    [("three_principal", True, "COMMENT"), ("review_quorum", False, "APPROVE")],
)
@pytest.mark.parametrize(
    ("header", "diagnostic"),
    [("", "on line 1"), ("Reviewer: another-model\n\n", "'another-model' does not match")],
)
def test_pr_review_create_checks_reviewer_attribution_before_publishing(
    authority_mode: str,
    as_check_run: bool,
    native_event: str,
    header: str,
    diagnostic: str,
    capsys: Any,
) -> None:
    poster = _FakePoster()
    checks = _FakeChecks()
    ports = pr_review.ReviewPorts(reviews=poster, token=lambda: "app-tok", checks=checks)
    verdict = _valid_approve_body()

    rc = pr_review.create(
        repo="e0da/tau",
        pr_number=420,
        commit_id=_TEST_HEAD_SHA,
        event="APPROVE",
        body=header + verdict,
        authority_mode=authority_mode,
        as_check_run=as_check_run,
        ports=ports,
    )
    assert (rc, poster.calls, checks.calls) == (1, [], [])
    error = capsys.readouterr().err
    assert diagnostic in error
    assert "verdict record reviewer 'e0da-review[bot]'" in error

    body = "Reviewer: e0da-review[bot]\n\n" + verdict
    rc = pr_review.create(
        repo="e0da/tau",
        pr_number=420,
        commit_id=_TEST_HEAD_SHA,
        event="APPROVE",
        body=body,
        authority_mode=authority_mode,
        as_check_run=as_check_run,
        ports=ports,
    )
    assert rc == 0
    assert [(call["event"], call["body"]) for call in poster.calls] == [(native_event, body)]
    assert [call["fields"]["output[summary]"] for call in checks.calls] == (
        [body] if as_check_run else []
    )


def test_pr_review_create_check_run_prints_confirmation_and_truncates_sha(capsys: Any) -> None:
    sha = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
    poster = _FakePoster()
    checks = _FakeChecks()
    ports = pr_review.ReviewPorts(reviews=poster, token=lambda: "app-tok", checks=checks)
    record_body = "Reviewer: e0da-review[bot]\n\n" + render_verdict_record_block(
        VerdictRecord(
            schema_version=VERDICT_RECORD_VERSION,
            pr_number=693,
            head_sha=sha,
            reviewer="e0da-review[bot]",
            reviewer_harness="gemini",
            verdict="APPROVE",
            pr_body_sha256=pr_body_digest(""),
            axis_1_2=Axis12Check(checked=True, summary="Verified changes."),
            model_evidence_checklist=ModelEvidenceChecklist(True, True, True),
            axis_3_falsification=FalsificationEvidence(verdict="pass"),
            unresolved_blockers=0,
        )
    )

    rc = pr_review.create(
        repo="e0da/tau",
        pr_number=693,
        commit_id=sha,
        event="APPROVE",
        body=record_body,
        as_check_run=True,
        authority_mode="three_principal",
        ports=ports,
    )
    assert rc == 0
    out1 = capsys.readouterr().out
    assert "Posted PR review (COMMENT) on e0da/tau#693@a1b2c3d4e5f6" in out1
    assert "Posted check-run 'tau / review' (conclusion=success) on e0da/tau@a1b2c3d4e5f6" in out1
    assert len(poster.calls) == 1
    assert poster.calls[0]["event"] == "COMMENT"
    assert poster.calls[0]["body"] == record_body
    assert len(checks.calls) == 1
    assert checks.calls[0]["fields"]["conclusion"] == "success"
    assert checks.calls[0]["fields"]["output[summary]"] == record_body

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


def test_pr_review_create_approve_check_run_skips_check_when_comment_review_fails() -> None:
    """#840: if posting the visible COMMENT review fails, never post a check-run-only success."""
    poster = _FakePoster(rc=1)
    checks = _FakeChecks(rc=0)
    ports = pr_review.ReviewPorts(reviews=poster, token=lambda: "app-tok", checks=checks)
    body = "Reviewer: e0da-review[bot]\n\n" + _valid_approve_body(pr_number=840)

    rc = pr_review.create(
        repo="e0da/tau",
        pr_number=840,
        commit_id=_TEST_HEAD_SHA,
        event="APPROVE",
        body=body,
        as_check_run=True,
        authority_mode="three_principal",
        ports=ports,
    )

    assert rc == 1
    assert len(poster.calls) == 1
    assert poster.calls[0]["event"] == "COMMENT"
    assert checks.calls == []
