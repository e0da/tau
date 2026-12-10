"""A restack must not cost a re-review: the review App's approval carries to an unchanged head."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from tau.adapters.config import reload_config
from tau.adapters.gh_pr import SubprocessGh
from tau.app.pr import sync
from tau.contracts.pr import Review
from tau.domain.pr_gate import REVIEW_APP, carried_review_body, carry_candidate
from tau.testing.fakes.git import FakeGit

AUTHOR = "owner"
OLD, HEAD = "b" * 40, "4" * 40


def review(
    login: str, state: str, commit: str, at: str, *, by_push: bool = False, rid: int = 1
) -> Review:
    return Review(
        id=rid,
        url=f"https://example.test/review/{rid}",
        login=login,
        state=state,
        commit=commit,
        submitted_at=at,
        dismissed_by_push=by_push,
    )


def test_a_dismissed_app_approval_of_an_older_head_is_carried() -> None:
    approval = review(REVIEW_APP, "APPROVED", OLD, "t1", by_push=True)
    assert carry_candidate([approval], author=AUTHOR, head=HEAD) == approval


def test_a_later_change_request_by_anyone_blocks_the_carry() -> None:
    reviews = [
        review(REVIEW_APP, "APPROVED", OLD, "t1", by_push=True),
        review("human", "CHANGES_REQUESTED", OLD, "t2", by_push=True, rid=2),
    ]
    assert carry_candidate(reviews, author=AUTHOR, head=HEAD) is None


def test_an_approval_dismissed_by_hand_is_never_carried() -> None:
    for commit in (OLD, HEAD):
        approval = review(REVIEW_APP, "APPROVED", commit, "t1")
        assert carry_candidate([approval], author=AUTHOR, head=HEAD) is None


def test_an_earlier_change_request_that_still_stands_blocks_the_carry() -> None:
    reviews = [
        review("human", "CHANGES_REQUESTED", OLD, "t0", rid=2),
        review(REVIEW_APP, "APPROVED", OLD, "t1", by_push=True),
    ]
    assert carry_candidate(reviews, author=AUTHOR, head=HEAD) is None


def test_a_change_request_its_reviewer_later_approved_does_not_block() -> None:
    reviews = [
        review("human", "CHANGES_REQUESTED", OLD, "t0", rid=2),
        review("human", "APPROVED", OLD, "t1", by_push=True, rid=3),
        review(REVIEW_APP, "APPROVED", OLD, "t2", by_push=True),
    ]
    assert carry_candidate(reviews, author=AUTHOR, head=HEAD) == reviews[2]


def test_only_the_review_app_is_carried_never_a_human_or_the_author() -> None:
    for login in ("human", AUTHOR):
        approval = review(login, "APPROVED", OLD, "t1", by_push=True)
        assert carry_candidate([approval], author=AUTHOR, head=HEAD) is None


def test_a_current_approval_needs_no_carry() -> None:
    approval = review(REVIEW_APP, "APPROVED", HEAD, "t1")
    assert carry_candidate([approval], author=AUTHOR, head=HEAD) is None


def test_the_carried_body_links_the_original_and_states_both_patch_ids() -> None:
    approval = review(REVIEW_APP, "APPROVED", OLD, "t1", by_push=True)
    body = carried_review_body(approval, head=HEAD, reviewed_id="p1", head_id="p1")
    assert body.splitlines()[0] == "Reviewer: carried"
    for part in (approval.url, OLD, HEAD, "reviewed patch-id: p1", "head patch-id: p1"):
        assert part in body


@dataclass
class FakeGh:
    reviews_by_pr: dict[int, list[Review]]
    approvals: list[tuple[int, str, str]] = field(default_factory=list)

    def view_pr(self, pr_number: int) -> dict[str, object]:
        return {
            "author": {"login": AUTHOR},
            "headRefOid": HEAD,
            "baseRefOid": "d" * 40,
            "baseRefName": "lower",
            "commits": [{"oid": HEAD}],
        }

    def stack_prs(self, pr_number: int) -> list[int]:
        return sorted(self.reviews_by_pr)

    def reviews(self, pr_number: int) -> list[Review]:
        return self.reviews_by_pr[pr_number]

    def approve(self, pr_number: int, *, head_sha: str, body: str) -> int:
        self.approvals.append((pr_number, head_sha, body))
        return 0

    def mark_ready(self, pr_number: int) -> int:
        return 0

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        return 0


@dataclass(frozen=True)
class PatchIds(FakeGit):
    """A git port whose reviewed change and head change have the given patch-ids."""

    reviewed_id: str = ""
    head_id: str = ""

    def has_commit(self, revision: str) -> bool:
        return True

    def merge_base(self, one: str, other: str) -> str:
        return "base"

    def patch_id(self, start: str, end: str) -> str:
        return self.head_id if start == "base" else self.reviewed_id


def test_sync_reapproves_each_unchanged_layer_at_its_head() -> None:
    gh = FakeGh({1: [review(REVIEW_APP, "APPROVED", OLD, "t1", by_push=True)]})
    assert sync(1, gh=gh, git=PatchIds((), reviewed_id="p1", head_id="p1")) == 0
    ((pr, sha, body),) = gh.approvals
    assert (pr, sha) == (1, HEAD)
    assert "Reviewer: carried" in body


def test_sync_never_carries_a_changed_patch() -> None:
    gh = FakeGh({1: [review(REVIEW_APP, "APPROVED", OLD, "t1", by_push=True)]})
    assert sync(1, gh=gh, git=PatchIds((), reviewed_id="p1", head_id="p2")) == 0
    assert gh.approvals == []


def test_an_empty_review_token_refuses_rather_than_approving_as_the_logged_in_user(
    tmp_path: Path,
) -> None:
    toml_file = tmp_path / "config.toml"
    toml_file.write_text('[pr]\nreview_token_command = "mint-token"\n', encoding="utf-8")
    calls: list[list[str]] = []

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout="\n", stderr="")

    reload_config(config_file=toml_file)
    try:
        assert SubprocessGh(run=run).approve(1, head_sha=HEAD, body="b") == 1
    finally:
        reload_config()
    assert calls == [["mint-token"]]
