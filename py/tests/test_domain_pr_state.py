from __future__ import annotations

from tau.contracts.pr import PRRef
from tau.domain.pr_state import AgentReview, Check, Record, agent_review, checks, records, stack_of


def test_a_stack_is_followed_both_ways_from_branches() -> None:
    prs = [PRRef(2, "a", "b"), PRRef(1, "main", "a"), PRRef(3, "b", "c"), PRRef(4, "main", "x")]
    assert stack_of(2, prs) == [1, 2, 3]
    assert stack_of(4, prs) == [4]


def test_a_fork_above_ends_the_stack() -> None:
    """Two PRs on one head aren't a linear stack, so neither is claimed."""
    prs = [PRRef(1, "main", "a"), PRRef(2, "a", "b"), PRRef(3, "a", "c")]
    assert stack_of(1, prs) == [1]


def test_checks_keep_the_latest_run_of_each() -> None:
    rollup = [
        {"name": "ci", "status": "COMPLETED", "conclusion": "FAILURE", "startedAt": "1"},
        {
            "name": "ci",
            "status": "COMPLETED",
            "conclusion": "SUCCESS",
            "startedAt": "2",
            "detailsUrl": "u",
        },
        {"name": "lint", "status": "IN_PROGRESS", "startedAt": "1"},
        {"context": "legacy", "state": "ERROR"},
        {"name": "opt", "status": "COMPLETED", "conclusion": "SKIPPED"},
    ]
    assert checks(rollup) == [
        Check("ci", "pass", "u"),
        Check("legacy", "fail", ""),
        Check("lint", "pending", ""),
        Check("opt", "skipped", ""),
    ]


def test_cycles_and_shared_heads_end_the_stack_without_repeats() -> None:
    assert stack_of(1, [PRRef(1, "b", "a"), PRRef(2, "a", "b")]) == [2, 1]
    assert stack_of(1, [PRRef(1, "a", "a")]) == [1]
    two_on_main = [PRRef(1, "main", "feat"), PRRef(2, "x", "main"), PRRef(3, "y", "main")]
    assert stack_of(1, two_on_main) == [1]


def test_a_pr_missing_from_the_open_list_stands_alone() -> None:
    assert stack_of(99, []) == [99]


def test_records_reads_teps_adrs_planning_records_and_provisional_ids() -> None:
    files = [
        {"path": "docs/teps/0010-grammar.md", "changeType": "MODIFIED"},
        {"path": "docs/adrs/0003-architecture.md", "changeType": "ADDED"},
        {"path": "docs/records/r-0342.1-slug.md", "changeType": "ADDED"},
        {"path": "docs/records/r-new-fix-collisions.md", "changeType": "ADDED"},
        {"path": "docs/teps/new-bookkeeping.md", "changeType": "ADDED"},
        {"path": "docs/teps/tep-0347-pr-state.md", "changeType": "MODIFIED"},
        {"path": "docs/models/0001-software-channels.md", "changeType": "MODIFIED"},
        {"path": "docs/retros/0010-agent-first-slicing-retro.md", "changeType": "ADDED"},
        {"path": "docs/specs/bus-new-api.md", "changeType": "MODIFIED"},
        {"path": "docs/INDEX.md", "changeType": "MODIFIED"},
        {"path": "docs/teps/README.md", "changeType": "MODIFIED"},
        {"path": "docs/teps/sub/0347-nested.md", "changeType": "ADDED"},
        {"path": "py/tau/domain/bookkeeping.py", "changeType": "MODIFIED"},
    ]
    assert records(files) == [
        Record("r-new-fix-collisions", "docs/records/r-new-fix-collisions.md", "added", True),
        Record("tep-new-bookkeeping", "docs/teps/new-bookkeeping.md", "added", True),
        Record("adr-0003", "docs/adrs/0003-architecture.md", "added", False),
        Record("r-0342.1", "docs/records/r-0342.1-slug.md", "added", False),
        Record("tep-0010", "docs/teps/0010-grammar.md", "modified", False),
        Record("tep-0347", "docs/teps/tep-0347-pr-state.md", "modified", False),
    ]


def test_records_handles_empty_or_malformed_file_lists() -> None:
    assert records(None) == []
    assert records(["not-a-dict", {"changeType": "ADDED"}]) == []


