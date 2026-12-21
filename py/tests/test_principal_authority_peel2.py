"""Adversarial tests for Model 0023 Peel 2 (#665): broker, check-runs, auto-merge, rulesets."""

from __future__ import annotations

import http.server
import json
import subprocess
import threading
from collections.abc import Generator, Mapping
from contextlib import contextmanager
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
from tau.contracts.pr import PullRequest, Review
from tau.domain.pr_gate import (
    REVIEW_CHECK_NAME,
    check_review_authority,
    evaluate_pr,
)
from tau.domain.ruleset import (
    build_protect_main_ruleset,
    diff_ruleset,
    validate_ruleset_invariants,
)
from tau.domain.stack import plan_auto_merge_pointer

_VALID_PR_BODY = (
    "As a **maintainer**, I can **enforce three-principal authority**, "
    "so that **automated agents cannot self-approve**.\n\n"
    "## Verification\n- pytest\n\n"
    "## Defenses\n- Model 0023\n\n"
    "## Principles Cited\n- Prove It Works\n"
)


# ---------------------------------------------------------------------------
# 1. Domain: check_review_authority & evaluate_pr
# ---------------------------------------------------------------------------


def test_check_review_authority_legacy_allows_approve() -> None:
    assert check_review_authority(event="APPROVE", authority_mode="legacy") is None
    assert (
        check_review_authority(event="APPROVE", authority_mode="legacy", as_check_run=True) is None
    )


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


def test_evaluate_pr_three_principal_accepts_tau_review_check_run() -> None:
    pr = PullRequest(
        author_login="alice",
        base_ref_name="main",
        head_ref_oid="abc1234",
        is_draft=False,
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
    # Legacy mode still requires GitHub reviewDecision == APPROVED
    legacy_errors = evaluate_pr(pr, allow_draft=False, authority_mode="legacy")
    assert any("Review decision" in e for e in legacy_errors)

    # Three-principal mode accepts passing `tau / review` check run
    tp_errors = evaluate_pr(pr, allow_draft=False, authority_mode="three_principal")
    assert tp_errors == []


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
    assert cfg.get("pr.authority_mode") == "legacy"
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

    # Allowed with --check-run: posts ONLY Check Run, NEVER PR APPROVE review
    rc_ok = pr_review_create(
        repo="e0da/tau",
        pr_number=1,
        commit_id="deadbeef",
        event="APPROVE",
        body="LGTM",
        as_check_run=True,
        authority_mode="three_principal",
        ports=ports,
    )
    assert rc_ok == 0
    assert reviews.calls == []
    assert len(checks.created) == 1
    assert checks.created[0]["fields"]["name"] == REVIEW_CHECK_NAME
    assert checks.created[0]["fields"]["conclusion"] == "success"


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
        ),
    )
    forge_non_main = _FakeReadyForge(non_main_pr)
    rc_bad = pr_ready(
        10, gh=forge_non_main, git=_FakeGit(), arm_auto_merge=True, request_reviewer="e0da"
    )
    assert rc_bad == 1
    assert forge_non_main.auto_merge_armed == []
    assert forge_non_main.ready_called == []

    main_pr = PullRequest(
        author_login="alice",
        base_ref_name="main",
        head_ref_oid="abc1234",
        is_draft=True,
        merge_state_status="CLEAN",
        mergeable="MERGEABLE",
        review_decision="APPROVED",
        unresolved_threads=0,
        body=_VALID_PR_BODY,
        status_check_rollup=(
            {"name": "ci / tau CI", "status": "COMPLETED", "conclusion": "SUCCESS"},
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

    gh = SubprocessGh(run=fake_run, repo="e0da/tau", token_provider=lambda: "minted-tok")
    assert gh.request_reviewer(9, "e0da") == 0
    assert gh.enable_auto_merge(9) == 0
    assert len(seen_env) == 2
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
    with pytest.raises(RulesetAdapterError, match="owner/name"):
        adapter.list_rulesets("not a valid slug/../../etc")
