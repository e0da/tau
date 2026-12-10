"""Hypothesis state machine & red-first tests for B4 (merge gate) and R-039 (pr ready)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from tau.app.pr import merge_stack_guarded, ready_pr_guarded
from tau.domain.pr_gate import evaluate_pr_merge_payload

FULL_SHA_A = "a" * 40
FULL_SHA_B = "b" * 40


@dataclass
class FakePR:
    number: int
    title: str = "fix(pr): harden merge gate"
    body: str = (
        "## Summary\nValid\n\n## Verification & Red-Green Receipt\n- green\n\nAuthor: claude"
    )
    head_sha: str = FULL_SHA_A
    base_sha: str = ""
    mergeable: str = "MERGEABLE"
    is_draft: bool = True
    checks_green: bool = True
    unresolved_threads: int = 0
    open_alerts: int = 0
    comments: list[dict[str, object]] = field(default_factory=list)
    merged_sha: str | None = None
    ready_sha: str | None = None


@dataclass
class FakeGh:
    """In-memory GhPort driving real ready_pr_guarded and merge_stack_guarded."""

    prs: dict[int, FakePR]
    stack: list[int] | None = None
    fail_stack_lookup: bool = False
    fail_threads_api: bool = False
    fail_alerts_api: bool = False
    push_on_mark_ready: str | None = None
    fail_mark_draft_times: int = 0
    on_before_merge: Callable[[int, str], None] | None = None
    on_after_merge: Callable[[int], None] | None = None

    def view_pr(self, pr_number: int) -> dict[str, object]:
        pr = self.prs[pr_number]
        codeql = (
            {"name": "CodeQL", "status": "COMPLETED", "conclusion": "SUCCESS"}
            if pr.checks_green
            else {"name": "CodeQL", "status": "IN_PROGRESS", "conclusion": ""}
        )
        return {
            "title": pr.title,
            "body": pr.body,
            "headRefOid": pr.head_sha,
            "baseRefOid": pr.base_sha,
            "mergeable": pr.mergeable,
            "isDraft": pr.is_draft,
            "comments": list(pr.comments),
            "reviews": [],
            "statusCheckRollup": [codeql],
        }

    def checks_green(self, pr_number: int) -> bool:
        return self.prs[pr_number].checks_green

    def unresolved_threads(self, pr_number: int) -> int:
        if self.fail_threads_api:
            raise RuntimeError("reviewThreads API error")
        return self.prs[pr_number].unresolved_threads

    def open_code_scanning_alerts(self, pr_number: int) -> int:
        if self.fail_alerts_api:
            raise RuntimeError("code-scanning alerts 404")
        return self.prs[pr_number].open_alerts

    def stack_prs(self, pr_number: int) -> list[int]:
        if self.fail_stack_lookup:
            raise RuntimeError("gh stack view failed")
        if self.stack and pr_number in self.stack:
            return list(self.stack)
        return [pr_number]

    def mark_ready(self, pr_number: int) -> int:
        pr = self.prs[pr_number]
        pr.is_draft = False
        pr.ready_sha = pr.head_sha
        if self.push_on_mark_ready is not None:
            pr.head_sha = self.push_on_mark_ready
        return 0

    def mark_draft(self, pr_number: int) -> int:
        if self.fail_mark_draft_times > 0:
            self.fail_mark_draft_times -= 1
            return 1
        pr = self.prs[pr_number]
        pr.is_draft = True
        pr.ready_sha = None
        return 0

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        if self.on_before_merge is not None:
            self.on_before_merge(pr_number, head_sha)
        pr = self.prs[pr_number]
        if pr.head_sha != head_sha:
            return 1
        pr.merged_sha = head_sha
        if self.on_after_merge is not None:
            self.on_after_merge(pr_number)
        return 0


def review_receipt(sha: str, reviewer: str = "gemini", verdict: str = "PASS") -> str:
    return (
        f"## Review Receipt\n- Reviewed SHA: `{sha}`\n- Reviewer: {reviewer}\n- Verdict: {verdict}"
    )


def test_ready_refuses_non_mergeable_pr_and_reverts_on_race_push() -> None:
    """R-039 + Findings #4 & #6: CONFLICTING/UNKNOWN stay draft; race push reverts to draft."""
    for state in ("CONFLICTING", "UNKNOWN", ""):
        pr = FakePR(
            number=10,
            mergeable=state,
            comments=[{"createdAt": "2026-12-08T01:00:00Z", "body": review_receipt(FULL_SHA_A)}],
        )
        gh = FakeGh({10: pr})
        assert ready_pr_guarded(10, gh=gh) == 1
        assert pr.is_draft is True

    raced = FakePR(
        number=11,
        comments=[{"createdAt": "2026-12-08T01:00:00Z", "body": review_receipt(FULL_SHA_A)}],
    )
    gh_race = FakeGh({11: raced}, push_on_mark_ready=FULL_SHA_B)
    assert ready_pr_guarded(11, gh=gh_race) == 1
    assert raced.is_draft is True