def test_agent_review_picks_latest_round_verdict_and_head_movement() -> None:
    reviews = [
        {
            "author": {"login": "e0da-review[bot]"},
            "body": "Reviewer: gemini\n\nBlocking issues.",
            "state": "CHANGES_REQUESTED",
            "submittedAt": "2026-12-11T01:05:17Z",
            "commit": {"oid": "0c0e999111111"},
        },
        {
            "author": {"login": "e0da"},
            "body": "Reviewer: fake-human\n\nLooks good",
            "state": "APPROVED",
            "submittedAt": "2026-12-11T01:06:00Z",
            "commit": {"oid": "11b4251222222"},
        },
        {
            "author": {"login": "dependabot[bot]"},
            "body": "Automated bump",
            "state": "COMMENTED",
            "submittedAt": "2026-12-11T01:07:00Z",
            "commit": {"oid": "11b4251222222"},
        },
        {
            "author": {"login": "e0da-review"},
            "body": "Reviewer: gemini\n\nApproved at `11b4251`.",
            "state": "APPROVED",
            "submittedAt": "2026-12-11T01:14:52Z",
            "commit": {"oid": "11b4251222222"},
        },
    ]
    assert agent_review(reviews, "11b4251222222") == AgentReview(
        round=2,
        verdict="approved",
        reviewer="gemini",
        reviewed_head="11b4251222222",
        current_head="11b4251222222",
        head_moved=False,
    )
    moved = agent_review(reviews[:1], "11b4251222222")
    assert moved == AgentReview(
        round=1,
        verdict="changes requested",
        reviewer="gemini",
        reviewed_head="0c0e999111111",
        current_head="11b4251222222",
        head_moved=True,
    )


def test_agent_review_returns_none_when_no_review_app_reviewed() -> None:
    assert agent_review(None, "abc") is None
    assert agent_review(["bad", {"author": {"login": "e0da"}, "body": "LGTM"}], "abc") is None


def test_wip_units_and_gh_driver_flags() -> None:
    import json
    import subprocess

    from tau.adapters.gh_pr import SubprocessGh
    from tau.domain.pr_state import WipUnit, wip_status

    mixed = [
        PRRef(1, "main", "a", draft=True),
        PRRef(2, "a", "b", draft=False),
        PRRef(3, "main", "c", draft=True),
    ]
    status = wip_status(mixed, cap=2)
    assert status.units == (WipUnit((1, 2), waiting=True), WipUnit((3,), waiting=False))
    assert status.total == 2
    assert status.waiting == 1
    assert status.draft_only == 1
    assert not status.capped

    forked = [
        PRRef(1, "main", "b1", draft=False),
        PRRef(2, "b1", "b2", draft=True),
        PRRef(3, "b1", "b3", draft=True),
    ]
    fork_status = wip_status(forked, cap=4)
    assert fork_status.units == (WipUnit((1, 2, 3), waiting=True),)
    assert fork_status.waiting == 1
    assert fork_status.total == 1

    cycle_status = wip_status([PRRef(2, "a", "b", draft=True), PRRef(1, "b", "a", draft=True)])
    assert cycle_status.units == (WipUnit((1, 2), waiting=False),)

    non_mono = [
        PRRef(10, "main", "a", draft=False),
        PRRef(2, "a", "b", draft=False),
        PRRef(5, "b", "c", draft=False),
    ]
    assert wip_status(non_mono).units == (WipUnit((10, 2, 5), waiting=True),)

    seen: list[list[str]] = []

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        if argv[:3] == ["gh", "pr", "list"]:
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    [
                        {
                            "number": 5,
                            "baseRefName": "main",
                            "headRefName": "feat",
                            "isCrossRepository": False,
                            "isDraft": True,
                        }
                    ]
                ),
                "",
            )
        return subprocess.CompletedProcess(argv, 0, "", "")

    gh = SubprocessGh(run, repo="e0da/tau")
    assert gh.open_prs() == [PRRef(5, "main", "feat", draft=True)]
    assert "-R" in seen[0] and "e0da/tau" in seen[0]
    assert "isDraft" in seen[0][seen[0].index("--json") + 1]
    assert gh.create_pr(title="feat: x", body="b", base="main", draft=True) == 0
    assert seen[1][:5] == ["gh", "pr", "create", "-R", "e0da/tau"]
    assert "--draft" in seen[1] and "--base" in seen[1]
