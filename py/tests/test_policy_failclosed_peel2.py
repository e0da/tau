"""Controlled cutover evidence matrix and fail-closed policy tests (#772, #845)."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from tau import composition
from tau.adapters import env as env_adapter
from tau.adapters.config import config, load_config
from tau.app import pr as pr_app
from tau.app.pr import review as pr_review
from tau.app.pr import watch as pr_watch
from tau.contracts.ci import CheckRun
from tau.contracts.journal import EventStreamFn, GithubWakeEvent
from tau.contracts.pr import PullRequest, RequiredCheck, Review
from tau.domain.attack_lenses import FalsificationEvidence
from tau.domain.event_watch import should_recheck_pr_policy
from tau.domain.pr_gate import (
    DEFAULT_REVIEW_POLICY_ID,
    POLICY_CHECK_NAME,
    parse_principal_map,
    parse_principal_map_config,
)
from tau.domain.verdict_record import (
    VERDICT_RECORD_VERSION,
    Axis12Check,
    ModelEvidenceChecklist,
    VerdictRecord,
    pr_body_digest,
    render_verdict_record_block,
)
from tau.entrypoints.cli import main as cli_main
from tau.testing.fakes.git import FakeGit

HEAD_SHA = "a" * 40
OLD_SHA = "b" * 40

_VALID_PR_BODY = (
    "As a **maintainer**, I can **enforce fail-closed review policy checks**, "
    "so that **only exact-head two-tier approvals with fresh verdicts pass**.\n\n"
    "## Verification\n- uv run pytest tests/test_policy_failclosed_peel2.py\n\n"
    "## Defenses\n- `py/tau/app/pr/__init__.py`: fail-closed body and verdict freshness checks\n\n"
    "## Principles Cited\n- Prove It Works\n"
)

_EDITED_PR_BODY = (
    "As a **maintainer**, I can **enforce fail-closed review policy checks**, "
    "so that **post-approval body edits invalidate stale verdicts**.\n\n"
    "## Verification\n- uv run pytest tests/test_policy_failclosed_peel2.py\n\n"
    "## Defenses\n- `py/tau/app/pr/__init__.py`: fail-closed body and verdict freshness checks\n\n"
    "## Principles Cited\n- Prove It Works\n"
)

_PRINCIPAL_MAP: dict[str, str] = {
    "e0da-tau[bot]": "principal.integrator_app",
    "e0da-review[bot]": "principal.reviewer_app",
    "maintainer": "principal.human_sovereign",
}


def _verdict_body(
    pr_number: int = 772,
    *,
    head_sha: str = HEAD_SHA,
    reviewer: str = "e0da-review[bot]",
    body: str = _VALID_PR_BODY,
) -> str:
    record = VerdictRecord(
        schema_version=VERDICT_RECORD_VERSION,
        pr_number=pr_number,
        head_sha=head_sha,
        reviewer=reviewer,
        reviewer_harness="codex",
        verdict="APPROVE",
        pr_body_sha256=pr_body_digest(body),
        axis_1_2=Axis12Check(checked=True, summary="All policy and boundary checks verified."),
        model_evidence_checklist=ModelEvidenceChecklist(
            model_checked=True,
            tests_verified=True,
            negative_controls_verified=True,
        ),
        axis_3_falsification=FalsificationEvidence(
            verdict="pass",
            hypotheses=(),
            breaks=(),
        ),
        unresolved_blockers=0,
    )
    return render_verdict_record_block(record)


def _review(
    login: str,
    state: str,
    *,
    head_sha: str = HEAD_SHA,
    submitted_at: str = "2026-12-30T10:00:00Z",
    body: str = "",
) -> dict[str, object]:
    return {
        "author": {"login": login},
        "state": state,
        "commit": {"oid": head_sha},
        "submittedAt": submitted_at,
        "body": body,
    }


def _ci_green() -> tuple[dict[str, object], ...]:
    return (
        {
            "__typename": "CheckRun",
            "name": "ci / tau CI",
            "workflowName": "CI",
            "status": "COMPLETED",
            "conclusion": "SUCCESS",
        },
    )


class _LiveMutableForge:
    """Forge stub whose current PullRequest can be mutated between webhook wakes."""

    def __init__(self, pr: PullRequest, *, slug: str = "e0da/tau") -> None:
        self.pr = pr
        self._slug = slug

    def branch_required_check_specs(self, branch: str) -> tuple[RequiredCheck, ...]:
        _ = branch
        return ()

    def view_pr(self, pr_number: int) -> PullRequest:
        _ = pr_number
        return self.pr

    def repo_slug(self) -> str:
        return self._slug

    def stack_prs(self, pr_number: int) -> list[int]:
        return [pr_number]

    def reviews(self, pr_number: int) -> list[Review]:
        _ = pr_number
        return []

    def approve(self, pr_number: int, *, head_sha: str, body: str) -> int:
        _ = (pr_number, head_sha, body)
        return 0

    def mark_ready(self, pr_number: int) -> int:
        _ = pr_number
        return 0

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        _ = (pr_number, head_sha)
        return 0


class _RecordingChecks:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def create(self, repo: str, *, token: str, fields: dict[str, str]) -> int:
        self.calls.append({"repo": repo, "token": token, "fields": dict(fields)})
        return 0

    def runs(
        self, repo: str, *, ref: str, name: str, token: str, since: datetime
    ) -> list[CheckRun]:
        _ = (repo, ref, name, token, since)
        return []


def _make_stream(events: Sequence[GithubWakeEvent]) -> EventStreamFn:
    items = list(events)

    def _stream(
        *,
        repo: str,
        events: Sequence[str] | None = None,
        since_seq: int | None = None,
        timeout_ms: int = 30_000,
        max_events: int | None = None,
    ) -> Iterator[GithubWakeEvent]:
        _ = (repo, events, since_seq, timeout_ms, max_events)
        return iter(items)

    return _stream


def _make_wake_event(
    *,
    seq: int,
    wake: str,
    event_type: str = "pull_request_review",
    pr_number: int = 772,
    body: dict[str, Any] | None = None,
) -> GithubWakeEvent:
    external_id = f"pr:e0da/tau#{pr_number}"
    return GithubWakeEvent(
        seq=seq,
        wake=wake,
        event_type=event_type,
        repo="e0da/tau",
        external_id=external_id,
        record={
            "schema_version": "1.0.0",
            "journal_seq": seq,
            "subject": {
                "visibility": "public",
                "repo": "e0da/tau",
                "kind": "github_event",
                "external_id": external_id,
            },
            "payload": {"event_type": event_type, "body": body or {}},
        },
    )


def _passing_pr() -> PullRequest:
    return PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        unresolved_threads=0,
        body=_VALID_PR_BODY,
        reviews=(
            _review(
                "e0da-review[bot]",
                "APPROVED",
                submitted_at="2026-12-30T10:00:00Z",
                body=_verdict_body(772, body=_VALID_PR_BODY),
            ),
            _review(
                "maintainer",
                "APPROVED",
                submitted_at="2026-12-30T10:05:00Z",
                body="LGTM",
            ),
        ),
        status_check_rollup=_ci_green(),
    )


def _run_policy_check(
    pr: PullRequest,
    *,
    principal_map: Mapping[str, str] | None = None,
) -> tuple[int, _RecordingChecks]:
    checks = _RecordingChecks()
    rc = pr_app.check(
        772,
        review_policy=True,
        policy_id=DEFAULT_REVIEW_POLICY_ID,
        transition="ready_to_merge",
        post_check=True,
        principal_map=_PRINCIPAL_MAP if principal_map is None else principal_map,
        as_json=True,
        repo="e0da/tau",
        gh=_LiveMutableForge(pr),
        git=FakeGit(()),
        system_model=composition.system_model(),
        checks=checks,
        token=lambda: "ghs_review_tok",
    )
    return rc, checks


# ---------------------------------------------------------------------------
# (A) Declarative pr.principal_map config + CLI wiring
# ---------------------------------------------------------------------------


def test_parse_principal_map_config_supports_table_sequence_string_and_rejects_bad_inputs() -> None:
    assert parse_principal_map_config(None) == {}
    assert parse_principal_map_config("") == {}
    assert parse_principal_map_config(
        "e0da-review[bot]=principal.reviewer_app, maintainer=principal.human_sovereign"
    ) == {
        "e0da-review[bot]": "principal.reviewer_app",
        "maintainer": "principal.human_sovereign",
    }
    assert parse_principal_map_config(
        {
            "e0da-review[bot]": "principal.reviewer_app",
            "maintainer": "principal.human_sovereign",
        }
    ) == {
        "e0da-review[bot]": "principal.reviewer_app",
        "maintainer": "principal.human_sovereign",
    }
    assert parse_principal_map_config(["e0da-review[bot]=principal.reviewer_app"]) == {
        "e0da-review[bot]": "principal.reviewer_app",
    }

    for bad in (
        123,
        {"": "principal.reviewer_app"},
        {"a": 1},
        ["missing-equals"],
        [123],
        "a=principal.1, a=principal.2",
        "a=principal.1\nA=principal.2",
        " a =principal.1, a=principal.1",
        ["maintainer=principal.1", "Maintainer=principal.2"],
        {"maintainer": "principal.1", "Maintainer": "principal.2"},
        {" a ": "principal.1", "a": "principal.2"},
    ):
        with pytest.raises(ValueError, match=r"(?i)invalid|duplicate"):
            parse_principal_map_config(bad)

    for bad_cli in (
        ["a=principal.1", "a=principal.2"],
        ["Maintainer=principal.1", "maintainer=principal.2"],
        [" a =principal.1", "a=principal.1"],
    ):
        with pytest.raises(ValueError, match=r"(?i)duplicate"):
            parse_principal_map(bad_cli)


def test_pr_principal_map_loads_from_toml_env_and_merges_cli_overrides(tmp_path: Path) -> None:
    toml_file = tmp_path / "config.toml"
    toml_file.write_text(
        '[pr.principal_map]\n"e0da-review[bot]" = "principal.reviewer_app"\n'
        'maintainer = "principal.human_sovereign"\n',
        encoding="utf-8",
    )
    loaded = load_config(config_file=toml_file)
    assert parse_principal_map_config(loaded.get("pr.principal_map")) == {
        "e0da-review[bot]": "principal.reviewer_app",
        "maintainer": "principal.human_sovereign",
    }

    with env_adapter.scope({"TAU_PR_PRINCIPAL_MAP": "e0da-review[bot]=principal.reviewer_app"}):
        assert composition.pr_principal_map() == {
            "e0da-review[bot]": "principal.reviewer_app",
        }
        assert composition.pr_principal_map(["maintainer=principal.human_sovereign"]) == {
            "e0da-review[bot]": "principal.reviewer_app",
            "maintainer": "principal.human_sovereign",
        }


def test_cli_wires_configured_principal_map_into_review_policy_ready_guard_and_watch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, object]] = []
    fake_model = object()
    fake_ports = pr_review.ReviewPorts(
        reviews=object(),  # type: ignore[arg-type]
        token=lambda: "tok",
        checks=_RecordingChecks(),
    )

    def _fake_pr_check(pr_number: int | None = None, **kwargs: object) -> int:
        calls.append({"pr_number": pr_number, **kwargs})
        return 0

    def _fake_stream(
        *,
        repo: str,
        events: Sequence[str] | None = None,
        since_seq: int | None = None,
        timeout_ms: int = 30_000,
        max_events: int | None = None,
    ) -> Iterator[GithubWakeEvent]:
        _ = (repo, events, since_seq, timeout_ms, max_events)
        return iter([_make_wake_event(seq=1, wake="check_ready", pr_number=772)])

    def _fake_review_ports(*, repo: str | None = None) -> pr_review.ReviewPorts:
        _ = repo
        return fake_ports

    monkeypatch.setattr("tau.composition.actions.pr_check", _fake_pr_check)
    monkeypatch.setattr(composition, "system_model", lambda: fake_model)
    monkeypatch.setattr(composition, "pr_review_ports", _fake_review_ports)
    monkeypatch.setattr(composition, "github_event_stream", lambda: _fake_stream)

    configured = {
        "pr": {
            "principal_map": {
                "e0da-review[bot]": "principal.reviewer_app",
                "maintainer": "principal.human_sovereign",
            }
        }
    }
    with config.scope(configured):
        with pytest.raises(SystemExit) as exc1:
            cli_main(["pr", "check", "772", "--review-policy", "--repo", "e0da/tau"])
        assert exc1.value.code == 0

        with pytest.raises(SystemExit) as exc2:
            cli_main(
                [
                    "pr",
                    "check",
                    "772",
                    "--ready-guard",
                    "--authority-mode",
                    "review_quorum",
                    "--repo",
                    "e0da/tau",
                ]
            )
        assert exc2.value.code == 0

        with pytest.raises(SystemExit) as exc3:
            cli_main(
                [
                    "pr",
                    "watch",
                    "--repo",
                    "e0da/tau",
                    "--once",
                    "--post-check",
                    "--principal-map",
                    "extra=principal.human_sovereign",
                ]
            )
        assert exc3.value.code == 0

    assert len(calls) == 3
    assert calls[0]["principal_map"] == {
        "e0da-review[bot]": "principal.reviewer_app",
        "maintainer": "principal.human_sovereign",
    }
    assert calls[1]["principal_map"] == {
        "e0da-review[bot]": "principal.reviewer_app",
        "maintainer": "principal.human_sovereign",
    }
    assert calls[2]["principal_map"] == {
        "e0da-review[bot]": "principal.reviewer_app",
        "maintainer": "principal.human_sovereign",
        "extra": "principal.human_sovereign",
    }


# ---------------------------------------------------------------------------
# (D) 7-Case Controlled Cutover Evidence Matrix
# ---------------------------------------------------------------------------


def test_cutover_case_1_bot_only_approve_denied(capsys: pytest.CaptureFixture[str]) -> None:
    pr = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        unresolved_threads=0,
        body=_VALID_PR_BODY,
        reviews=(
            _review(
                "e0da-review[bot]",
                "APPROVED",
                body=_verdict_body(772, body=_VALID_PR_BODY),
            ),
        ),
        status_check_rollup=_ci_green(),
    )
    rc, checks = _run_policy_check(pr)
    assert rc == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is False
    assert payload["check_conclusion"] == "failure"
    assert any("group.tier_2" in err for err in payload["errors"])
    assert checks.calls[0]["fields"]["name"] == POLICY_CHECK_NAME
    assert checks.calls[0]["fields"]["conclusion"] == "failure"


def test_cutover_case_2_human_only_approve_denied(capsys: pytest.CaptureFixture[str]) -> None:
    pr = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        unresolved_threads=0,
        body=_VALID_PR_BODY,
        reviews=(_review("maintainer", "APPROVED", body="LGTM"),),
        status_check_rollup=_ci_green(),
    )
    rc, checks = _run_policy_check(pr)
    assert rc == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is False
    assert any("group.tier_1" in err for err in payload["errors"])
    assert checks.calls[0]["fields"]["conclusion"] == "failure"


def test_cutover_case_3_wrong_actor_or_author_self_approval_denied(
    capsys: pytest.CaptureFixture[str],
) -> None:
    wrong_actor_pr = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        unresolved_threads=0,
        body=_VALID_PR_BODY,
        reviews=(
            _review(
                "random-bot[bot]",
                "APPROVED",
                body=_verdict_body(772, reviewer="random-bot[bot]", body=_VALID_PR_BODY),
            ),
            _review("random-human", "APPROVED", body="LGTM"),
        ),
        status_check_rollup=_ci_green(),
    )
    rc1, checks1 = _run_policy_check(wrong_actor_pr)
    assert rc1 == 1
    assert checks1.calls[0]["fields"]["conclusion"] == "failure"
    capsys.readouterr()

    self_approved_pr = PullRequest(
        author_login="maintainer",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        unresolved_threads=0,
        body=_VALID_PR_BODY,
        reviews=(
            _review(
                "e0da-review[bot]",
                "APPROVED",
                body=_verdict_body(772, body=_VALID_PR_BODY),
            ),
            _review("maintainer", "APPROVED", body="self-approve"),
        ),
        status_check_rollup=_ci_green(),
    )
    rc2, checks2 = _run_policy_check(self_approved_pr)
    assert rc2 == 1
    assert checks2.calls[0]["fields"]["conclusion"] == "failure"


def test_cutover_case_4_stale_head_approve_denied(capsys: pytest.CaptureFixture[str]) -> None:
    stale_pr = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        unresolved_threads=0,
        body=_VALID_PR_BODY,
        reviews=(
            _review(
                "e0da-review[bot]",
                "APPROVED",
                head_sha=OLD_SHA,
                body=_verdict_body(772, head_sha=OLD_SHA, body=_VALID_PR_BODY),
            ),
            _review("maintainer", "APPROVED", head_sha=OLD_SHA, body="LGTM"),
        ),
        status_check_rollup=_ci_green(),
    )
    rc, checks = _run_policy_check(stale_pr)
    assert rc == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is False
    assert checks.calls[0]["fields"]["conclusion"] == "failure"


def test_cutover_case_5_both_exact_head_approvals_and_valid_body_accepted(
    capsys: pytest.CaptureFixture[str],
) -> None:
    rc, checks = _run_policy_check(_passing_pr())
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is True
    assert payload["errors"] == []
    assert payload["check_conclusion"] == "success"
    assert checks.calls[0]["fields"]["conclusion"] == "success"


def _mutate_dismissed(pr: PullRequest) -> PullRequest:
    return replace(
        pr,
        reviews=(
            pr.reviews[0],
            _review("maintainer", "DISMISSED", submitted_at="2026-12-30T10:10:00Z"),
        ),
    )


def _mutate_changes_requested(pr: PullRequest) -> PullRequest:
    return replace(
        pr,
        reviews=(
            *pr.reviews,
            _review(
                "maintainer",
                "CHANGES_REQUESTED",
                submitted_at="2026-12-30T10:10:00Z",
                body="Please fix.",
            ),
        ),
    )


def _mutate_edited_body(pr: PullRequest) -> PullRequest:
    return replace(pr, body=_EDITED_PR_BODY)


@pytest.mark.parametrize(
    ("scenario", "wake", "event_type", "mutate"),
    [
        ("dismissed_review", "check_ready", "pull_request_review", _mutate_dismissed),
        ("changes_requested", "wake_fixup", "pull_request_review", _mutate_changes_requested),
        ("body_edited_after_approval_845", "check_ready", "pull_request", _mutate_edited_body),
    ],
)
def test_cutover_case_6_dismiss_rc_or_body_edit_flips_policy_success_to_failure(
    scenario: str,
    wake: str,
    event_type: str,
    mutate: Callable[[PullRequest], PullRequest],
) -> None:
    forge = _LiveMutableForge(_passing_pr())
    checks = _RecordingChecks()
    model_port = composition.system_model()

    def _check_fn(pr_num: int) -> int:
        return pr_app.check(
            pr_num,
            review_policy=True,
            policy_id=DEFAULT_REVIEW_POLICY_ID,
            transition="ready_to_merge",
            post_check=True,
            principal_map=_PRINCIPAL_MAP,
            repo="e0da/tau",
            gh=forge,
            git=FakeGit(()),
            system_model=model_port,
            checks=checks,
            token=lambda: "ghs_review_tok",
        )

    # First wake: approved PR -> tau / policy = success
    rc_ok = pr_watch(
        repo="e0da/tau",
        pr_number=772,
        once=True,
        post_check=True,
        stream_fn=_make_stream([_make_wake_event(seq=1, wake="check_ready")]),
        check_fn=_check_fn,
    )
    assert rc_ok == 0, scenario
    assert checks.calls[-1]["fields"]["conclusion"] == "success"

    # Mutate live PR state (dismiss / changes_requested / body edit #845) -> flips to failure!
    forge.pr = mutate(forge.pr)
    rc_fail = pr_watch(
        repo="e0da/tau",
        pr_number=772,
        once=True,
        post_check=True,
        stream_fn=_make_stream([_make_wake_event(seq=2, wake=wake, event_type=event_type)]),
        check_fn=_check_fn,
    )
    assert rc_fail == 1, scenario
    assert len(checks.calls) == 2
    assert checks.calls[-1]["fields"]["conclusion"] == "failure"


def test_cutover_case_7_duplicate_and_reordered_webhooks_converge_idempotently() -> None:
    revoked_pr = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=HEAD_SHA,
        is_draft=False,
        unresolved_threads=0,
        body=_EDITED_PR_BODY,
        reviews=_passing_pr().reviews,
        status_check_rollup=_ci_green(),
    )
    forge = _LiveMutableForge(revoked_pr)
    checks = _RecordingChecks()
    model_port = composition.system_model()

    def _check_fn(pr_num: int) -> int:
        return pr_app.check(
            pr_num,
            review_policy=True,
            policy_id=DEFAULT_REVIEW_POLICY_ID,
            transition="ready_to_merge",
            post_check=True,
            principal_map=_PRINCIPAL_MAP,
            repo="e0da/tau",
            gh=forge,
            git=FakeGit(()),
            system_model=model_port,
            checks=checks,
            token=lambda: "ghs_review_tok",
        )

    # Reordered + duplicate deliveries: edited, dismissed, duplicate approved, changes_requested
    reordered_events = [
        _make_wake_event(seq=10, wake="check_ready", event_type="pull_request"),
        _make_wake_event(seq=11, wake="check_ready", event_type="pull_request_review"),
        _make_wake_event(seq=12, wake="check_ready", event_type="pull_request_review"),
        _make_wake_event(seq=13, wake="wake_fixup", event_type="pull_request_review"),
    ]
    rc = pr_watch(
        repo="e0da/tau",
        pr_number=772,
        post_check=True,
        stream_fn=_make_stream(reordered_events),
        check_fn=_check_fn,
    )
    assert rc == 1
    assert len(checks.calls) == 4
    assert [call["fields"]["conclusion"] for call in checks.calls] == [
        "failure",
        "failure",
        "failure",
        "failure",
    ]

    # Once live PR is re-approved at head with fresh verdict, duplicate wakes converge to success
    checks.calls.clear()
    forge.pr = _passing_pr()
    rc2 = pr_watch(
        repo="e0da/tau",
        pr_number=772,
        post_check=True,
        stream_fn=_make_stream(reordered_events[:2]),
        check_fn=_check_fn,
    )
    assert rc2 == 0
    assert [call["fields"]["conclusion"] for call in checks.calls] == ["success", "success"]


def test_blocker_1_combined_base_retarget_and_body_edit_triggers_policy_recheck() -> None:
    edited_retarget = _make_wake_event(
        seq=50,
        wake="advance_auto_merge_pointer",
        event_type="pull_request",
        body={
            "action": "edited",
            "changes": {
                "base": {"ref": {"from": "stack"}},
                "body": {"from": _VALID_PR_BODY},
            },
            "pull_request": {"base": {"ref": "main"}},
        },
    )
    merged_closed = _make_wake_event(
        seq=51,
        wake="advance_auto_merge_pointer",
        event_type="pull_request",
        body={"action": "closed", "pull_request": {"merged": True}},
    )
    assert should_recheck_pr_policy(edited_retarget) is True
    assert should_recheck_pr_policy(merged_closed) is False

    forge = _LiveMutableForge(_mutate_edited_body(_passing_pr()))
    checks = _RecordingChecks()
    model_port = composition.system_model()

    def _check_fn(pr_num: int) -> int:
        return pr_app.check(
            pr_num,
            review_policy=True,
            policy_id=DEFAULT_REVIEW_POLICY_ID,
            transition="ready_to_merge",
            post_check=True,
            principal_map=_PRINCIPAL_MAP,
            repo="e0da/tau",
            gh=forge,
            git=FakeGit(()),
            system_model=model_port,
            checks=checks,
            token=lambda: "ghs_review_tok",
        )

    rc = pr_watch(
        repo="e0da/tau",
        pr_number=772,
        post_check=True,
        stream_fn=_make_stream([edited_retarget, merged_closed]),
        check_fn=_check_fn,
    )
    assert rc == 1
    assert len(checks.calls) == 1
    assert checks.calls[0]["fields"]["conclusion"] == "failure"


def test_blocker_2_unmapped_external_user_cannot_forge_fresh_verdict_after_body_edit(
    capsys: pytest.CaptureFixture[str],
) -> None:
    edited_pr = _mutate_edited_body(_passing_pr())
    forged_pr = replace(
        edited_pr,
        reviews=(
            *edited_pr.reviews,
            _review(
                "mallory",
                "APPROVED",
                submitted_at="2026-12-30T10:15:00Z",
                body=_verdict_body(772, reviewer="mallory", body=_EDITED_PR_BODY),
            ),
        ),
    )
    rc, checks = _run_policy_check(forged_pr)
    assert rc == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is False
    assert checks.calls[0]["fields"]["conclusion"] == "failure"
    assert any("PR body/evidence changed since review" in err for err in payload["errors"])


def test_case_insensitive_principal_map_prevents_self_approval_and_resolves_mixed_case(
    capsys: pytest.CaptureFixture[str],
) -> None:
    self_approved_pr = replace(
        _passing_pr(),
        author_login="Maintainer",
        reviews=(
            _review(
                "e0da-review[bot]",
                "APPROVED",
                submitted_at="2026-12-30T10:00:00Z",
                body=_verdict_body(772),
            ),
            _review("maintainer", "APPROVED", submitted_at="2026-12-30T10:05:00Z"),
        ),
    )
    rc_self, checks_self = _run_policy_check(self_approved_pr)
    assert rc_self == 1
    payload_self = json.loads(capsys.readouterr().out)
    assert payload_self["passed"] is False
    assert checks_self.calls[0]["fields"]["conclusion"] == "failure"
    tier2_slot = next(s for s in payload_self["slots"] if s["stage"] == "ready_to_merge")
    assert tier2_slot["satisfied"] is False

    mixed_case_reviewers_pr = replace(
        _passing_pr(),
        author_login="e0da-tau[bot]",
        reviews=(
            _review(
                "E0DA-Review[bot]",
                "APPROVED",
                submitted_at="2026-12-30T10:00:00Z",
                body=_verdict_body(772, reviewer="E0DA-Review[bot]"),
            ),
            _review("Maintainer", "APPROVED", submitted_at="2026-12-30T10:05:00Z"),
        ),
    )
    rc_mixed, checks_mixed = _run_policy_check(mixed_case_reviewers_pr)
    assert rc_mixed == 0
    payload_mixed = json.loads(capsys.readouterr().out)
    assert payload_mixed["passed"] is True
    assert checks_mixed.calls[0]["fields"]["conclusion"] == "success"