def test_ready_retries_draft_revert_and_reports_failed_revert(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Item #2: ready retries mark_draft on race push and reports state if revert fails."""
    flaky = FakePR(
        number=13,
        comments=[{"createdAt": "2026-12-08T01:00:00Z", "body": review_receipt(FULL_SHA_A)}],
    )
    gh_flaky = FakeGh({13: flaky}, push_on_mark_ready=FULL_SHA_B, fail_mark_draft_times=1)
    assert ready_pr_guarded(13, gh=gh_flaky) == 1
    assert flaky.is_draft is True
    assert "reverted to draft" in capsys.readouterr().err

    stuck = FakePR(
        number=14,
        comments=[{"createdAt": "2026-12-08T01:00:00Z", "body": review_receipt(FULL_SHA_A)}],
    )
    gh_stuck = FakeGh({14: stuck}, push_on_mark_ready=FULL_SHA_B, fail_mark_draft_times=5)
    assert ready_pr_guarded(14, gh=gh_stuck) == 1
    assert stuck.is_draft is False
    assert "FAILED to revert" in capsys.readouterr().err


def test_review_threads_paging_past_100() -> None:
    """PR 88: paging past 100 threads catches an unresolved thread on page 2."""
    from tau.adapters.gh_pr import count_unresolved_threads

    pages: dict[str | None, dict[str, object]] = {
        None: {
            "nodes": [{"isResolved": True} for _ in range(100)],
            "pageInfo": {"hasNextPage": True, "endCursor": "c100"},
        },
        "c100": {
            "nodes": [{"isResolved": False}],
            "pageInfo": {"hasNextPage": False, "endCursor": None},
        },
    }
    assert count_unresolved_threads(lambda cursor: pages[cursor]) == 1


def test_ready_and_merge_refuse_unresolved_threads_and_open_alerts() -> None:
    """PR 88 CodeQL hill-climb: unresolved review threads or open alerts block ready & merge."""
    for threads, alerts in ((1, 0), (0, 1)):
        pr = FakePR(
            number=30,
            is_draft=True,
            unresolved_threads=threads,
            open_alerts=alerts,
            comments=[{"createdAt": "2026-12-08T01:00:00Z", "body": review_receipt(FULL_SHA_A)}],
        )
        assert ready_pr_guarded(30, gh=FakeGh({30: pr})) == 1
        assert pr.is_draft is True
        pr.is_draft = False
        assert merge_stack_guarded(30, gh=FakeGh({30: pr})) == 1
        assert pr.merged_sha is None

    for fail_threads, fail_alerts in ((True, False), (False, True)):
        pr = FakePR(
            number=31,
            is_draft=True,
            comments=[{"createdAt": "2026-12-08T01:00:00Z", "body": review_receipt(FULL_SHA_A)}],
        )
        gh = FakeGh({31: pr}, fail_threads_api=fail_threads, fail_alerts_api=fail_alerts)
        assert ready_pr_guarded(31, gh=gh) == 1
        assert pr.is_draft is True
        pr.is_draft = False
        assert merge_stack_guarded(31, gh=gh) == 1
        assert pr.merged_sha is None


def test_real_tau_bold_colon_receipt_format_accepted() -> None:
    """Real tau receipts put the colon inside bold: `- **Reviewed SHA:** <sha>`."""
    real_sha = "e265d5860d70967332065be87cba8f6788d5854b"
    real_receipt = (
        "## Review Receipt\n\n"
        f"- **Reviewed SHA:** `{real_sha}`\n"
        "- **Reviewer:** Claude (Opus 5.5, independent cold review)\n"
        "- **Verdict:** PASS\n"
    )
    pr = FakePR(
        number=88,
        head_sha=real_sha,
        comments=[{"createdAt": "2026-12-08T23:22:00Z", "body": real_receipt}],
    )
    assert evaluate_pr_merge_payload(FakeGh({88: pr}).view_pr(88)) == []


def test_b4_rejects_short_sha_prose_sha_two_shas_and_missing_reviewer() -> None:
    """Item #4 + B4: short SHA, prose-only SHA, two SHA fields, and missing Reviewer fail."""
    cases = [
        review_receipt(FULL_SHA_A[:7]),
        f"## Review Receipt\nLooked at {FULL_SHA_A} in prose.\n- Reviewer: gemini\n- Verdict: PASS",
        f"## Review Receipt\n- Reviewed SHA: `{FULL_SHA_A}`\n- Verdict: PASS",
        (
            f"## Review Receipt\n- Reviewed SHA: `{FULL_SHA_A}`\n"
            f"- Reviewed SHA: `{FULL_SHA_B}`\n- Reviewer: gemini\n- Verdict: PASS"
        ),
    ]
    for body in cases:
        pr = FakePR(number=12, comments=[{"createdAt": "2026-12-08T01:00:00Z", "body": body}])
        assert evaluate_pr_merge_payload(FakeGh({12: pr}).view_pr(12)) != []


def test_b4_merge_pinned_head_and_half_merged_stack_reporting(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Items #1 & #3: push between check and merge fails; half-merged stack reports state."""
    pr_raced = FakePR(
        number=20,
        is_draft=False,
        comments=[{"createdAt": "2026-12-08T01:00:00Z", "body": review_receipt(FULL_SHA_A)}],
    )

    def push_mid_merge(num: int, _sha: str) -> None:
        if num == 20:
            pr_raced.head_sha = FULL_SHA_B

    gh_race = FakeGh({20: pr_raced}, on_before_merge=push_mid_merge)
    assert merge_stack_guarded(20, gh=gh_race) == 1
    assert pr_raced.merged_sha is None

    pr1 = FakePR(
        number=21,
        is_draft=False,
        comments=[{"createdAt": "2026-12-08T01:00:00Z", "body": review_receipt(FULL_SHA_A)}],
    )
    pr2 = FakePR(
        number=22,
        is_draft=False,
        comments=[{"createdAt": "2026-12-08T01:00:00Z", "body": review_receipt(FULL_SHA_A)}],
    )

    def conflict_upper(num: int) -> None:
        if num == 21:
            pr2.mergeable = "CONFLICTING"

    gh_half = FakeGh({21: pr1, 22: pr2}, stack=[21, 22], on_after_merge=conflict_upper)
    assert merge_stack_guarded(22, gh=gh_half) == 1
    assert pr1.merged_sha == FULL_SHA_A
    assert pr2.merged_sha is None
    err = capsys.readouterr().err
    assert "Merged: [21]" in err
    assert "remaining: [22]" in err
    assert "gh stack rebase" in err


def test_b4_merge_fails_closed_on_stack_lookup_draft_and_red_layer() -> None:
    """Findings #3 & #7: stack lookup error, draft PR, and red layer all block merge."""
    pr1 = FakePR(
        number=1,
        is_draft=False,
        comments=[{"createdAt": "2026-12-08T01:00:00Z", "body": review_receipt(FULL_SHA_A)}],
    )
    assert merge_stack_guarded(1, gh=FakeGh({1: pr1}, fail_stack_lookup=True)) == 1
    assert pr1.merged_sha is None

    draft_pr = FakePR(
        number=2,
        is_draft=True,
        comments=[{"createdAt": "2026-12-08T01:00:00Z", "body": review_receipt(FULL_SHA_A)}],
    )
    assert merge_stack_guarded(2, gh=FakeGh({2: draft_pr})) == 1
    assert draft_pr.merged_sha is None


class PRGateMachine(RuleBasedStateMachine):
    """State machine over a 2-PR stack: pushes, CI, mergeability, receipts, ready, merge."""

    def __init__(self) -> None:
        super().__init__()
        self.prs = {
            1: FakePR(number=1, head_sha=FULL_SHA_A, checks_green=False, is_draft=True),
            2: FakePR(number=2, head_sha=FULL_SHA_A, checks_green=False, is_draft=True),
        }
        self.gh = FakeGh(self.prs, stack=[1, 2])
        self.seq = 0
        self.approved: dict[int, set[str]] = {1: set(), 2: set()}
        self.invalid_merge = False

    def _next_ts(self) -> str:
        self.seq += 1
        return f"2026-12-08T01:{self.seq:02d}:00Z"

    @rule(num=st.sampled_from([1, 2]), sha_char=st.sampled_from(["a", "b"]))
    def push(self, num: int, sha_char: str) -> None:
        if self.prs[num].merged_sha is not None:
            return
        self.prs[num].head_sha = sha_char * 40
        self.prs[num].checks_green = False

    @rule(num=st.sampled_from([1, 2]), green=st.booleans())
    def set_ci(self, num: int, green: bool) -> None:
        self.prs[num].checks_green = green

    @rule(
        num=st.sampled_from([1, 2]), state=st.sampled_from(["MERGEABLE", "CONFLICTING", "UNKNOWN"])
    )
    def set_mergeable(self, num: int, state: str) -> None:
        self.prs[num].mergeable = state

    @rule(
        num=st.sampled_from([1, 2]),
        reviewer=st.sampled_from(["gemini", "claude"]),
        verdict=st.sampled_from(["PASS", "FAIL"]),
        full_sha=st.booleans(),
    )
    def postreview_receipt(self, num: int, reviewer: str, verdict: str, full_sha: bool) -> None:
        if self.prs[num].merged_sha is not None:
            return
        pr = self.prs[num]
        sha = pr.head_sha if full_sha else pr.head_sha[:7]
        pr.comments.append(
            {"createdAt": self._next_ts(), "body": review_receipt(sha, reviewer, verdict)}
        )
        if full_sha:
            if verdict == "PASS":
                self.approved[num].add(pr.head_sha)
            else:
                self.approved[num].discard(pr.head_sha)

    @rule(
        num=st.sampled_from([1, 2]),
        threads=st.integers(min_value=0, max_value=2),
        alerts=st.integers(min_value=0, max_value=2),
        fail_threads=st.booleans(),
        fail_alerts=st.booleans(),
    )
    def set_threads_and_alerts(
        self, num: int, threads: int, alerts: int, fail_threads: bool, fail_alerts: bool
    ) -> None:
        self.prs[num].unresolved_threads = threads
        self.prs[num].open_alerts = alerts
        self.gh.fail_threads_api = fail_threads
        self.gh.fail_alerts_api = fail_alerts

    @rule(num=st.sampled_from([1, 2]))
    def try_ready(self, num: int) -> None:
        pr = self.prs[num]
        if pr.merged_sha is not None:
            return
        if ready_pr_guarded(num, gh=self.gh) == 0:
            assert pr.head_sha in self.approved[num]
            assert pr.checks_green and pr.mergeable == "MERGEABLE"
            assert pr.unresolved_threads == 0 and pr.open_alerts == 0
            assert not self.gh.fail_threads_api and not self.gh.fail_alerts_api

    @rule(race_push=st.booleans(), conflict_upper=st.booleans())
    def try_merge_stack(self, race_push: bool, conflict_upper: bool) -> None:
        if any(p.merged_sha is not None for p in self.prs.values()):
            return

        def _push(num: int, _sha: str) -> None:
            self.prs[num].head_sha = FULL_SHA_B

        def _conflict(num: int) -> None:
            if num == 1:
                self.prs[2].mergeable = "CONFLICTING"

        self.gh.on_before_merge = _push if race_push else None
        self.gh.on_after_merge = _conflict if conflict_upper else None
        rc = merge_stack_guarded(2, gh=self.gh)
        self.gh.on_before_merge = None
        self.gh.on_after_merge = None
        if rc == 0:
            for num, pr in self.prs.items():
                if (
                    pr.head_sha not in self.approved[num]
                    or not pr.checks_green
                    or pr.mergeable != "MERGEABLE"
                    or pr.is_draft
                    or pr.unresolved_threads > 0
                    or pr.open_alerts > 0
                    or self.gh.fail_threads_api
                    or self.gh.fail_alerts_api
                ):
                    self.invalid_merge = True

    @invariant()
    def never_invalid_merge(self) -> None:
        assert not self.invalid_merge


PRGateMachine.TestCase.settings = settings(
    max_examples=100, stateful_step_count=20, derandomize=True, deadline=None
)
TestPRGateMachine = PRGateMachine.TestCase
