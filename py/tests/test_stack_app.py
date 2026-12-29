from __future__ import annotations

import pytest

from tau.app import pr as pr_app
from tau.app import stack as stack_app
from tau.contracts.pr import NewPR, PRRef, PullRequest
from tau.contracts.stack import GraphiteBranchInfo, SingleStackViolation, StackBranch
from tau.testing.conformance.stack import check_stack_conformance
from tau.testing.fakes.stack import FakeStackTool


class _FakePulls:
    def __init__(self, prs: list[PRRef]) -> None:
        self._prs = prs

    def open_prs(self) -> list[PRRef]:
        return list(self._prs)

    def view_pr(self, pr_number: int) -> PullRequest:
        _ = pr_number
        return PullRequest()


class _FakeCreator:
    def __init__(self) -> None:
        self.created: list[dict[str, object]] = []

    def create_pr(self, *, title: str, body: str = "", base: str = "", draft: bool = False) -> int:
        self.created.append({"title": title, "body": body, "base": base, "draft": draft})
        return 0


def test_fake_stack_tool_conformance() -> None:
    check_stack_conformance(FakeStackTool)


def test_stack_status_and_merge_point() -> None:
    tool = FakeStackTool(
        branches=(
            StackBranch(name="feat/a", base="main", pr_number=1, ci_green=True, approved=True),
            StackBranch(name="feat/b", base="feat/a", pr_number=2, ci_green=True, approved=True),
        ),
        prs=(
            PRRef(number=1, base="main", head="feat/a"),
            PRRef(number=2, base="feat/a", head="feat/b"),
        ),
    )
    st = stack_app.status(tool=tool)
    assert st.active_top == "feat/b"
    assert st.merge_point == 2
    assert stack_app.merge_point(tool=tool) == 2


def test_stack_onto_and_after_merge_and_link() -> None:
    tool = FakeStackTool(
        current="feat/b",
        branches=(
            StackBranch(name="feat/a", base="main", pr_number=1),
            StackBranch(name="feat/b", base="feat/a", pr_number=2),
        ),
        remote_heads={"feat/b": "sha1"},
        last_pushed_heads={"feat/b": "sha1"},
    )
    plan = stack_app.onto("feat/a", apply=True, tool=tool)
    assert plan.push is False
    assert tool.rebased == [("feat/b", "feat/a")]

    sync_plan = stack_app.after_merge("feat/a", apply=True, tool=tool)
    assert sync_plan.push is False
    assert tool.synced_local == [("feat/a", ("feat/b",))]

    link_plan = stack_app.link("feat/c", "feat/b", tool=tool)
    assert link_plan.push is False
    assert tool.linked == [("feat/c", "feat/b")]


def test_stack_submit_enforces_single_stack_guard() -> None:
    tool = FakeStackTool(
        current="feat/parallel",
        prs=(PRRef(number=10, base="main", head="feat/a"),),
    )
    with pytest.raises(SingleStackViolation) as exc_info:
        stack_app.submit(NewPR(title="Parallel PR", base="main"), tool=tool)
    assert exc_info.value.active_top == "feat/a"
    assert tool.submitted == []

    rc = stack_app.submit(
        NewPR(title="Stacked PR", base="feat/a"),
        tool=tool,
    )
    assert rc == 0
    assert len(tool.submitted) == 1

    rc_exempt = stack_app.submit(
        NewPR(title="Urgent Hotfix", base="main"),
        allow_parallel_reason="emergency production fix",
        tool=tool,
    )
    assert rc_exempt == 0
    assert len(tool.submitted) == 2


def test_pr_create_enforces_single_stack_guard() -> None:
    pulls = _FakePulls([PRRef(number=10, base="main", head="feat/a")])
    creator = _FakeCreator()

    with pytest.raises(SingleStackViolation) as exc_info:
        pr_app.create(
            NewPR(title="Parallel PR", base="main"),
            pulls=pulls,
            creator=creator,
        )
    assert exc_info.value.active_top == "feat/a"
    assert creator.created == []

    # Succeeds when stacked onto open branch
    assert (
        pr_app.create(
            NewPR(title="Stacked PR", base="feat/a"),
            pulls=pulls,
            creator=creator,
        )
        == 0
    )
    assert len(creator.created) == 1

    # Succeeds when given explicit allow_parallel_reason
    assert (
        pr_app.create(
            NewPR(title="Hotfix PR", base="main"),
            allow_parallel_reason="urgent hotfix",
            pulls=pulls,
            creator=creator,
        )
        == 0
    )
    assert len(creator.created) == 2


