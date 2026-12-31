"""Adversarial tests for Model 0023 Peel 2 (#665): broker, check-runs, auto-merge, rulesets."""

from __future__ import annotations

import http.server
import json
import subprocess
import threading
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from tau.adapters.broker_http import BrokerHttpError, HttpCredentialBroker
from tau.adapters.config import load_config
from tau.adapters.gh_pr import SubprocessGh
from tau.adapters.gh_ruleset import GhRulesets, RulesetAdapterError
from tau.app.pr import ready as pr_ready
from tau.app.pr.review import ReviewPorts
from tau.app.pr.review import create as pr_review_create
from tau.app.repo import sync as repo_ruleset_sync
from tau.contracts.broker import AutoMergeCheckResult
from tau.contracts.git import WorktreeState
from tau.contracts.pr import PullRequest, Review
from tau.domain.attack_lenses import FalsificationEvidence
from tau.domain.pr_gate import (
    REVIEW_CHECK_NAME,
    check_review_authority,
    evaluate_pr,
)
from tau.domain.ruleset import (
    build_protect_main_ruleset,
    diff_ruleset,
    merge_ruleset,
    validate_ruleset_invariants,
)
from tau.domain.stack import plan_auto_merge_pointer
from tau.domain.verdict_record import (
    VERDICT_RECORD_VERSION,
    Axis12Check,
    ModelEvidenceChecklist,
    VerdictRecord,
    pr_body_digest,
    render_verdict_record_block,
)

_VALID_PR_BODY = (
    "As a **maintainer**, I can **enforce three-principal authority**, "
    "so that **automated agents cannot self-approve**.\n\n"
    "## Verification\n- pytest\n\n"
    "## Defenses\n- Model 0023\n\n"
    "## Principles Cited\n- Prove It Works\n"
)

_HEAD_SHA = "a" * 40


