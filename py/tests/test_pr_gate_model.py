"""Hypothesis state machine & red-first tests for B4 (merge gate) and R-039 (pr ready)."""

from __future__ import annotations

from dataclasses import dataclass, field

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from tau.adapters.gh_pr import (
    evaluate_pr_merge_payload,
    merge_stack_guarded,
    ready_pr_guarded,
)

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
    mergeable: str = "MERGEABLE"
    is_draft: bool = True
    checks_green: bool = True
    comments: list[dict[str, object]] = field(default_factory=list)
    merged_sha: str | None = None
    ready_sha: str | None = None


class FakeGh:
    """In-memory GhPort driving real ready_pr_guarded and merge_stack_guarded."""

    def __init__(self, prs: dict[int, FakePR], stack: list[int] | None = None) -> None:
        self.prs = prs
        self.stack = stack

    def view_pr(self, pr_number: int) -> dict[str, object]:
        pr = self.prs[pr_number]
        return {
            "title": pr.title,
            "body": pr.body,
            "headRefOid": pr.head_sha,
            "mergeable": pr.mergeable,
            "isDraft": pr.is_draft,
            "comments": list(pr.comments),
            "reviews": [],
        }

    def checks_green(self, pr_number: int) -> bool:
        return self.prs[pr_number].checks_green

    def stack_prs(self, pr_number: int) -> list[int]:
        if self.stack and pr_number in self.stack:
            return list(self.stack)
        return [pr_number]

    def mark_ready(self, pr_number: int) -> int:
        pr = self.prs[pr_number]
        pr.is_draft = False
        pr.ready_sha = pr.head_sha
        return 0

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        pr = self.prs[pr_number]
        if pr.head_sha != head_sha:
            return 1  # GitHub --match-head-commit rejection
        pr.merged_sha = head_sha
        return 0


def _receipt(sha: str, reviewer: str = "gemini", verdict: str = "PASS") -> str:
    return (
        f"## Review Receipt\n- Reviewed SHA: `{sha}`\n- Reviewer: {reviewer}\n- Verdict: {verdict}"
    )


def test_ready_refuses_conflicting_pr_and_leaves_draft() -> None:
    """R-039 red-first: a PR with merge conflicts stays draft and names the conflict."""
    pr = FakePR(
        number=10,
        mergeable="CONFLICTING",
        comments=[{"createdAt": "2026-12-08T01:00:00Z", "body": _receipt(FULL_SHA_A)}],
    )
    gh = FakeGh({10: pr})
    assert ready_pr_guarded(10, gh=gh) == 1
    assert pr.is_draft is True
    errors = evaluate_pr_merge_payload(gh.view_pr(10))
    assert any("conflict" in e.lower() for e in errors)


def test_b4_rejects_short_sha_and_self_authored_receipt() -> None:
    """B4 holes 4 & 5: short-SHA substring and self-authored receipt are both refused."""
    short_only = FakePR(
        number=11,
        comments=[{"createdAt": "2026-12-08T01:00:00Z", "body": _receipt(FULL_SHA_A[:7])}],
    )
    errors_short = evaluate_pr_merge_payload(FakeGh({11: short_only}).view_pr(11))
    assert any("stale" in e.lower() or "full" in e.lower() for e in errors_short)

    self_reviewed = FakePR(
        number=12,
        comments=[
            {"createdAt": "2026-12-08T01:00:00Z", "body": _receipt(FULL_SHA_A, reviewer="claude")}
        ],
    )
    errors_self = evaluate_pr_merge_payload(FakeGh({12: self_reviewed}).view_pr(12))
    assert any("independent" in e.lower() or "self" in e.lower() for e in errors_self)


def test_b4_merge_checks_ci_whole_stack_and_pins_head() -> None:
    """B4 holes 1, 2, 3: merge checks CI, every PR in stack, and pins head_sha."""
    pr1 = FakePR(
        number=1,
        checks_green=True,
        comments=[{"createdAt": "2026-12-08T01:00:00Z", "body": _receipt(FULL_SHA_A)}],
    )
    pr2 = FakePR(
        number=2, checks_green=False, comments=[]
    )  # second PR in stack is unreviewed + red CI
    gh = FakeGh({1: pr1, 2: pr2}, stack=[1, 2])
    assert merge_stack_guarded(1, gh=gh) == 1
    assert pr1.merged_sha is None and pr2.merged_sha is None


class PRGateMachine(RuleBasedStateMachine):
    """State machine over pushes, CI checks, receipts, ready flips, and merge attempts."""

    def __init__(self) -> None:
        super().__init__()
        self.pr = FakePR(number=1, head_sha=FULL_SHA_A, checks_green=False, is_draft=True)
        self.gh = FakeGh({1: self.pr})
        self.seq = 0
        self.approved_heads: set[str] = set()

    def _next_ts(self) -> str:
        self.seq += 1
        return f"2026-12-08T01:{self.seq:02d}:00Z"

    @rule(sha_char=st.sampled_from(["a", "b", "c"]))
    def push(self, sha_char: str) -> None:
        self.pr.head_sha = sha_char * 40
        self.pr.checks_green = False

    @rule(green=st.booleans())
    def set_ci(self, green: bool) -> None:
        self.pr.checks_green = green

    @rule(conflict=st.booleans())
    def set_conflict(self, conflict: bool) -> None:
        self.pr.mergeable = "CONFLICTING" if conflict else "MERGEABLE"

    @rule(
        reviewer=st.sampled_from(["gemini", "claude"]),
        verdict=st.sampled_from(["PASS", "FAIL"]),
        full_sha=st.booleans(),
    )
    def post_receipt(self, reviewer: str, verdict: str, full_sha: bool) -> None:
        sha = self.pr.head_sha if full_sha else self.pr.head_sha[:7]
        self.pr.comments.append(
            {"createdAt": self._next_ts(), "body": _receipt(sha, reviewer, verdict)}
        )
        if reviewer != "claude" and full_sha:
            if verdict == "PASS":
                self.approved_heads.add(self.pr.head_sha)
            else:
                self.approved_heads.discard(self.pr.head_sha)

    @rule()
    def try_ready(self) -> None:
        rc = ready_pr_guarded(1, gh=self.gh)
        if rc == 0:
            assert self.pr.ready_sha == self.pr.head_sha
            assert self.pr.head_sha in self.approved_heads
            assert self.pr.checks_green
            assert self.pr.mergeable == "MERGEABLE"

    @rule()
    def try_merge(self) -> None:
        rc = merge_stack_guarded(1, gh=self.gh)
        if rc == 0:
            assert self.pr.merged_sha == self.pr.head_sha
            assert self.pr.head_sha in self.approved_heads
            assert self.pr.checks_green
            assert self.pr.mergeable == "MERGEABLE"

    @invariant()
    def merged_or_ready_only_when_valid(self) -> None:
        if self.pr.merged_sha is not None:
            assert self.pr.merged_sha in self.approved_heads


PRGateMachine.TestCase.settings = settings(max_examples=40, stateful_step_count=15, deadline=None)
TestPRGateMachine = PRGateMachine.TestCase