def test_stack_verify_passes_and_fails_closed() -> None:
    prs = (
        PRRef(number=1, base="main", head="feat/a"),
        PRRef(number=2, base="feat/a", head="feat/b"),
    )
    ok_tool = FakeStackTool(prs=prs)
    ok_tool.memberships = {1: "stack:alpha", 2: "stack:alpha"}
    ok_tool.graphite = {
        "feat/a": GraphiteBranchInfo(branch="feat/a", parent="main"),
        "feat/b": GraphiteBranchInfo(branch="feat/b", parent="feat/a"),
    }
    ok_report = stack_app.check(tool=ok_tool)
    assert ok_report.ok is True
    assert ok_report.violations == ()
    assert ok_report.checked_prs == 2
    assert ok_report.graphite_checked is True

    bad_tool = FakeStackTool(prs=prs)
    bad_tool.memberships = {1: "stack:alpha"}
    bad_tool.graphite = {"feat/a": GraphiteBranchInfo(branch="feat/a", parent="main")}
    bad_report = stack_app.check(tool=bad_tool)
    assert bad_report.ok is False
    codes = {v.code for v in bad_report.violations}
    assert "orphaned_stacked_pr" in codes
    assert "graphite_untracked_branch" in codes


def test_gh_stack_tool_stack_memberships_fails_closed_on_malformed_json() -> None:
    from tau.adapters.stack.gh_stack import GhStackTool
    from tau.contracts.process import Exit
    from tau.contracts.stack import StackError

    class _StubProcess:
        def __init__(self, stdout: bytes) -> None:
            self._stdout = stdout

        def run(self, argv: list[str], **_kwargs: object) -> Exit:
            return Exit(argv=tuple(argv), status=0, stdout=self._stdout, stderr=b"")

    with pytest.raises(StackError, match="Failed to parse"):
        GhStackTool(_StubProcess(b"{not-json")).stack_memberships()  # type: ignore[arg-type]

    with pytest.raises(StackError, match="Expected JSON list"):
        GhStackTool(_StubProcess(b'{"not": "a list"}')).stack_memberships()  # type: ignore[arg-type]


def test_gh_stack_tool_submit_pr_fails_closed_without_broker_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau import composition
    from tau.adapters.config import config
    from tau.adapters.stack.gh_stack import GhStackTool
    from tau.contracts.process import Exit
    from tau.contracts.stack import StackError

    calls: list[tuple[list[str], object]] = []

    class _RecordingProcess:
        def run(self, argv: list[str], **kwargs: object) -> Exit:
            calls.append((list(argv), kwargs.get("env")))
            return Exit(argv=tuple(argv), status=0, stdout=b"", stderr=b"")

    with pytest.raises(StackError, match="broker token is required"):
        GhStackTool(_RecordingProcess()).submit_pr(  # type: ignore[arg-type]
            branch="feat/a", base="main", title="t", draft=True
        )
    assert calls == []

    monkeypatch.delenv("TAU_JOURNAL_URL", raising=False)
    monkeypatch.delenv("TAU_JOURNAL_TOKEN", raising=False)
    monkeypatch.setattr(composition, "process", _RecordingProcess)
    with config.scope({"broker": {"url": "", "bearer_token": ""}}):
        tool = composition.stack(repo="e0da/tau")
        with pytest.raises(StackError, match="broker token is required"):
            tool.submit_pr(branch="feat/a", base="main", title="t", draft=True)
    assert calls == []

    monkeypatch.setattr(composition, "origin_repo_slug", lambda: None)
    with pytest.raises(StackError, match="Cannot resolve GitHub repository"):
        composition.stack().submit_pr(branch="feat/a", base="main", title="t", draft=True)
    assert calls == []


def test_gh_stack_tool_submit_pr_passes_broker_gh_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau import composition
    from tau.adapters import gh_app
    from tau.contracts.process import Exit

    calls: list[tuple[list[str], dict[str, str] | None]] = []

    class _RecordingProcess:
        def run(
            self,
            argv: list[str],
            *,
            env: dict[str, str] | None = None,
            **_kwargs: object,
        ) -> Exit:
            calls.append((list(argv), dict(env) if env is not None else None))
            return Exit(argv=tuple(argv), status=0, stdout=b"", stderr=b"")

    def _mint(principal: str, repo: str, *, capability: str) -> str:
        return f"tok:{principal}:{repo}:{capability}"

    monkeypatch.setattr(composition, "process", _RecordingProcess)
    monkeypatch.setattr(gh_app, "broker_token", _mint)
    tool = composition.stack(repo="e0da/tau")
    rc = tool.submit_pr(branch="feat/a", base="main", title="t", body="b", draft=True)
    assert rc == 0
    assert len(calls) == 1
    argv, env = calls[0]
    assert argv[:3] == ["gh", "pr", "create"]
    assert env is not None
    expected = "tok:principal.integrator_app:e0da/tau:push_branch"
    assert env["GH_TOKEN"] == expected
    assert env["GH_REPO"] == "e0da/tau"