def _verdict_summary(
    pr_number: int,
    head_sha: str = _HEAD_SHA,
    *,
    body: str = _VALID_PR_BODY,
) -> str:
    return "Reviewer: e0da-review[bot]\n\n" + render_verdict_record_block(
        VerdictRecord(
            schema_version=VERDICT_RECORD_VERSION,
            pr_number=pr_number,
            head_sha=head_sha,
            reviewer="e0da-review[bot]",
            reviewer_harness="cold-review",
            verdict="APPROVE",
            pr_body_sha256=pr_body_digest(body),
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


# ---------------------------------------------------------------------------
# 1. Domain: check_review_authority & evaluate_pr
# ---------------------------------------------------------------------------


def test_check_review_authority_legacy_is_rejected() -> None:
    err = check_review_authority(event="APPROVE", authority_mode="legacy")
    assert err is not None
    assert "Invalid authority_mode" in err


def test_check_review_authority_three_principal_blocks_approve_without_check_run() -> None:
    err = check_review_authority(
        event="APPROVE", authority_mode="three_principal", as_check_run=False
    )
    assert err is not None
    assert "inv_human_sovereignty" in err
    assert REVIEW_CHECK_NAME in err


def test_check_review_authority_three_principal_allows_check_run_and_non_approve() -> None:
    assert (
        check_review_authority(event="APPROVE", authority_mode="three_principal", as_check_run=True)
        is None
    )
    assert (
        check_review_authority(
            event="REQUEST_CHANGES", authority_mode="three_principal", as_check_run=False
        )
        is None
    )
    assert (
        check_review_authority(
            event="COMMENT", authority_mode="three_principal", as_check_run=False
        )
        is None
    )


def test_check_review_authority_rejects_invalid_mode() -> None:
    err = check_review_authority(event="APPROVE", authority_mode="bogus")
    assert err is not None
    assert "Invalid authority_mode" in err


def test_evaluate_pr_three_principal_enforces_human_sovereignty() -> None:
    base_kwargs: dict[str, Any] = {
        "author_login": "alice",
        "base_ref_name": "main",
        "head_ref_oid": "abc1234",
        "is_draft": False,
        "merge_state_status": "CLEAN",
        "mergeable": "MERGEABLE",
        "unresolved_threads": 0,
        "body": _VALID_PR_BODY,
    }
    check_ok: tuple[dict[str, object], ...] = (
        {"name": REVIEW_CHECK_NAME, "status": "COMPLETED", "conclusion": "SUCCESS"},
        {"name": "ci / tau CI", "status": "COMPLETED", "conclusion": "SUCCESS"},
    )
    # Draft -> Ready (allow_draft=True): passes with tau / review SUCCESS, no human approval yet
    pr_review_only = PullRequest(**base_kwargs, review_decision="", status_check_rollup=check_ok)
    assert evaluate_pr(pr_review_only, allow_draft=True, authority_mode="three_principal") == []

    # Merge (allow_draft=False): FAILS with tau / review alone (no human APPROVED)
    merge_bot_only = evaluate_pr(
        pr_review_only, allow_draft=False, authority_mode="three_principal"
    )
    assert any("inv_human_sovereignty" in e for e in merge_bot_only)

    # Merge (allow_draft=False): FAILS with human APPROVED alone (no tau / review check run)
    pr_human_only = PullRequest(
        **base_kwargs,
        review_decision="APPROVED",
        status_check_rollup=(
            {"name": "ci / tau CI", "status": "COMPLETED", "conclusion": "SUCCESS"},
        ),
    )
    merge_human_only = evaluate_pr(
        pr_human_only, allow_draft=False, authority_mode="three_principal"
    )
    assert any(REVIEW_CHECK_NAME in e for e in merge_human_only)

    # Merge (allow_draft=False): PASSES only when BOTH human APPROVED AND tau / review SUCCESS
    pr_both = PullRequest(**base_kwargs, review_decision="APPROVED", status_check_rollup=check_ok)
    assert evaluate_pr(pr_both, allow_draft=False, authority_mode="three_principal") == []

    # CHANGES_REQUESTED ALWAYS fails even when tau / review is SUCCESS
    pr_changes_req = PullRequest(
        **base_kwargs, review_decision="CHANGES_REQUESTED", status_check_rollup=check_ok
    )
    for allow_draft in (True, False):
        errs = evaluate_pr(
            pr_changes_req, allow_draft=allow_draft, authority_mode="three_principal"
        )
        assert any("CHANGES_REQUESTED" in e for e in errs)

    # Spoofed workflow check or StatusContext does NOT satisfy tau / review
    spoofed_checks: tuple[dict[str, object], ...] = (
        {
            "name": REVIEW_CHECK_NAME,
            "workflowName": "CI",
            "status": "COMPLETED",
            "conclusion": "SUCCESS",
        },
        {"__typename": "StatusContext", "context": REVIEW_CHECK_NAME, "state": "SUCCESS"},
    )
    for spoofed in spoofed_checks:
        pr_spoofed = PullRequest(
            **base_kwargs,
            review_decision="",
            status_check_rollup=(
                spoofed,
                {"name": "ci / tau CI", "status": "COMPLETED", "conclusion": "SUCCESS"},
            ),
        )
        errs = evaluate_pr(pr_spoofed, allow_draft=True, authority_mode="three_principal")
        assert any(REVIEW_CHECK_NAME in e for e in errs)


# ---------------------------------------------------------------------------
# 2. Domain: plan_auto_merge_pointer
# ---------------------------------------------------------------------------


def test_plan_auto_merge_pointer_enforces_base_only_and_singleton() -> None:
    assert plan_auto_merge_pointer(pr_number=10, base_branch="main", armed_prs=()) is None
    # Idempotent re-arm of the same PR is allowed
    assert plan_auto_merge_pointer(pr_number=10, base_branch="main", armed_prs=(10,)) is None

    non_main = plan_auto_merge_pointer(pr_number=11, base_branch="feat/stack-1", armed_prs=())
    assert non_main is not None
    assert "inv_auto_merge_pointer_base_only" in non_main

    duplicate = plan_auto_merge_pointer(pr_number=12, base_branch="main", armed_prs=(10,))
    assert duplicate is not None
    assert "inv_no_premature_stack_merge" in duplicate


# ---------------------------------------------------------------------------
# 3. Domain: build_protect_main_ruleset, validate_ruleset_invariants, diff_ruleset
# ---------------------------------------------------------------------------


def test_build_and_validate_protect_main_ruleset() -> None:
    rs = build_protect_main_ruleset(
        review_app_id=424242, required_checks=("ci / tau CI", "ci / ex")
    )
    assert rs["name"] == "protect-main"
    assert rs["enforcement"] == "active"
    assert rs["bypass_actors"] == []
    assert validate_ruleset_invariants(rs) == []

    with pytest.raises(ValueError, match="positive integer"):
        build_protect_main_ruleset(review_app_id=0)
    with pytest.raises(ValueError, match="non-empty"):
        build_protect_main_ruleset(review_app_id=1, name="   ")


def test_validate_ruleset_invariants_rejects_violations() -> None:
    bad = build_protect_main_ruleset(review_app_id=424242)
    bad["enforcement"] = "disabled"
    bad["bypass_actors"] = [{"actor_id": 1, "actor_type": "Integration"}]
    bad["rules"][0]["parameters"]["required_approving_review_count"] = 0
    bad["rules"][1]["parameters"]["required_status_checks"] = [
        {"context": REVIEW_CHECK_NAME, "integration_id": 0}
    ]
    errors = validate_ruleset_invariants(bad)
    assert len(errors) == 4
    assert any("enforcement" in e for e in errors)
    assert any("bypass_actors" in e for e in errors)
    assert any("required_approving_review_count" in e for e in errors)
    assert any("integration_id" in e for e in errors)


def test_validate_ruleset_invariants_rejects_missing_rules() -> None:
    errors = validate_ruleset_invariants(
        {"enforcement": "active", "bypass_actors": [], "rules": []}
    )
    assert any("pull_request" in e for e in errors)
    assert any("required_status_checks" in e for e in errors)


def test_diff_ruleset_create_update_noop() -> None:
    desired = build_protect_main_ruleset(review_app_id=101)
    assert diff_ruleset(None, desired)["action"] == "create"
    assert diff_ruleset(dict(desired), desired) == {"action": "noop", "changed_keys": []}
    modified = dict(desired)
    modified["enforcement"] = "evaluate"
    diff = diff_ruleset(modified, desired)
    assert diff["action"] == "update"
    assert diff["changed_keys"] == ["enforcement"]


# ---------------------------------------------------------------------------
# 4. Adapter: HttpCredentialBroker.check_auto_merge & config keys
# ---------------------------------------------------------------------------


@contextmanager
def _fake_broker_server(
    handler_cls: type[http.server.BaseHTTPRequestHandler],
) -> Generator[str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    host, port = server.server_address[:2]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_broker_check_auto_merge_allowed_and_denied() -> None:
    captured: list[dict[str, Any]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            captured.append(body)
            if body.get("base_ref") == "main" and not body.get("armed_prs"):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"allowed": True}).encode("utf-8"))
            else:
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(
                    json.dumps({"allowed": False, "error": "non_main_base"}).encode("utf-8")
                )

    with _fake_broker_server(Handler) as base_url:
        broker = HttpCredentialBroker(base_url=base_url, bearer_token="tok-secret")  # noqa: S106
        ok = broker.check_auto_merge(
            principal="principal.integrator_app",
            repo="e0da/tau",
            pr_number=7,
            base_branch="main",
            armed_prs=(),
        )
        assert ok == AutoMergeCheckResult(allowed=True, reason="allowed", audit_id=None)
        assert captured[-1]["base_ref"] == "main"

        denied = broker.check_auto_merge(
            principal="principal.integrator_app",
            repo="e0da/tau",
            pr_number=8,
            base_branch="feat/stack-1",
            armed_prs=(),
        )
        assert denied == AutoMergeCheckResult(allowed=False, reason="non_main_base", audit_id=None)


def test_broker_check_auto_merge_blocks_redirects_and_malformed_json() -> None:
    class RedirectHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1/evil")
            self.end_headers()

    with _fake_broker_server(RedirectHandler) as base_url:
        broker = HttpCredentialBroker(base_url=base_url, bearer_token="tok-secret")  # noqa: S106
        with pytest.raises(BrokerHttpError, match="HTTP 302"):
            broker.check_auto_merge(
                principal="principal.integrator_app",
                repo="e0da/tau",
                pr_number=7,
                base_branch="main",
            )

    class BadJsonHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"allowed": "not-a-bool"}')

    with _fake_broker_server(BadJsonHandler) as base_url:
        broker = HttpCredentialBroker(base_url=base_url, bearer_token="tok-secret")  # noqa: S106
        with pytest.raises(BrokerHttpError, match="malformed auto-merge check response"):
            broker.check_auto_merge(
                principal="principal.integrator_app",
                repo="e0da/tau",
                pr_number=7,
                base_branch="main",
            )


