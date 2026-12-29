"""The PR gate reads GitHub's own verdicts: review decision, checks at head, and draft state."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from tau.adapters.gh_pr import SubprocessGh
from tau.app.pr import check, merge, ready
from tau.contracts.pr import PullRequest, Review
from tau.domain.pr_gate import (
    REVIEW_CHECK_NAME,
    approved_commits,
    evaluate_pr,
    merge_state_error,
)
from tau.testing.fakes.git import Committed, FakeGit

SHA_A = "a" * 40
SHA_B = "b" * 40
NO_GIT = FakeGit(())


def run(
    name: str,
    conclusion: str,
    started: str = "2026-12-10T01:00:00Z",
    *,
    workflow: str = "CI",
) -> dict[str, object]:
    return {
        "__typename": "CheckRun",
        "name": name,
        "workflowName": workflow,
        "status": "COMPLETED",
        "conclusion": conclusion,
        "startedAt": started,
    }


GREEN = [run("Repo Checks", "SUCCESS"), run(REVIEW_CHECK_NAME, "SUCCESS", workflow="")]
VALID_BODY = (
    "As a **maintainer**, I can **rely on PR checks**, so that **merges stay safe**.\n\n"
    "## Verification\n\n- **Passing checks (Green):** `mise run check`\n\n"
    "## Defenses\n\n- Defense: none added\n\n"
    "## Principles Cited\n\n- **Prove It Works:** tested end-to-end.\n"
)


def payload(
    *,
    decision: str = "APPROVED",
    draft: bool = False,
    checks: list[dict[str, object]] | None = None,
    merge_state: str = "CLEAN",
    body: str = VALID_BODY,
) -> PullRequest:
    return PullRequest(
        base_ref_name="main",
        unresolved_threads=0,
        head_ref_oid=SHA_A,
        is_draft=draft,
        merge_state_status=merge_state,
        review_decision=decision,
        status_check_rollup=tuple(GREEN if checks is None else checks),
        body=body,
    )


def test_an_approved_green_ready_pr_passes() -> None:
    assert evaluate_pr(payload(), allow_draft=False) == []


@pytest.mark.parametrize("decision", ["REVIEW_REQUIRED", "CHANGES_REQUESTED", ""])
def test_anything_but_a_current_approval_is_refused(decision: str) -> None:
    errors = evaluate_pr(replace(payload(), review_decision=decision), allow_draft=False)
    assert any("review" in e.lower() for e in errors)


def test_a_draft_is_refused_for_merge_but_allowed_for_ready() -> None:
    assert any("draft" in e for e in evaluate_pr(payload(draft=True), allow_draft=False))
    assert evaluate_pr(payload(draft=True), allow_draft=True) == []


def test_a_superseded_cancelled_run_does_not_block_its_successful_rerun() -> None:
    checks = [
        run("Repo Checks", "CANCELLED", "2026-12-10T01:00:00Z"),
        run("Repo Checks", "SUCCESS", "2026-12-10T01:05:00Z"),
        run(REVIEW_CHECK_NAME, "SUCCESS", workflow=""),
    ]
    assert evaluate_pr(payload(checks=checks), allow_draft=False) == []


def test_the_latest_run_of_a_check_decides_even_when_it_fails() -> None:
    checks = [
        run("Repo Checks", "SUCCESS", "2026-12-10T01:00:00Z"),
        run("Repo Checks", "FAILURE", "2026-12-10T01:05:00Z"),
    ]
    assert any("Repo Checks" in e for e in evaluate_pr(payload(checks=checks), allow_draft=False))


@pytest.mark.parametrize(
    ("checks", "needle"),
    [
        ([], "no CI checks"),
        ([run("Lint", "FAILURE")], "Lint"),
        ([run("Lint", "CANCELLED")], "Lint"),
        ([run("Lint", "TIMED_OUT")], "Lint"),
        ([{**run("Build", ""), "status": "IN_PROGRESS"}], "Build"),
        ([run("A", "SKIPPED"), run("B", "SKIPPED")], "SKIPPED"),
        ([{"context": "ci/ext", "state": "PENDING"}], "ci/ext"),
        ([{"context": "ci/ext", "state": "ERROR"}], "ci/ext"),
    ],
)
def test_checks_that_are_not_green_are_refused(
    checks: list[dict[str, object]], needle: str
) -> None:
    errors = evaluate_pr(replace(payload(), status_check_rollup=tuple(checks)), allow_draft=False)
    assert any(needle in e for e in errors)


def test_skipped_and_neutral_checks_pass_beside_a_success() -> None:
    checks = [
        run("Repo Checks", "SUCCESS"),
        run(REVIEW_CHECK_NAME, "SUCCESS", workflow=""),
        run("Optional", "SKIPPED"),
        run("N", "NEUTRAL"),
    ]
    assert evaluate_pr(payload(checks=checks), allow_draft=False) == []
    status: list[dict[str, object]] = [
        {"context": "ci/ext", "state": "SUCCESS"},
        run(REVIEW_CHECK_NAME, "SUCCESS", workflow=""),
    ]
    assert evaluate_pr(payload(checks=status), allow_draft=False) == []


@dataclass
class FakePR:
    number: int
    head_sha: str = SHA_A
    is_draft: bool = True
    decision: str = "REVIEW_REQUIRED"
    green: bool = True
    merge_state: str = "CLEAN"
    mergeable: str = "MERGEABLE"
    checks: list[dict[str, object]] | None = None
    merged_sha: str | None = None


@dataclass
class FakeGh:
    """In-memory GitHub: a push dismisses the approval, as the ruleset does."""

    prs: dict[int, FakePR]
    stack: list[int] = field(default_factory=list)
    fail_stack_lookup: bool = False
    on_before_merge: Callable[[int], None] | None = None
    on_after_merge: Callable[[int], None] | None = None

    def reviews(self, pr_number: int) -> list[Review]:
        return []

    def approve(self, pr_number: int, *, head_sha: str, body: str) -> int:
        return 0

    def view_pr(self, pr_number: int) -> PullRequest:
        pr = self.prs[pr_number]
        if pr.checks is not None:
            rollup = list(pr.checks)
        else:
            rollup = [run("Repo Checks", "SUCCESS" if pr.green else "FAILURE")]
            if pr.decision == "APPROVED":
                rollup.append(run(REVIEW_CHECK_NAME, "SUCCESS", workflow=""))
        return PullRequest(
            base_ref_name="main",
            unresolved_threads=0,
            head_ref_oid=pr.head_sha,
            is_draft=pr.is_draft,
            merge_state_status=pr.merge_state,
            mergeable=pr.mergeable,
            review_decision=pr.decision,
            status_check_rollup=tuple(rollup),
            body=VALID_BODY,
        )

    def stack_prs(self, pr_number: int) -> list[int]:
        if self.fail_stack_lookup:
            raise RuntimeError("gh stack view failed")
        return list(self.stack) if pr_number in self.stack else [pr_number]

    def mark_ready(self, pr_number: int) -> int:
        self.prs[pr_number].is_draft = False
        return 0

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        if self.on_before_merge is not None:
            self.on_before_merge(pr_number)
        pr = self.prs[pr_number]
        if pr.head_sha != head_sha or pr.decision != "APPROVED":
            return 1
        pr.merged_sha = head_sha
        if self.on_after_merge is not None:
            self.on_after_merge(pr_number)
        return 0


def test_ready_marks_an_approved_green_draft_ready_and_refuses_an_unapproved_one() -> None:
    approved = FakePR(1, decision="APPROVED")
    unapproved = FakePR(2)
    gh = FakeGh({1: approved, 2: unapproved})
    assert ready(1, gh=gh, git=NO_GIT) == 0 and not approved.is_draft
    assert ready(2, gh=gh, git=NO_GIT) == 1 and unapproved.is_draft


@pytest.mark.parametrize("state", ["BLOCKED", "DIRTY", "BEHIND", "UNSTABLE", "UNKNOWN", ""])
def test_anything_but_clean_merge_state_is_refused(state: str) -> None:
    err = merge_state_error(replace(payload(), merge_state_status=state))
    assert err is not None and "clean" in err.lower()


def test_draft_merge_state_allowed_only_for_draft_and_evaluate_pr_ignores_unstable() -> None:
    assert (
        merge_state_error(
            replace(payload(draft=True), merge_state_status="DRAFT"), allow_draft_state=True
        )
        is None
    )
    assert (
        merge_state_error(
            replace(payload(draft=False), merge_state_status="DRAFT"), allow_draft_state=True
        )
        is not None
    )
    assert merge_state_error(replace(payload(draft=True), merge_state_status="DRAFT")) is not None
    assert evaluate_pr(replace(payload(), merge_state_status="UNSTABLE"), allow_draft=False) == []


def test_draft_blocked_by_review_required_allowed_only_for_draft_target() -> None:
    draft_review_required = replace(
        payload(draft=True),
        merge_state_status="BLOCKED",
        review_decision="REVIEW_REQUIRED",
    )
    assert merge_state_error(draft_review_required, allow_draft_state=True) is None
    # Non-draft PR or downstack PR (allow_draft_state=False) must still refuse BLOCKED.
    assert merge_state_error(draft_review_required, allow_draft_state=False) is not None
    assert (
        merge_state_error(replace(draft_review_required, is_draft=False), allow_draft_state=True)
        is not None
    )
    # Draft PR blocked for any reason other than REVIEW_REQUIRED must still fail closed.
    for decision in ("APPROVED", "CHANGES_REQUESTED", ""):
        assert (
            merge_state_error(
                replace(draft_review_required, review_decision=decision),
                allow_draft_state=True,
            )
            is not None
        )


def test_ready_use_case_negative_controls_for_blocked_draft_review_required() -> None:
    """End-to-end ready() controls: BLOCKED+REVIEW_REQUIRED passes ONLY when all evidence passes."""
    green_checks: list[dict[str, object]] = [
        {
            "name": "ci / tau CI",
            "status": "COMPLETED",
            "conclusion": "SUCCESS",
            "workflowName": "CI",
        },
        {"name": "tau / review", "status": "COMPLETED", "conclusion": "SUCCESS"},
    ]
    # 1. Exact #810 shape: Draft + BLOCKED + REVIEW_REQUIRED + green CI + green tau / review -> OK.
    ok_draft = FakePR(
        810,
        is_draft=True,
        decision="REVIEW_REQUIRED",
        merge_state="BLOCKED",
        checks=list(green_checks),
    )
    assert ready(810, gh=FakeGh({810: ok_draft}), git=NO_GIT) == 0
    assert not ok_draft.is_draft

    # 2. Negative control: failed CI check must refuse even with BLOCKED + REVIEW_REQUIRED.
    failed_ci = FakePR(
        811,
        is_draft=True,
        decision="REVIEW_REQUIRED",
        merge_state="BLOCKED",
        checks=[
            {
                "name": "ci / tau CI",
                "status": "COMPLETED",
                "conclusion": "FAILURE",
                "workflowName": "CI",
            },
            {"name": "tau / review", "status": "COMPLETED", "conclusion": "SUCCESS"},
        ],
    )
    assert ready(811, gh=FakeGh({811: failed_ci}), git=NO_GIT) == 1
    assert failed_ci.is_draft

    # 3. Negative control: pending CI check must refuse.
    pending_ci = FakePR(
        812,
        is_draft=True,
        decision="REVIEW_REQUIRED",
        merge_state="BLOCKED",
        checks=[
            {
                "name": "ci / tau CI",
                "status": "IN_PROGRESS",
                "conclusion": "",
                "workflowName": "CI",
            },
            {"name": "tau / review", "status": "COMPLETED", "conclusion": "SUCCESS"},
        ],
    )
    assert ready(812, gh=FakeGh({812: pending_ci}), git=NO_GIT) == 1
    assert pending_ci.is_draft

    # 4. Negative control: missing tau / review Check Run must refuse.
    missing_review = FakePR(
        813,
        is_draft=True,
        decision="REVIEW_REQUIRED",
        merge_state="BLOCKED",
        checks=[
            {
                "name": "ci / tau CI",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "workflowName": "CI",
            },
        ],
    )
    assert ready(813, gh=FakeGh({813: missing_review}), git=NO_GIT) == 1
    assert missing_review.is_draft

    # 5. Negative control: merge conflict must refuse even with BLOCKED + REVIEW_REQUIRED.
    conflicting = FakePR(
        814,
        is_draft=True,
        decision="REVIEW_REQUIRED",
        merge_state="BLOCKED",
        mergeable="CONFLICTING",
        checks=list(green_checks),
    )
    assert ready(814, gh=FakeGh({814: conflicting}), git=NO_GIT) == 1
    assert conflicting.is_draft

    # 6. Negative control: CHANGES_REQUESTED must refuse.
    changes_req = FakePR(
        815,
        is_draft=True,
        decision="CHANGES_REQUESTED",
        merge_state="BLOCKED",
        checks=list(green_checks),
    )
    assert ready(815, gh=FakeGh({815: changes_req}), git=NO_GIT) == 1
    assert changes_req.is_draft

    # 7. Negative control: downstack PR with BLOCKED must still refuse target ready().
    downstack_blocked = FakePR(
        816,
        is_draft=True,
        decision="REVIEW_REQUIRED",
        merge_state="BLOCKED",
        checks=list(green_checks),
    )
    target_pr = FakePR(
        817,
        is_draft=True,
        decision="REVIEW_REQUIRED",
        merge_state="BLOCKED",
        checks=list(green_checks),
    )
    assert (
        ready(
            817, gh=FakeGh({816: downstack_blocked, 817: target_pr}, stack=[816, 817]), git=NO_GIT
        )
        == 1
    )
    assert target_pr.is_draft


def test_ready_refuses_when_target_or_downstack_pr_is_not_clean_and_ignores_upstack(
    capsys: pytest.CaptureFixture[str],
) -> None:
    bottom = FakePR(10, is_draft=False, decision="APPROVED", merge_state="BLOCKED")
    target = FakePR(11, is_draft=True, decision="APPROVED", merge_state="DRAFT")
    top = FakePR(12, is_draft=True, decision="REVIEW_REQUIRED", merge_state="BLOCKED")
    gh = FakeGh({10: bottom, 11: target, 12: top}, stack=[10, 11, 12])

    assert ready(11, gh=gh, git=NO_GIT) == 1
    assert target.is_draft
    err = capsys.readouterr().err
    assert "#10" in err and "BLOCKED" in err

    # Once downstack is CLEAN, ready succeeds for a DRAFT target even while upstack is BLOCKED.
    bottom.merge_state = "CLEAN"
    assert ready(11, gh=gh, git=NO_GIT) == 0
    assert not target.is_draft


def test_subprocess_gh_stack_prs_discovers_unstacked_and_stacked_prs() -> None:
    import json
    import subprocess

    def pr_entry(
        num: int, head: str, base: str, *, head_repo: str = "e0da/tau"
    ) -> dict[str, object]:
        return {
            "number": num,
            "head": {"ref": head, "repo": {"full_name": head_repo}},
            "base": {"ref": base, "repo": {"full_name": "e0da/tau"}},
        }

    open_prs = [
        pr_entry(10, "branch-1", "main"),
        pr_entry(11, "branch-2", "branch-1"),
        pr_entry(12, "branch-3", "branch-2"),
        pr_entry(99, "solo", "main"),
        pr_entry(50, "feature", "main", head_repo="fork/tau"),
        pr_entry(51, "child", "feature"),
        pr_entry(60, "root", "main"),
        pr_entry(61, "sib-a", "root"),
        pr_entry(62, "sib-b", "root"),
        pr_entry(70, "dup-head", "main"),
        pr_entry(71, "dup-head", "release"),
        pr_entry(72, "next", "dup-head"),
    ]

    def fake_run(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        stdout = "\n".join(json.dumps(item) for item in open_prs)
        return subprocess.CompletedProcess(args=["gh"], returncode=0, stdout=stdout, stderr="")

    gh = SubprocessGh(run=fake_run)
    assert gh.stack_prs(11) == [10, 11, 12]
    assert gh.stack_prs(99) == [99]
    # Fork PR head ("fork/tau", "feature") does not match upstream base ("e0da/tau", "feature").
    assert gh.stack_prs(51) == [51]
    with pytest.raises(RuntimeError, match="Ambiguous stack children"):
        gh.stack_prs(60)
    with pytest.raises(RuntimeError, match="Ambiguous stack parents"):
        gh.stack_prs(72)
    with pytest.raises(RuntimeError, match="not found among open PRs"):
        gh.stack_prs(376)


def test_ready_refuses_when_stack_lookup_fails(capsys: pytest.CaptureFixture[str]) -> None:
    pr = FakePR(15, is_draft=True, decision="APPROVED", merge_state="CLEAN")
    gh = FakeGh({15: pr}, fail_stack_lookup=True)
    assert ready(15, gh=gh, git=NO_GIT) == 1
    assert pr.is_draft
    assert "stack lookup failed" in capsys.readouterr().err


def test_merge_pins_each_head_and_reports_a_half_merged_stack(
    capsys: pytest.CaptureFixture[str],
) -> None:
    raced = FakePR(20, is_draft=False, decision="APPROVED")

    def push(_num: int) -> None:
        raced.head_sha = SHA_B

    assert merge(20, gh=FakeGh({20: raced}, on_before_merge=push), git=NO_GIT) == 1
    assert raced.merged_sha is None

    lower = FakePR(21, is_draft=False, decision="APPROVED")
    upper = FakePR(22, is_draft=False, decision="APPROVED")

    def dismiss_upper(num: int) -> None:
        if num == 21:
            upper.decision = "REVIEW_REQUIRED"

    gh = FakeGh({21: lower, 22: upper}, stack=[21, 22], on_after_merge=dismiss_upper)
    assert merge(22, gh=gh, git=NO_GIT) == 1
    assert lower.merged_sha == SHA_A and upper.merged_sha is None
    err = capsys.readouterr().err
    assert "Merged: [21]" in err and "remaining: [22]" in err


def test_merge_fails_closed_on_stack_lookup_draft_and_red_layer() -> None:
    pr = FakePR(1, is_draft=False, decision="APPROVED")
    assert merge(1, gh=FakeGh({1: pr}, fail_stack_lookup=True), git=NO_GIT) == 1
    draft = FakePR(2, decision="APPROVED")
    assert merge(2, gh=FakeGh({2: draft}), git=NO_GIT) == 1
    red = FakePR(3, is_draft=False, decision="APPROVED", green=False)
    assert merge(3, gh=FakeGh({3: red}), git=NO_GIT) == 1
    assert pr.merged_sha is None and draft.merged_sha is None and red.merged_sha is None


class PRGateMachine(RuleBasedStateMachine):
    """A two-PR stack under pushes, reviews and CI: nothing merges unless every layer is valid."""

    def __init__(self) -> None:
        super().__init__()
        self.prs = {1: FakePR(1, green=False), 2: FakePR(2, green=False)}
        self.gh = FakeGh(self.prs, stack=[1, 2])
        self.invalid = False

    @rule(num=st.sampled_from([1, 2]), sha=st.sampled_from([SHA_A, SHA_B]))
    def push(self, num: int, sha: str) -> None:
        pr = self.prs[num]
        if pr.merged_sha is None and pr.head_sha != sha:
            pr.head_sha, pr.green, pr.decision = sha, False, "REVIEW_REQUIRED"

    @rule(
        num=st.sampled_from([1, 2]),
        decision=st.sampled_from(["APPROVED", "CHANGES_REQUESTED", "REVIEW_REQUIRED"]),
    )
    def review(self, num: int, decision: str) -> None:
        self.prs[num].decision = decision

    @rule(num=st.sampled_from([1, 2]), green=st.booleans())
    def ci(self, num: int, green: bool) -> None:
        self.prs[num].green = green

    @rule(num=st.sampled_from([1, 2]))
    def ready(self, num: int) -> None:
        pr = self.prs[num]
        if pr.merged_sha is None and ready(num, gh=self.gh, git=NO_GIT) == 0:
            self.invalid |= pr.decision != "APPROVED" or not pr.green

    @rule()
    def merge(self) -> None:
        if any(p.merged_sha for p in self.prs.values()):
            return
        before = {n: (p.decision, p.green, p.is_draft) for n, p in self.prs.items()}
        if merge(2, gh=self.gh, git=NO_GIT) == 0:
            self.invalid |= any(d != "APPROVED" or not g or dr for d, g, dr in before.values())

    @invariant()
    def never_invalid(self) -> None:
        assert not self.invalid


PRGateMachine.TestCase.settings = settings(
    max_examples=100, stateful_step_count=20, derandomize=True, deadline=None
)
TestPRGateMachine = PRGateMachine.TestCase


def test_a_queued_rerun_is_newer_than_an_older_success() -> None:
    queued = {**run("Repo Checks", ""), "status": "QUEUED", "startedAt": None}
    checks = [run("Repo Checks", "SUCCESS", "2026-12-10T01:00:00Z"), queued]
    assert any("Repo Checks" in e for e in evaluate_pr(payload(checks=checks), allow_draft=False))


def test_status_contexts_are_ordered_by_created_at() -> None:
    checks: list[dict[str, object]] = [
        {"context": "ci/ext", "state": "FAILURE", "createdAt": "2026-12-10T01:05:00Z"},
        {"context": "ci/ext", "state": "SUCCESS", "createdAt": "2026-12-10T01:00:00Z"},
    ]
    assert any("ci/ext" in e for e in evaluate_pr(payload(checks=checks), allow_draft=False))


def test_a_payload_without_a_head_sha_is_refused() -> None:
    errors = evaluate_pr(replace(payload(), head_ref_oid=""), allow_draft=False)
    assert any("head" in e.lower() for e in errors)


def review(
    login: str, state: str, sha: str = SHA_A, at: str = "2026-12-10T02:00:00Z"
) -> dict[str, object]:
    return {"author": {"login": login}, "state": state, "commit": {"oid": sha}, "submittedAt": at}


def stacked(*reviews: dict[str, object]) -> PullRequest:
    """A layer whose base is another branch: GitHub computes no review decision for it."""
    return replace(
        payload(decision=""),
        base_ref_name="lower-layer",
        author_login="owner",
        reviews=tuple(reviews),
    )


def test_a_stacked_layer_passes_on_an_approval_at_its_head() -> None:
    assert evaluate_pr(stacked(review("bot", "APPROVED")), allow_draft=False) == []


@pytest.mark.parametrize(
    "reviews",
    [
        [],
        [review("owner", "APPROVED")],
        [review("bot", "APPROVED", SHA_B)],
        [review("bot", "COMMENTED")],
        [review("bot", "DISMISSED")],
        [
            review("bot", "APPROVED", at="2026-12-10T02:00:00Z"),
            review("bot", "CHANGES_REQUESTED", at="2026-12-10T03:00:00Z"),
        ],
        [review("bot", "APPROVED"), review("other", "CHANGES_REQUESTED")],
    ],
)
def test_a_stacked_layer_without_a_standing_approval_at_its_head_is_refused(
    reviews: list[dict[str, object]],
) -> None:
    errors = evaluate_pr(stacked(*reviews), allow_draft=False)
    assert any("review" in e.lower() for e in errors)


def test_a_later_approval_clears_the_same_reviewers_change_request() -> None:
    reviews = [
        review("bot", "CHANGES_REQUESTED", SHA_B, "2026-12-10T01:00:00Z"),
        review("bot", "COMMENTED", SHA_A, "2026-12-10T01:30:00Z"),
        review("bot", "APPROVED", SHA_A, "2026-12-10T02:00:00Z"),
    ]
    assert evaluate_pr(stacked(*reviews), allow_draft=False) == []


def test_a_main_based_pr_never_falls_back_to_reading_reviews() -> None:
    on_main = replace(stacked(review("bot", "APPROVED")), base_ref_name="main")
    assert any("review" in e.lower() for e in evaluate_pr(on_main, allow_draft=False))


@pytest.mark.parametrize("base", ["main", "lower-layer"])
def test_an_unresolved_review_thread_is_refused_on_any_base(base: str) -> None:
    approved = replace(stacked(review("bot", "APPROVED")), review_decision="APPROVED")
    pr = replace(approved, base_ref_name=base, unresolved_threads=1)
    assert any("thread" in e for e in evaluate_pr(pr, allow_draft=True))


def test_an_approval_of_the_same_patch_on_an_older_commit_counts() -> None:
    pr = stacked(review("bot", "APPROVED", SHA_B))
    assert evaluate_pr(pr, allow_draft=False, same_change=frozenset({SHA_B})) == []
    assert evaluate_pr(pr, allow_draft=False, same_change=frozenset()) != []


def test_a_later_change_request_outweighs_a_same_patch_approval() -> None:
    pr = stacked(
        review("bot", "APPROVED", SHA_B, "2026-12-10T01:00:00Z"),
        review("bot", "CHANGES_REQUESTED", SHA_A, "2026-12-10T02:00:00Z"),
    )
    assert evaluate_pr(pr, allow_draft=False, same_change=frozenset({SHA_B})) != []


def test_approved_commits_skip_the_author_and_reviews_without_a_commit() -> None:
    pr = stacked(
        review("bot", "APPROVED", SHA_B),
        review("owner", "APPROVED", SHA_A),
        {"author": {"login": "bot"}, "state": "APPROVED", "commit": {}},
        review("bot", "COMMENTED", SHA_A),
    )
    assert approved_commits(pr) == [SHA_B]


class OnePR:
    def __init__(self, payload: PullRequest) -> None:
        self.payload = payload
        self.readied = False

    def view_pr(self, pr_number: int) -> PullRequest:
        return self.payload

    def stack_prs(self, pr_number: int) -> list[int]:
        return [pr_number]

    def reviews(self, pr_number: int) -> list[Review]:
        return []

    def approve(self, pr_number: int, *, head_sha: str, body: str) -> int:
        return 0

    def mark_ready(self, pr_number: int) -> int:
        self.readied = True
        return 0

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        return 0


def restacked(base: str = "lower-layer") -> PullRequest:
    return replace(
        stacked(review("bot", "APPROVED", SHA_B)),
        base_ref_name=base,
        base_ref_oid="d" * 40,
        commit_count=1,
    )


UPPER = {"upper.txt": "upper\n"}


def _restack(upper: dict[str, str], *, reviewed: dict[str, str] | None = None) -> FakeGit:
    """A layer approved at SHA_B, then replayed onto a moved base as SHA_A, with `upper` as its
    change there and `reviewed` its change at SHA_B."""
    return FakeGit(
        (
            Committed("lower", files={"lower.txt": "lower\n"}, tags=("lower",)),
            Committed("upper", files=UPPER if reviewed is None else reviewed, tags=(SHA_B,)),
            Committed("amended", files={"lower.txt": "amended\n"}, on="lower", tags=("d" * 40,)),
            Committed("upper", files=upper, tags=(SHA_A,)),
        )
    )


TWO_COMMITS = FakeGit(
    (
        Committed("lower", files={"lower.txt": "lower\n"}, tags=("lower",)),
        Committed("one", files={"one.txt": "1\n"}),
        Committed("two", files={"two.txt": "2\n"}, tags=(SHA_B,)),
        Committed("amended", files={"lower.txt": "amended\n"}, on="lower", tags=("d" * 40,)),
        Committed("one", files={"one.txt": "1\n"}),
        Committed("two", files={"two.txt": "2\n"}, tags=(SHA_A,)),
    )
)
BASE_MOVED_ON = FakeGit(
    (
        Committed("lower", files={"lower.txt": "lower\n"}, tags=("lower",)),
        Committed("upper", files=UPPER, tags=(SHA_B,)),
        Committed("amended", files={"lower.txt": "amended\n"}, on="lower", tags=("moved",)),
        Committed("upper", files=UPPER, tags=(SHA_A,)),
        Committed("more lower", files={"lower2.txt": "more\n"}, on="moved", tags=("d" * 40,)),
    )
)


@pytest.mark.parametrize(
    ("git", "commits"),
    [
        (_restack(UPPER), 1),
        (TWO_COMMITS, 2),
        (BASE_MOVED_ON, 1),
    ],
    ids=["one commit", "two commits", "the base moved on"],
)
def test_ready_keeps_a_stacked_approval_across_a_restack(git: FakeGit, commits: int) -> None:
    gh = OnePR(replace(restacked(), commit_count=commits))
    assert ready(1, gh=gh, git=git) == 0
    assert gh.readied


@pytest.mark.parametrize(
    ("git", "commits"),
    [
        (_restack({"upper.txt": "upper, edited\n"}), 1),
        (_restack(UPPER), 0),
        (_restack({}, reviewed={}), 1),
        (FakeGit(()), 1),
    ],
    ids=["an edit", "no commits", "an empty change", "git cannot compare"],
)
def test_ready_refuses_a_stacked_approval_of_another_change(git: FakeGit, commits: int) -> None:
    gh = OnePR(replace(restacked(), commit_count=commits, is_draft=False))
    assert merge(1, gh=gh, git=git) == 1
    assert not gh.readied


class Untouched(FakeGit):
    """A git port that fails the test when the gate consults it."""

    def has_commit(self, revision: str) -> bool:
        raise AssertionError(f"the gate consulted git about {revision}")


def test_ready_never_compares_patches_for_a_main_based_pr() -> None:
    gh = OnePR(replace(restacked("main"), review_decision="REVIEW_REQUIRED", is_draft=False))
    assert merge(1, gh=gh, git=Untouched(_restack(UPPER).history)) == 1


def test_ready_fetches_a_reviewed_commit_origin_alone_holds() -> None:
    lower, upper, *rest = _restack(UPPER).history
    origin_only = replace(upper, tags=(SHA_B, "reviewed"))
    git = FakeGit((lower, origin_only, *rest), frozenset({"reviewed"}))
    assert not git.has_commit(SHA_B)
    assert ready(1, gh=OnePR(restacked()), git=git) == 0


def test_a_comparison_git_refuses_does_not_end_the_search() -> None:
    lost = review("bot", "APPROVED", "c" * 40, "2026-12-10T01:00:00Z")
    gh = OnePR(replace(restacked(), reviews=(lost, review("bot", "APPROVED", SHA_B))))
    assert ready(1, gh=gh, git=_restack(UPPER)) == 0


def test_merge_keeps_a_stacked_approval_across_a_restack() -> None:
    assert merge(1, gh=OnePR(restacked()), git=_restack(UPPER)) == 0
    assert merge(1, gh=OnePR(restacked()), git=_restack({"upper.txt": "edited\n"})) == 1


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("ex/lib/tau_web/live/deck_live.ex", True),
        ("ex/lib/tau_web/live/deck_live.html.heex", True),
        ("ex/lib/tau_web/components/core_components.ex", True),
        ("ex/assets/css/app.css", True),
        ("ex/assets/js/app.js", True),
        ("web/src/Card.tsx", True),
        ("py/tau/domain/pr_gate.py", False),
        ("docs/specs/multimodal-parallel-ladder.md", False),
        ("", False),
    ],
)
def test_is_ui_file_classifies_ui_surfaces(path: str, expected: bool) -> None:
    from tau.domain.pr_gate import is_ui_file

    assert is_ui_file(path) is expected


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (VALID_BODY, False),
        (f"{VALID_BODY}\n![Demo](docs/assets/dashboard-demo/01-deck-slot-header.png)\n", True),
        (f"{VALID_BODY}\n<img src='https://example.com/shot.png' alt='shot'>\n", True),
        (f"{VALID_BODY}\n<video src='https://example.com/demo.mp4'></video>\n", True),
        (f"{VALID_BODY}\nhttps://github.com/user-attachments/assets/abc-123\n", True),
        (f"{VALID_BODY}\nSee docs/assets/dashboard-demo/swipe-3-cards.gif\n", False),
        (f"{VALID_BODY}\n`![alt](x.png)`\n", False),
        (f"{VALID_BODY}\n```md\n![alt](x.png)\n```\n", False),
        (f"{VALID_BODY}\n<!-- ![hidden](docs/assets/dashboard-demo/01.png) -->\n", False),
    ],
)
def test_body_has_visual_evidence_detects_inline_media(body: str, expected: bool) -> None:
    from tau.domain.pr_gate import body_has_visual_evidence

    assert body_has_visual_evidence(body) is expected


def test_ui_pr_without_visual_evidence_fails_ready_and_passes_with_screenshot() -> None:
    ui_pr_no_img = replace(
        payload(draft=True), files=({"path": "ex/lib/tau_web/live/deck_live.ex"},)
    )
    errors = evaluate_pr(ui_pr_no_img, allow_draft=True)
    assert any("#577" in e and "visual evidence" in e for e in errors)
    assert ready(1, gh=OnePR(ui_pr_no_img), git=NO_GIT) == 1

    ui_pr_with_img = replace(
        ui_pr_no_img,
        body=f"{VALID_BODY}\n![Deck](docs/assets/dashboard-demo/01-deck-slot-header.png)\n",
    )
    assert evaluate_pr(ui_pr_with_img, allow_draft=True) == []
    assert ready(1, gh=OnePR(ui_pr_with_img), git=NO_GIT) == 0


def test_pr_check_surfaces_visual_evidence_error_for_ui_pr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    ui_pr_no_img = replace(
        payload(draft=True), files=({"path": "ex/lib/tau_web/live/deck_live.ex"},)
    )
    assert check(1, gh=OnePR(ui_pr_no_img)) == 1
    err = capsys.readouterr().err
    assert "#577" in err and "visual evidence" in err

    ui_pr_with_img = replace(
        ui_pr_no_img,
        body=f"{VALID_BODY}\n![Deck](docs/assets/dashboard-demo/01-deck-slot-header.png)\n",
    )
    assert check(1, gh=OnePR(ui_pr_with_img)) == 0


def test_non_ui_pr_does_not_require_visual_evidence() -> None:
    non_ui_pr = replace(payload(draft=True), files=({"path": "py/tau/domain/pr_gate.py"},))
    assert evaluate_pr(non_ui_pr, allow_draft=True) == []
