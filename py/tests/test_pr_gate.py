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
from tau.domain.attack_lenses import FalsificationEvidence
from tau.domain.pr_gate import (
    REVIEW_CHECK_NAME,
    approved_commits,
    evaluate_pr,
    merge_state_error,
    ready_mergeability_error,
)
from tau.domain.verdict_record import (
    VERDICT_RECORD_VERSION,
    Axis12Check,
    ModelEvidenceChecklist,
    VerdictRecord,
    pr_body_digest,
    render_verdict_record_block,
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
    "## Summary\n\nScope: `py/tau/domain/pr_gate.py` (#527).\n\n"
    "## Verification\n\n"
    "- **Which repo?** This change names nothing private; overlay parts go to an overlay.\n"
    "- **Observed failure (Red) / Legacy pin:** `pytest py/tests/test_pr_gate.py` failed.\n"
    "- **Passing checks (Green):** `mise run check`\n\n"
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


def _verdict_summary(
    pr_number: int,
    head_sha: str,
    *,
    body: str = VALID_BODY,
    reviewer: str = "e0da-review[bot]",
) -> str:
    return f"Reviewer: {reviewer}\n\n" + render_verdict_record_block(
        VerdictRecord(
            schema_version=VERDICT_RECORD_VERSION,
            pr_number=pr_number,
            head_sha=head_sha,
            reviewer=reviewer,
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


@dataclass
class FakePR:
    number: int
    head_sha: str = SHA_A
    is_draft: bool = True
    decision: str = "REVIEW_REQUIRED"
    green: bool = True
    merge_state: str = "CLEAN"
    mergeable: str = "MERGEABLE"
    review_check: bool | None = None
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
        rollup = [run("Repo Checks", "SUCCESS" if pr.green else "FAILURE")]
        has_review_check = (
            pr.review_check if pr.review_check is not None else pr.decision == "APPROVED"
        )
        reviews: tuple[dict[str, object], ...] = ()
        if has_review_check:
            verdict_summary = _verdict_summary(pr_number, pr.head_sha)
            rollup.append(
                {
                    **run(REVIEW_CHECK_NAME, "SUCCESS", workflow=""),
                    "headSha": pr.head_sha,
                    "output": {"summary": verdict_summary},
                }
            )
            reviews = (
                {
                    "author": {"login": "e0da-review[bot]"},
                    "state": "COMMENTED",
                    "body": verdict_summary,
                    "commit": {"oid": pr.head_sha},
                    "submittedAt": "2026-12-10T01:00:00Z",
                },
            )
        return PullRequest(
            base_ref_name="main",
            unresolved_threads=0,
            head_ref_oid=pr.head_sha,
            is_draft=pr.is_draft,
            mergeable=pr.mergeable,
            merge_state_status=pr.merge_state,
            review_decision=pr.decision,
            reviews=reviews,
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
    assert err is not None
    if state != "DIRTY":
        assert "clean" in err.lower()


def test_ready_mergeability_requires_review_required_for_blocked_and_rejects_bad_states() -> None:
    assert (
        ready_mergeability_error(replace(payload(draft=True), merge_state_status="DRAFT")) is None
    )
    assert (
        ready_mergeability_error(
            replace(
                payload(draft=True),
                merge_state_status="BLOCKED",
                review_decision="REVIEW_REQUIRED",
            )
        )
        is None
    )
    assert (
        ready_mergeability_error(
            replace(
                payload(draft=False),
                merge_state_status="BLOCKED",
                review_decision="REVIEW_REQUIRED",
            )
        )
        is None
    )
    for bad_decision in ("APPROVED", "CHANGES_REQUESTED", ""):
        err = ready_mergeability_error(
            replace(
                payload(draft=True),
                merge_state_status="BLOCKED",
                review_decision=bad_decision,
            )
        )
        assert err is not None and "REVIEW_REQUIRED" in err
    assert (
        ready_mergeability_error(replace(payload(draft=False), merge_state_status="HAS_HOOKS"))
        is None
    )
    for is_draft in (True, False):
        for bad_state in ("DIRTY", "BEHIND", "UNKNOWN", "", "UNSTABLE"):
            assert (
                ready_mergeability_error(
                    replace(payload(draft=is_draft), merge_state_status=bad_state)
                )
                is not None
            )
        assert (
            ready_mergeability_error(
                replace(
                    payload(draft=is_draft), mergeable="CONFLICTING", merge_state_status="CLEAN"
                )
            )
            is not None
        )
    assert (
        ready_mergeability_error(replace(payload(draft=False), merge_state_status="DRAFT"))
        is not None
    )
    assert merge_state_error(replace(payload(draft=True), merge_state_status="DRAFT")) is not None
    assert evaluate_pr(replace(payload(), merge_state_status="UNSTABLE"), allow_draft=False) == []


def test_ready_allows_blocked_only_with_review_required_and_allows_draft() -> None:
    blocked_review_required = FakePR(
        30,
        is_draft=True,
        decision="REVIEW_REQUIRED",
        review_check=True,
        merge_state="BLOCKED",
    )
    assert ready(30, gh=FakeGh({30: blocked_review_required}), git=NO_GIT) == 0
    assert not blocked_review_required.is_draft

    draft_state = FakePR(31, is_draft=True, decision="APPROVED", merge_state="DRAFT")
    assert ready(31, gh=FakeGh({31: draft_state}), git=NO_GIT) == 0
    assert not draft_state.is_draft

    blocked_approved = FakePR(32, is_draft=True, decision="APPROVED", merge_state="BLOCKED")
    assert ready(32, gh=FakeGh({32: blocked_approved}), git=NO_GIT) == 1
    assert blocked_approved.is_draft


@pytest.mark.parametrize(
    ("merge_state", "mergeable"),
    [
        ("UNSTABLE", "MERGEABLE"),
        ("BEHIND", "MERGEABLE"),
        ("DIRTY", "MERGEABLE"),
        ("UNKNOWN", "MERGEABLE"),
        ("CLEAN", "CONFLICTING"),
    ],
)
def test_ready_refuses_unready_merge_states_and_conflicts(merge_state: str, mergeable: str) -> None:
    pr = FakePR(
        33, is_draft=True, decision="APPROVED", merge_state=merge_state, mergeable=mergeable
    )
    gh = FakeGh({33: pr})
    assert ready(33, gh=gh, git=NO_GIT) == 1
    assert pr.is_draft


def test_merge_refuses_ready_pr_with_blocked_merge_state_even_when_check_runs_pass(
    capsys: pytest.CaptureFixture[str],
) -> None:
    pr = FakePR(34, is_draft=False, decision="APPROVED", green=True, merge_state="BLOCKED")
    gh = FakeGh({34: pr})
    assert merge(34, gh=gh, git=NO_GIT) == 1
    assert pr.merged_sha is None
    assert "must be clean" in capsys.readouterr().err.lower()


def test_ready_refuses_when_downstack_pr_is_behind_draft_or_failing_checks_and_ignores_upstack(
    capsys: pytest.CaptureFixture[str],
) -> None:
    bottom = FakePR(
        10,
        is_draft=False,
        decision="REVIEW_REQUIRED",
        review_check=True,
        merge_state="BEHIND",
    )
    target = FakePR(11, is_draft=True, decision="APPROVED", merge_state="DRAFT")
    top = FakePR(12, is_draft=True, decision="REVIEW_REQUIRED", merge_state="BLOCKED")
    gh = FakeGh({10: bottom, 11: target, 12: top}, stack=[10, 11, 12])

    assert ready(11, gh=gh, git=NO_GIT) == 1
    assert target.is_draft
    err = capsys.readouterr().err
    assert "#10" in err and "BEHIND" in err

    # Downstack still draft is refused.
    bottom.merge_state = "DRAFT"
    bottom.is_draft = True
    assert ready(11, gh=gh, git=NO_GIT) == 1
    assert target.is_draft
    assert "still a draft" in capsys.readouterr().err.lower()

    # Downstack ready and mergeable but failing checks (_evaluate) is refused.
    bottom.is_draft = False
    bottom.merge_state = "BLOCKED"
    bottom.green = False
    assert ready(11, gh=gh, git=NO_GIT) == 1
    assert target.is_draft
    assert "#10" in capsys.readouterr().err

    # Once downstack is Ready, green, and mergeable (BLOCKED awaiting human REVIEW_REQUIRED),
    # ready succeeds for a DRAFT target while upstack is still Draft/BLOCKED.
    bottom.green = True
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

    def view_pr_body_and_files(self, pr_number: int) -> tuple[str, tuple[str, ...]]:
        del pr_number
        return self.payload.body, tuple(
            str(entry.get("path") or "") for entry in self.payload.files if entry.get("path")
        )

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
    approved_review = {
        **review("bot", "APPROVED", SHA_B),
        "body": _verdict_summary(1, SHA_B, reviewer="bot"),
    }
    head_verdict = _verdict_summary(1, SHA_A)
    head_comment: dict[str, object] = {
        "author": {"login": "e0da-review[bot]"},
        "state": "COMMENTED",
        "body": head_verdict,
        "commit": {"oid": SHA_A},
        "submittedAt": "2026-12-10T01:05:00Z",
    }
    return replace(
        stacked(approved_review, head_comment),
        base_ref_name=base,
        base_ref_oid="d" * 40,
        commit_count=1,
        status_check_rollup=(
            run("Repo Checks", "SUCCESS"),
            {
                **run(REVIEW_CHECK_NAME, "SUCCESS", workflow=""),
                "headSha": SHA_A,
                "output": {"summary": head_verdict},
            },
        ),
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
    approved = {
        **review("bot", "APPROVED", SHA_B),
        "body": _verdict_summary(1, SHA_B, reviewer="bot"),
    }
    base = restacked()
    gh = OnePR(replace(base, reviews=(lost, approved, base.reviews[-1])))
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

    ui_with_img_body = (
        f"{VALID_BODY}\n![Deck](docs/assets/dashboard-demo/01-deck-slot-header.png)\n"
    )
    ui_verdict = _verdict_summary(1, SHA_A, body=ui_with_img_body)
    ui_pr_with_img = replace(
        ui_pr_no_img,
        body=ui_with_img_body,
        reviews=(
            {
                "author": {"login": "e0da-review[bot]"},
                "state": "COMMENTED",
                "body": ui_verdict,
                "commit": {"oid": SHA_A},
                "submittedAt": "2026-12-10T01:00:00Z",
            },
        ),
        status_check_rollup=(
            run("Repo Checks", "SUCCESS"),
            {
                **run(REVIEW_CHECK_NAME, "SUCCESS", workflow=""),
                "headSha": SHA_A,
                "output": {"summary": ui_verdict},
            },
        ),
    )
    assert evaluate_pr(ui_pr_with_img, allow_draft=True) == []
    assert ready(1, gh=OnePR(ui_pr_with_img), git=NO_GIT) == 0


def test_pr_check_surfaces_visual_evidence_error_for_ui_pr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    ui_pr_no_img = replace(
        payload(draft=True), files=({"path": "ex/lib/tau_web/live/deck_live.ex"},)
    )
    assert check(1, body_reader=OnePR(ui_pr_no_img)) == 1
    err = capsys.readouterr().err
    assert "#577" in err and "visual evidence" in err

    ui_with_img_body = (
        f"{VALID_BODY}\n![Deck](docs/assets/dashboard-demo/01-deck-slot-header.png)\n"
    )
    ui_verdict = _verdict_summary(1, SHA_A, body=ui_with_img_body)
    ui_pr_with_img = replace(
        ui_pr_no_img,
        body=ui_with_img_body,
        reviews=(
            {
                "author": {"login": "e0da-review[bot]"},
                "state": "COMMENTED",
                "body": ui_verdict,
                "commit": {"oid": SHA_A},
                "submittedAt": "2026-12-10T01:00:00Z",
            },
        ),
        status_check_rollup=(
            run("Repo Checks", "SUCCESS"),
            {
                **run(REVIEW_CHECK_NAME, "SUCCESS", workflow=""),
                "headSha": SHA_A,
                "output": {"summary": ui_verdict},
            },
        ),
    )
    assert check(1, body_reader=OnePR(ui_pr_with_img)) == 0


def test_non_ui_pr_does_not_require_visual_evidence() -> None:
    non_ui_pr = replace(payload(draft=True), files=({"path": "py/tau/domain/pr_gate.py"},))
    assert evaluate_pr(non_ui_pr, allow_draft=True) == []