def test_config_registers_broker_and_pr_authority_keys() -> None:
    cfg = load_config()
    assert cfg.get("broker.url") == ""
    assert cfg.get("broker.bearer_token") == ""
    assert cfg.get("pr.authority_mode") == "three_principal"
    assert cfg.get("pr.integrator_principal") == "principal.integrator_app"
    assert cfg.get("pr.review_principal") == "principal.review_app"


# ---------------------------------------------------------------------------
# 5. App: pr.review.create --check-run, pr.ready --arm-auto-merge, repo.sync
# ---------------------------------------------------------------------------


class _FakeReviewPoster:
    def __init__(self) -> None:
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
                "commit_id": commit_id,
                "event": event,
                "body": body,
            }
        )
        return 0


class _FakeCheckRuns:
    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []

    def create(self, repo: str, *, token: str, fields: Mapping[str, str]) -> int:
        self.created.append({"repo": repo, "fields": dict(fields)})
        return 0

    def runs(self, repo: str, *, ref: str, name: str, token: str, since: Any) -> list[Any]:
        return []


def test_pr_review_create_check_run_approve_never_posts_pr_review() -> None:
    reviews = _FakeReviewPoster()
    checks = _FakeCheckRuns()
    ports = ReviewPorts(reviews=reviews, token=lambda: "app-tok", checks=checks)

    # Blocked in three_principal without --check-run
    rc_blocked = pr_review_create(
        repo="e0da/tau",
        pr_number=1,
        commit_id="deadbeef",
        event="APPROVE",
        body="LGTM",
        as_check_run=False,
        authority_mode="three_principal",
        ports=ports,
    )
    assert rc_blocked == 1
    assert reviews.calls == []
    assert checks.created == []

    # Allowed with --check-run: posts visible COMMENT review + Check Run, NEVER native APPROVE
    sha = "deadbeef" * 5
    valid_record = "Reviewer: e0da-review[bot]\n\n" + render_verdict_record_block(
        VerdictRecord(
            schema_version=VERDICT_RECORD_VERSION,
            pr_number=1,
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
    rc_ok = pr_review_create(
        repo="e0da/tau",
        pr_number=1,
        commit_id=sha,
        event="APPROVE",
        body=valid_record,
        as_check_run=True,
        authority_mode="three_principal",
        ports=ports,
    )
    assert rc_ok == 0
    assert len(reviews.calls) == 1
    assert reviews.calls[0]["event"] == "COMMENT"
    assert reviews.calls[0]["commit_id"] == sha
    assert reviews.calls[0]["body"] == valid_record
    assert len(checks.created) == 1
    assert checks.created[0]["fields"]["name"] == REVIEW_CHECK_NAME
    assert checks.created[0]["fields"]["conclusion"] == "success"
    assert checks.created[0]["fields"]["output[summary]"] == valid_record


def test_pr_review_create_check_run_request_changes_posts_both() -> None:
    reviews = _FakeReviewPoster()
    checks = _FakeCheckRuns()
    ports = ReviewPorts(reviews=reviews, token=lambda: "app-tok", checks=checks)

    rc = pr_review_create(
        repo="e0da/tau",
        pr_number=2,
        commit_id="cafebabe",
        event="REQUEST_CHANGES",
        body="Fix bug",
        as_check_run=True,
        authority_mode="three_principal",
        ports=ports,
    )
    assert rc == 0
    assert len(reviews.calls) == 1
    assert reviews.calls[0]["event"] == "REQUEST_CHANGES"
    assert len(checks.created) == 1
    assert checks.created[0]["fields"]["conclusion"] == "failure"


class _FakeGit:
    def tags(self, pattern: str) -> tuple[str, ...]:
        return ()

    def log(self, path: str, *, since: str | None) -> tuple[Any, ...]:
        return ()

    def has_commit(self, revision: str) -> bool:
        return True

    def fetch(self, revision: str) -> None:
        return None

    def merge_base(self, one: str, other: str) -> str:
        return one

    def patch_id(self, start: str, end: str) -> str:
        return "pid"

    def commit_files(self, revision: str) -> tuple[str, ...]:
        return ()

    def worktree_state(self, path: Path | None = None) -> WorktreeState:
        _ = path
        return WorktreeState(head_sha="a" * 40, is_detached=True, is_dirty=False)


class _FakeReadyForge:
    def __init__(self, pr: PullRequest) -> None:
        self._pr = pr
        self.ready_called: list[int] = []
        self.reviewers_requested: list[tuple[int, str]] = []
        self.auto_merge_armed: list[int] = []

    def view_pr(self, pr_number: int) -> PullRequest:
        return self._pr

    def stack_prs(self, pr_number: int) -> list[int]:
        return [pr_number]

    def reviews(self, pr_number: int) -> list[Review]:
        return []

    def approve(self, pr_number: int, *, head_sha: str, body: str) -> int:
        return 0

    def mark_ready(self, pr_number: int) -> int:
        self.ready_called.append(pr_number)
        return 0

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        return 0

    def request_reviewer(self, pr_number: int, reviewer: str) -> int:
        self.reviewers_requested.append((pr_number, reviewer))
        return 0

    def enable_auto_merge(self, pr_number: int, *, merge_method: str = "squash") -> int:
        self.auto_merge_armed.append(pr_number)
        return 0


def test_pr_ready_arm_auto_merge_blocks_non_main_and_allows_main() -> None:
    non_main_pr = PullRequest(
        author_login="alice",
        base_ref_name="feat/downstack",
        head_ref_oid="abc1234",
        is_draft=True,
        merge_state_status="CLEAN",
        mergeable="MERGEABLE",
        review_decision="APPROVED",
        unresolved_threads=0,
        body=_VALID_PR_BODY,
        status_check_rollup=(
            {"name": "ci / tau CI", "status": "COMPLETED", "conclusion": "SUCCESS"},
            {"name": REVIEW_CHECK_NAME, "status": "COMPLETED", "conclusion": "SUCCESS"},
        ),
    )
    forge_non_main = _FakeReadyForge(non_main_pr)
    rc_bad = pr_ready(
        10, gh=forge_non_main, git=_FakeGit(), arm_auto_merge=True, request_reviewer="e0da"
    )
    assert rc_bad == 1
    assert forge_non_main.auto_merge_armed == []
    assert forge_non_main.ready_called == []

    main_verdict = _verdict_summary(11, _HEAD_SHA)
    main_pr = PullRequest(
        author_login="alice",
        base_ref_name="main",
        head_ref_oid=_HEAD_SHA,
        is_draft=True,
        merge_state_status="CLEAN",
        mergeable="MERGEABLE",
        review_decision="APPROVED",
        unresolved_threads=0,
        body=_VALID_PR_BODY,
        reviews=(
            {
                "author": {"login": "e0da-review[bot]"},
                "state": "COMMENTED",
                "body": main_verdict,
                "commit": {"oid": _HEAD_SHA},
                "submittedAt": "2026-12-20T01:00:00Z",
            },
        ),
        status_check_rollup=(
            {"name": "ci / tau CI", "status": "COMPLETED", "conclusion": "SUCCESS"},
            {
                "name": REVIEW_CHECK_NAME,
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "headSha": _HEAD_SHA,
                "output": {"summary": main_verdict},
            },
        ),
    )
    forge_main = _FakeReadyForge(main_pr)
    rc_ok = pr_ready(
        11, gh=forge_main, git=_FakeGit(), arm_auto_merge=True, request_reviewer="e0da"
    )
    assert rc_ok == 0
    assert forge_main.ready_called == [11]
    assert forge_main.reviewers_requested == [(11, "e0da")]
    assert forge_main.auto_merge_armed == [11]


def test_subprocess_gh_injects_token_provider_env() -> None:
    seen_env: list[dict[str, str]] = []

    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen_env.append(dict(kwargs.get("env") or {}))
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    mint_calls = 0

    def mint() -> str:
        nonlocal mint_calls
        mint_calls += 1
        return "minted-tok"

    gh = SubprocessGh(run=fake_run, repo="e0da/tau", token_provider=mint)
    assert gh.request_reviewer(9, "e0da") == 0
    assert gh.enable_auto_merge(9) == 0
    assert len(seen_env) == 2
    assert mint_calls == 1
    assert seen_env[0]["GH_TOKEN"] == "minted-tok"  # noqa: S105
    assert seen_env[1]["GH_TOKEN"] == "minted-tok"  # noqa: S105


class _FakeRulesets:
    def __init__(self, existing: list[dict[str, Any]] | None = None) -> None:
        self._existing = list(existing or [])
        self.created: list[dict[str, Any]] = []
        self.updated: list[tuple[int, dict[str, Any]]] = []

    def list_rulesets(self, repo: str) -> list[dict[str, Any]]:
        return [{"id": r["id"], "name": r["name"]} for r in self._existing]

    def get_ruleset(self, repo: str, ruleset_id: int) -> dict[str, Any]:
        for r in self._existing:
            if r["id"] == ruleset_id:
                return dict(r)
        raise KeyError(ruleset_id)

    def create_ruleset(self, repo: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        rec = dict(payload, id=99)
        self.created.append(rec)
        return rec

    def update_ruleset(
        self, repo: str, ruleset_id: int, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        rec = dict(payload, id=ruleset_id)
        self.updated.append((ruleset_id, rec))
        return rec


def test_repo_ruleset_sync_dry_run_and_apply() -> None:
    fake = _FakeRulesets()
    dry = repo_ruleset_sync("e0da/tau", review_app_id=555, apply=False, rulesets=fake)
    assert dry["action"] == "create"
    assert dry["applied"] is False
    assert fake.created == []

    applied = repo_ruleset_sync("e0da/tau", review_app_id=555, apply=True, rulesets=fake)
    assert applied["action"] == "create"
    assert applied["applied"] is True
    assert applied["ruleset_id"] == 99
    assert len(fake.created) == 1


def test_gh_rulesets_rejects_invalid_repo_slug() -> None:
    adapter = GhRulesets()
    for bad_repo in ("not a valid slug/../../etc", "owner/..", "owner/.", "-owner/repo"):
        with pytest.raises(RulesetAdapterError):
            adapter.list_rulesets(bad_repo)
    for bad_id in (True, False, 0, -1):
        with pytest.raises(RulesetAdapterError, match="ruleset_id"):
            adapter.get_ruleset("e0da/tau", bad_id)  # type: ignore[arg-type]
        with pytest.raises(RulesetAdapterError, match="ruleset_id"):
            adapter.update_ruleset("e0da/tau", bad_id, {})  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 6. Adversarial security & CLI wiring tests (Cold Red-Team findings #1-#9)
# ---------------------------------------------------------------------------


def test_subprocess_gh_injection_guards_and_fail_closed_token() -> None:
    gh = SubprocessGh(repo="e0da/tau", token_provider=lambda: None, require_token=True)
    with pytest.raises(RuntimeError, match="broker token is required"):
        gh.mark_ready(1)

    def _noop_run(argv: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    gh_ok = SubprocessGh(run=_noop_run, repo="e0da/tau")
    with pytest.raises(ValueError, match="merge_method"):
        gh_ok.enable_auto_merge(1, merge_method="admin")
    for bad_reviewer in ("--evil", "a,b", "org/..bad", "bad reviewer"):
        with pytest.raises(ValueError, match="reviewer"):
            gh_ok.request_reviewer(1, bad_reviewer)


def test_bool_rejection_and_ruleset_invariant_bypasses() -> None:
    with pytest.raises(ValueError, match="positive integer"):
        build_protect_main_ruleset(review_app_id=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="pr_number"):
        plan_auto_merge_pointer(pr_number=True, base_branch="main")  # type: ignore[arg-type]

    rs = build_protect_main_ruleset(review_app_id=123)
    rs["target"] = "tag"
    rs["conditions"]["ref_name"]["include"] = ["refs/heads/other"]
    rs["bypass_actors"] = [{"actor_id": 1, "actor_type": "DeployKey"}]
    rs["rules"][0]["parameters"]["required_approving_review_count"] = True
    rs["rules"][0]["parameters"]["dismiss_stale_reviews_on_push"] = False
    rs["rules"][0]["parameters"]["required_review_thread_resolution"] = False
    errors = validate_ruleset_invariants(rs)
    assert any("target" in e for e in errors)
    assert any("~DEFAULT_BRANCH" in e for e in errors)
    assert any("DeployKey" in e for e in errors)
    assert any("required_approving_review_count" in e for e in errors)
    assert any("dismiss_stale_reviews_on_push" in e for e in errors)
    assert any("required_review_thread_resolution" in e for e in errors)

    # Duplicate rules rejected
    dup = build_protect_main_ruleset(review_app_id=123)
    dup["rules"].append(dict(dup["rules"][0]))
    assert any("duplicate 'pull_request'" in e for e in validate_ruleset_invariants(dup))


def test_diff_ruleset_noop_against_realistic_github_response() -> None:
    desired = build_protect_main_ruleset(review_app_id=123)
    live_from_github = {
        "id": 77,
        "name": "protect-main",
        "target": "branch",
        "enforcement": "active",
        "bypass_actors": [],
        "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
        "rules": [
            {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": False,
                    "do_not_enforce_on_create": False,
                    "required_status_checks": [
                        {"context": REVIEW_CHECK_NAME, "integration_id": 123},
                        {"context": "ci / tau CI", "integration_id": None},
                    ],
                },
            },
            {
                "type": "pull_request",
                "parameters": {
                    "required_approving_review_count": 1,
                    "dismiss_stale_reviews_on_push": True,
                    "required_review_thread_resolution": True,
                    "require_code_owner_review": False,
                    "require_last_push_approval": False,
                    "allowed_merge_methods": ["squash"],
                    "automatic_copilot_code_review_enabled": False,
                },
            },
        ],
    }
    merged = merge_ruleset(live_from_github, desired)
    assert diff_ruleset(live_from_github, merged) == {"action": "noop", "changed_keys": []}
    assert diff_ruleset(live_from_github, desired) == {
        "action": "update",
        "changed_keys": ["rules"],
    }


def test_broker_http_rejects_contradictory_403_allowed_true() -> None:
    class ContradictoryHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            self.send_response(403)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"allowed": true}')

    with _fake_broker_server(ContradictoryHandler) as base_url:
        broker = HttpCredentialBroker(base_url=base_url, bearer_token="tok")  # noqa: S106
        with pytest.raises(BrokerHttpError, match="contradictory 403"):
            broker.check_auto_merge(
                principal="principal.integrator_app",
                repo="e0da/tau",
                pr_number=7,
                base_branch="main",
            )


def test_gh_app_review_token_fails_closed_on_broker_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau.adapters import env, gh_app

    hits = 0

    class DeniedHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            nonlocal hits
            self.rfile.read(int(self.headers["Content-Length"]))
            hits += 1
            self.send_response(403)
            self.end_headers()

    with _fake_broker_server(DeniedHandler) as base_url:
        monkeypatch.setenv("TAU_BROKER_URL", base_url)
        monkeypatch.setenv("TAU_BROKER_REVIEW_BEARER_TOKEN", "review-secret")
        monkeypatch.delenv("TAU_JOURNAL_URL", raising=False)
        monkeypatch.delenv("TAU_JOURNAL_TOKEN", raising=False)
        with env.scope(
            {"TAU_BROKER_URL": base_url, "TAU_BROKER_REVIEW_BEARER_TOKEN": "review-secret"}
        ):
            monkeypatch.setattr(gh_app, "config", load_config())
            with pytest.raises(BrokerHttpError, match="HTTP 403"):
                gh_app.review_token("e0da/tau")
        assert hits == 1


def test_cli_pr_review_create_passes_repo_slug_to_composition(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau import composition
    from tau.entrypoints.cli import main as cli_main

    seen_repos: list[str | None] = []
    reviews = _FakeReviewPoster()
    checks = _FakeCheckRuns()

    def fake_ports(*, repo: str | None = None) -> ReviewPorts:
        seen_repos.append(repo)
        return ReviewPorts(reviews=reviews, token=lambda: "app-tok", checks=checks)

    sha = "deadbeef" * 5
    valid_record = "Reviewer: e0da-review[bot]\n\n" + render_verdict_record_block(
        VerdictRecord(
            schema_version=VERDICT_RECORD_VERSION,
            pr_number=12,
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

    class _FakeReviewForge:
        def view_pr(self, pr_number: int) -> PullRequest:
            del pr_number
            return PullRequest(author_login="alice", head_ref_oid=sha, body="", files=())

    def fake_forge(
        *, repo: str | None = None, authority_mode: str | None = None
    ) -> _FakeReviewForge:
        del repo, authority_mode
        return _FakeReviewForge()

    monkeypatch.setattr(composition, "pr_review_ports", fake_ports)
    monkeypatch.setattr(composition, "pr_forge", fake_forge)
    with pytest.raises(SystemExit) as exc:
        cli_main(
            [
                "pr",
                "review",
                "create",
                "--repo",
                "e0da/tau",
                "--pr",
                "12",
                "--commit-id",
                sha,
                "--event",
                "APPROVE",
                "--body",
                valid_record,
                "--check-run",
                "--authority-mode",
                "three_principal",
            ]
        )
    assert exc.value.code == 0
    assert seen_repos == ["e0da/tau"]
    assert len(checks.created) == 1


def test_pr_ready_dynamically_fetches_armed_prs_and_blocks_on_conflict() -> None:
    from tau.contracts.pr import PRRef

    pr = PullRequest(
        author_login="alice",
        base_ref_name="main",
        head_ref_oid="abc1234",
        is_draft=True,
        merge_state_status="CLEAN",
        mergeable="MERGEABLE",
        review_decision="",
        unresolved_threads=0,
        body=_VALID_PR_BODY,
        status_check_rollup=(
            {"name": REVIEW_CHECK_NAME, "status": "COMPLETED", "conclusion": "SUCCESS"},
            {"name": "ci / tau CI", "status": "COMPLETED", "conclusion": "SUCCESS"},
        ),
    )

    class _ArmedForge(_FakeReadyForge):
        def repo_slug(self) -> str:
            return "e0da/tau"

        def open_prs(self) -> list[PRRef]:
            return [PRRef(number=99, base="main", head="feat/other", auto_merge_enabled=True)]

    forge = _ArmedForge(pr)
    rc = pr_ready(
        10,
        gh=forge,
        git=_FakeGit(),
        arm_auto_merge=True,
        authority_mode="three_principal",
    )
    assert rc == 1
    assert forge.ready_called == []


def test_cli_repo_sync_dry_run_and_apply(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from tau import composition
    from tau.entrypoints.cli import main as cli_main

    fake = _FakeRulesets()
    monkeypatch.setattr(composition, "rulesets", lambda: fake)
    with pytest.raises(SystemExit) as exc:
        cli_main(["repo", "sync", "--repo", "e0da/tau", "--review-app-id", "123", "--json"])
    assert exc.value.code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["action"] == "create"
    assert out["applied"] is False

    with pytest.raises(SystemExit) as exc2:
        cli_main(
            ["repo", "sync", "--repo", "e0da/tau", "--review-app-id", "123", "--apply", "--json"]
        )
    assert exc2.value.code == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["applied"] is True
    assert len(fake.created) == 1


def test_unknown_pr_authority_mode() -> None:
    from tau import composition
    from tau.adapters.config import config

    with (
        config.scope({"pr": {"authority_mode": "three-principal"}}),
        pytest.raises(ValueError, match="three-principal"),
    ):
        composition.pr_authority_mode()
    assert any(
        "Unsupported authority_mode" in error
        for error in evaluate_pr(PullRequest(), allow_draft=True, authority_mode="three-principal")
    )


@pytest.mark.parametrize("mode", ["three_principal"])
def test_stacked_ready_respects_latest_review_verdict(mode: str) -> None:
    from dataclasses import replace

    reviewer = {"login": "reviewer"}
    approval: dict[str, object] = {
        "author": reviewer,
        "state": "APPROVED",
        "commit": {"oid": "abc1234"},
    }
    change_request: dict[str, object] = {"author": reviewer, "state": "CHANGES_REQUESTED"}
    comment: dict[str, object] = {"author": reviewer, "state": "COMMENTED"}
    pr = PullRequest(
        base_ref_name="feature/base",
        head_ref_oid="abc1234",
        unresolved_threads=0,
        body=_VALID_PR_BODY,
        status_check_rollup=(
            {"name": REVIEW_CHECK_NAME, "status": "COMPLETED", "conclusion": "SUCCESS"},
        ),
        reviews=(approval, change_request, comment),
    )
    assert any(
        "CHANGES_REQUESTED" in error
        for error in evaluate_pr(pr, allow_draft=True, authority_mode=mode)
    )
    amended = replace(pr, reviews=(change_request, approval, comment))
    assert evaluate_pr(amended, allow_draft=True, authority_mode=mode) == []


@pytest.mark.parametrize("context", [REVIEW_CHECK_NAME, "ci / tau CI"])
def test_ruleset_rejects_duplicate_context(context: str) -> None:
    ruleset = build_protect_main_ruleset(review_app_id=42, required_checks=("ci / tau CI",))
    checks = ruleset["rules"][1]["parameters"]["required_status_checks"]
    checks.append({"context": context, "integration_id": 42})
    assert any(f"duplicate context {context!r}" in e for e in validate_ruleset_invariants(ruleset))


@pytest.mark.parametrize("ref", ["~ALL", "refs/heads/*"])
def test_ruleset_rejects_excluding_all_refs(ref: str) -> None:
    ruleset = build_protect_main_ruleset(review_app_id=42)
    ruleset["conditions"]["ref_name"]["exclude"] = [ref]
    assert any(ref in error for error in validate_ruleset_invariants(ruleset))


@pytest.mark.parametrize(
    "url",
    [
        "git@github.com:e0da/tau.git",
        "https://github.com/e0da/tau.git",
        "ssh://git@github.com/e0da/tau",
    ],
)
def test_pr_forge_resolves_origin_without_ambient_gh(
    url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tau import composition
    from tau.adapters import gh_pr

    def run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        assert argv == ["git", "remote", "get-url", "origin"]
        return subprocess.CompletedProcess(argv, 0, stdout=url + "\n")

    monkeypatch.setattr(gh_pr.subprocess, "run", run)
    assert composition.pr_forge(authority_mode="three_principal").repo_slug() == "e0da/tau"


def test_three_principal_requires_github_origin_or_explicit_repo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau import composition

    monkeypatch.setattr(composition, "origin_repo_slug", lambda: None)
    with pytest.raises(ValueError, match="Cannot resolve GitHub repository"):
        composition.pr_forge(authority_mode="three_principal")


@pytest.mark.parametrize("deny", [False, True])
def test_cli_pr_ready_wires_three_principal(
    deny: bool, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from tau import composition
    from tau.composition import actions
    from tau.entrypoints.cli import main as cli_main

    calls: list[tuple[str, object]] = []
    forge, checker, model_port = object(), object(), object()
    principal = "principal.integrator_app"

    def make_forge(**kwargs: object) -> object:
        calls.append(("forge", kwargs))
        if deny:
            raise BrokerHttpError("broker returned HTTP 403")
        return forge

    def ready(number: int, **kwargs: object) -> int:
        calls.append(("ready", (number, kwargs)))
        return 0

    monkeypatch.setattr(composition, "pr_authority_mode", lambda: "three_principal")
    monkeypatch.setattr(composition, "pr_forge", make_forge)
    monkeypatch.setattr(composition, "auto_merge_checker", lambda: checker)
    monkeypatch.setattr(composition, "pr_integrator_principal", lambda: principal)
    monkeypatch.setattr(composition, "system_model", lambda: model_port)
    monkeypatch.setattr(actions, "pr_ready", ready)
    with pytest.raises(SystemExit) as exc:
        cli_main(["pr", "ready", "10", "--repo", "e0da/tau", "--arm-auto-merge"])
    assert calls[0] == ("forge", {"repo": "e0da/tau", "authority_mode": "three_principal"})
    if deny:
        assert exc.value.code == 1
        assert "broker returned HTTP 403" in capsys.readouterr().err
        assert len(calls) == 1
    else:
        assert exc.value.code == 0
        assert calls[1:] == [
            (
                "ready",
                (
                    10,
                    {
                        "gh": forge,
                        "repo": "e0da/tau",
                        "request_reviewer": None,
                        "arm_auto_merge": True,
                        "principal": principal,
                        "auto_merge_checker": checker,
                        "authority_mode": "three_principal",
                        "body_profile": "software_pr",
                        "system_model": model_port,
                    },
                ),
            ),
        ]


def test_three_principal_actions_never_carry_approval(monkeypatch: pytest.MonkeyPatch) -> None:
    from tau.app.pr import merge, sync
    from tau.domain.pr_gate import REVIEW_APP

    verdict_10 = _verdict_summary(10, _HEAD_SHA)
    pr = PullRequest(
        base_ref_name="main",
        head_ref_oid=_HEAD_SHA,
        base_ref_oid="base",
        commit_count=1,
        merge_state_status="CLEAN",
        review_decision="APPROVED",
        body=_VALID_PR_BODY,
        reviews=(
            {
                "author": {"login": REVIEW_APP},
                "state": "COMMENTED",
                "body": verdict_10,
                "commit": {"oid": _HEAD_SHA},
                "submittedAt": "2026-12-20T01:00:00Z",
            },
        ),
        status_check_rollup=(
            {
                "name": REVIEW_CHECK_NAME,
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "headSha": _HEAD_SHA,
                "output": {"summary": verdict_10},
            },
        ),
    )
    forge = _FakeReadyForge(pr)

    def reviews(_number: int) -> list[Review]:
        return [Review(1, "review", REVIEW_APP, "APPROVED", "old", "", "none")]

    def approve(_number: int, *, head_sha: str, body: str) -> int:
        pytest.fail("three_principal actions must never approve")

    monkeypatch.setattr(forge, "reviews", reviews)
    monkeypatch.setattr(forge, "approve", approve)
    for action in (pr_ready, merge, sync):
        assert action(10, gh=forge, git=_FakeGit(), authority_mode="three_principal") == 0


def test_auto_merge_checker_fails_closed_without_bearer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau import composition
    from tau.adapters.config import config

    monkeypatch.delenv("TAU_JOURNAL_TOKEN", raising=False)
    with config.scope({"broker": {"url": "http://127.0.0.1", "bearer_token": ""}}):
        checker = composition.auto_merge_checker()
    assert checker is not None
    with pytest.raises(BrokerHttpError, match="bearer token is not configured"):
        checker.check_auto_merge(
            principal="principal.integrator_app",
            repo="e0da/tau",
            pr_number=10,
            base_branch="main",
        )


def test_stacked_ready_sorts_reviews_by_submitted_at_for_out_of_order_changes_requested() -> None:
    """Out-of-order GraphQL reviews must sort by submittedAt so later CHANGES_REQUESTED wins."""
    pr = PullRequest(
        base_ref_name="feature/base",
        head_ref_oid="abc1234",
        unresolved_threads=0,
        body=_VALID_PR_BODY,
        status_check_rollup=(
            {"name": REVIEW_CHECK_NAME, "status": "COMPLETED", "conclusion": "SUCCESS"},
        ),
        reviews=(
            {
                "author": {"login": "reviewer"},
                "state": "CHANGES_REQUESTED",
                "submittedAt": "2026-12-20T02:00:00Z",
                "commit": {"oid": "abc1234"},
            },
            {
                "author": {"login": "reviewer"},
                "state": "APPROVED",
                "submittedAt": "2026-12-20T01:00:00Z",
                "commit": {"oid": "abc1234"},
            },
        ),
    )
    errors = evaluate_pr(pr, allow_draft=True, authority_mode="three_principal")
    assert any("CHANGES_REQUESTED" in err for err in errors), errors


def test_legacy_authority_mode_is_rejected_everywhere() -> None:
    from tau import composition
    from tau.adapters.config import config
    from tau.app.pr import sync
    from tau.domain.pr_gate import VALID_AUTHORITY_MODES, evaluate_ready_guard

    assert frozenset({"three_principal", "review_quorum"}) == VALID_AUTHORITY_MODES
    assert "legacy" not in VALID_AUTHORITY_MODES
    with (
        config.scope({"pr": {"authority_mode": "legacy"}}),
        pytest.raises(ValueError, match="Unsupported authority_mode 'legacy'"),
    ):
        composition.pr_authority_mode()
    assert check_review_authority(event="APPROVE", authority_mode="legacy") is not None
    assert any(
        "Unsupported authority_mode" in err
        for err in evaluate_pr(PullRequest(), allow_draft=True, authority_mode="legacy")
    )
    assert any(
        "Unsupported authority_mode" in err
        for err in evaluate_ready_guard(PullRequest(), authority_mode="legacy")
    )
    with pytest.raises(ValueError, match="Unsupported authority_mode 'legacy'"):
        sync(1, gh=_FakeReadyForge(PullRequest()), git=_FakeGit(), authority_mode="legacy")


def test_pr_creator_and_pr_forge_fail_closed_without_broker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau import composition
    from tau.adapters.config import config

    monkeypatch.delenv("TAU_JOURNAL_URL", raising=False)
    monkeypatch.delenv("TAU_JOURNAL_TOKEN", raising=False)
    with config.scope({"broker": {"url": "", "bearer_token": ""}}):
        creator = composition.pr_creator(repo="e0da/tau")
        forge = composition.pr_forge(repo="e0da/tau")
        with pytest.raises(RuntimeError, match="broker token is required"):
            creator.create_pr(title="t", body="b", base="main", draft=True)
        with pytest.raises(RuntimeError, match="broker token is required"):
            forge.mark_ready(1)

    monkeypatch.setattr(composition, "origin_repo_slug", lambda: None)
    with pytest.raises(ValueError, match="Cannot resolve GitHub repository"):
        composition.pr_creator()


def test_review_token_fails_closed_without_broker_even_with_legacy_env_var(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau.adapters import env, gh_app

    monkeypatch.delenv("TAU_JOURNAL_URL", raising=False)
    monkeypatch.delenv("TAU_JOURNAL_TOKEN", raising=False)
    with env.scope(
        {
            "TAU_BROKER_URL": "",
            "TAU_BROKER_BEARER_TOKEN": "",
            "TAU_BROKER_REVIEW_BEARER_TOKEN": "",
            "TAU_PR_REVIEW_TOKEN_COMMAND": "echo legacy-token",
        }
    ):
        monkeypatch.setattr(gh_app, "config", load_config())
        assert gh_app.review_token("e0da/tau") is None


def test_broker_http_requires_error_key_and_sends_capability() -> None:
    captured: list[tuple[str, dict[str, Any]]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            captured.append((self.path, body))
            if self.path == "/v1/broker/git-credential":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(
                    json.dumps(
                        {
                            "username": "x-access-token",
                            "password": "tok",
                            "expires_at": "2026-12-29T00:00:00Z",
                        }
                    ).encode("utf-8")
                )
            else:
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(
                    json.dumps({"allowed": False, "reason": "legacy_alias"}).encode("utf-8")
                )

    with _fake_broker_server(Handler) as base_url:
        broker = HttpCredentialBroker(base_url=base_url, bearer_token="tok-secret")  # noqa: S106
        broker.mint_git_credential(
            principal="principal.integrator_app",
            repo="e0da/tau",
            capability="push_branch",
        )
        denied = broker.check_auto_merge(
            principal="principal.integrator_app",
            repo="e0da/tau",
            pr_number=7,
            base_branch="feat/stack-1",
        )
    assert captured[0] == (
        "/v1/broker/git-credential",
        {
            "principal": "principal.integrator_app",
            "repo": "e0da/tau",
            "capability": "push_branch",
        },
    )
    assert denied == AutoMergeCheckResult(allowed=False, reason="denied", audit_id=None)


def test_composition_and_pr_ready_refuse_journal_fallback_and_blank_principal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau import composition
    from tau.adapters import env
    from tau.adapters.config import config

    with (
        env.scope(
            {
                "TAU_BROKER_URL": "",
                "TAU_BROKER_BEARER_TOKEN": "",
                "TAU_JOURNAL_URL": "http://127.0.0.1:4099",
                "TAU_JOURNAL_TOKEN": "journal-secret",
            }
        ),
        monkeypatch.context() as mp,
    ):
        mp.setattr("tau.adapters.config.config", load_config())
        assert composition.auto_merge_checker() is None

    with (
        config.scope({"pr": {"integrator_principal": "   "}}),
        pytest.raises(ValueError, match=r"pr\.integrator_principal"),
    ):
        composition.pr_integrator_principal()

    verdict_12 = _verdict_summary(12, _HEAD_SHA)
    main_pr = PullRequest(
        author_login="alice",
        base_ref_name="main",
        head_ref_oid=_HEAD_SHA,
        is_draft=True,
        merge_state_status="CLEAN",
        mergeable="MERGEABLE",
        review_decision="APPROVED",
        unresolved_threads=0,
        body=_VALID_PR_BODY,
        reviews=(
            {
                "author": {"login": "e0da-review[bot]"},
                "state": "COMMENTED",
                "body": verdict_12,
                "commit": {"oid": _HEAD_SHA},
                "submittedAt": "2026-12-20T01:00:00Z",
            },
        ),
        status_check_rollup=(
            {"name": "ci / tau CI", "status": "COMPLETED", "conclusion": "SUCCESS"},
            {
                "name": REVIEW_CHECK_NAME,
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "headSha": _HEAD_SHA,
                "output": {"summary": verdict_12},
            },
        ),
    )

    class _NeverChecker:
        def check_auto_merge(self, **_: object) -> AutoMergeCheckResult:
            pytest.fail("check_auto_merge must not run without an explicit principal")

    with pytest.raises(ValueError, match="principal is required"):
        pr_ready(
            12,
            gh=_FakeReadyForge(main_pr),
            git=_FakeGit(),
            arm_auto_merge=True,
            auto_merge_checker=_NeverChecker(),
            principal=None,
        )


def test_cli_check_run_and_stack_report_broker_and_principal_errors_cleanly(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from tau.adapters.config import config
    from tau.composition import actions
    from tau.entrypoints.cli import main as cli_main

    def _fail_create(**_: object) -> int:
        raise BrokerHttpError("review broker bearer token is not configured")

    def _fail_check(**_: object) -> int:
        raise ValueError("pr.review_principal must not be empty")

    monkeypatch.setattr(actions, "ci_check_run_create", _fail_create)
    monkeypatch.setattr(actions, "ci_check_run_check", _fail_check)

    with pytest.raises(SystemExit) as create_exc:
        cli_main(
            [
                "ci",
                "check-run",
                "create",
                "--repo",
                "e0da/tau",
                "--sha",
                "abc1234",
                "--name",
                "tau / review",
                "--conclusion",
                "success",
            ]
        )
    assert create_exc.value.code == 1
    assert "ERROR: review broker bearer token is not configured" in capsys.readouterr().err

    with pytest.raises(SystemExit) as check_exc:
        cli_main(
            [
                "ci",
                "check-run",
                "check",
                "--repo",
                "e0da/tau",
                "--name",
                "tau / review",
                "--max-age-hours",
                "24",
            ]
        )
    assert check_exc.value.code == 1
    assert "ERROR: pr.review_principal must not be empty" in capsys.readouterr().err

    with (
        config.scope({"pr": {"integrator_principal": "   "}}),
        pytest.raises(SystemExit) as stack_exc,
    ):
        cli_main(["stack", "status"])
    assert stack_exc.value.code == 1
    assert "ERROR: pr.integrator_principal must not be empty" in capsys.readouterr().err


def test_broker_http_wraps_remote_disconnected_as_broker_http_error() -> None:
    class DropConnectionHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            self.close_connection = True

    with _fake_broker_server(DropConnectionHandler) as base_url:
        broker = HttpCredentialBroker(base_url=base_url, bearer_token="tok")  # noqa: S106
        with pytest.raises(BrokerHttpError, match="broker request failed"):
            broker.mint_git_credential(
                principal="principal.integrator_app",
                repo="e0da/tau",
                capability="push_branch",
            )
