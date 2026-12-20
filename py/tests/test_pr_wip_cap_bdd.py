"""Executable pytest-bdd bindings for docs/specs/pr-wip-cap.feature."""
# pyright: reportUntypedFunctionDecorator=false, reportUnknownMemberType=false

from __future__ import annotations

from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tau import composition
from tau.adapters.config import config
from tau.app import mail
from tau.app import pr as pr_app
from tau.app.pr import wip as pr_wip
from tau.contracts.pr import NewPR, PRRef, PullRequest, WipCapError
from tau.domain.pr_state import WipStatus

REPO_ROOT = Path(__file__).resolve().parents[2]
scenarios(str(REPO_ROOT / "docs" / "specs" / "pr-wip-cap.feature"))


class FakePulls:
    def __init__(self, prs: list[PRRef]) -> None:
        self.prs = prs

    def open_prs(self) -> list[PRRef]:
        return self.prs

    def view_pr(self, pr_number: int) -> PullRequest:
        return PullRequest()


class FakeForge:
    def __init__(self) -> None:
        self.created: list[str] = []

    def view_pr(self, pr_number: int) -> PullRequest:
        return PullRequest()

    def stack_prs(self, pr_number: int) -> list[int]:
        return [pr_number]

    def mark_ready(self, pr_number: int) -> int:
        return 0

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        return 0

    def create_pr(self, *, title: str, body: str = "", base: str = "", draft: bool = False) -> int:
        self.created.append(title)
        return 0


class Ctx:
    def __init__(self, mail_root: Path) -> None:
        self.mail_root = mail_root
        self.prs: list[PRRef] = []
        self.status: WipStatus | None = None
        self.error: str = ""
        self.create_rc: int | None = None
        self.forge = FakeForge()


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path / "mail")


@given(
    "a repo with a 3-PR stack waiting on human review and 1 standalone PR waiting on human review"
)
def _stack_and_standalone(ctx: Ctx) -> None:
    ctx.prs = [
        PRRef(1, "main", "layer-1", draft=False),
        PRRef(2, "layer-1", "layer-2", draft=False),
        PRRef(3, "layer-2", "layer-3", draft=False),
        PRRef(4, "main", "other", draft=False),
    ]


@given(
    parsers.parse(
        "a repo with {waiting:d} standalone PRs waiting on human review and {drafts:d} draft PRs"
    )
)
def _waiting_and_drafts(ctx: Ctx, waiting: int, drafts: int) -> None:
    ctx.prs = [
        *[PRRef(i, "main", f"ready-{i}", draft=False) for i in range(1, waiting + 1)],
        *[PRRef(100 + i, "main", f"draft-{i}", draft=True) for i in range(1, drafts + 1)],
    ]


@given(parsers.parse("a repo with {waiting:d} standalone PRs waiting on human review"))
def _only_waiting(ctx: Ctx, waiting: int) -> None:
    ctx.prs = [PRRef(i, "main", f"ready-{i}", draft=False) for i in range(1, waiting + 1)]


@given("an empty mailbox")
def _empty_mail(ctx: Ctx) -> None:
    assert not ctx.mail_root.exists()


@when("I check the repo WIP with the default cap")
def _check_default(ctx: Ctx) -> None:
    ctx.status = pr_wip.check(pulls=FakePulls(ctx.prs))


@when(parsers.parse("I check the repo WIP with configured cap {cap:d}"))
def _check_configured(ctx: Ctx, cap: int) -> None:
    with config.scope({"pr": {"wip_cap": cap}}):
        ctx.status = pr_wip.check(pulls=FakePulls(ctx.prs), cap=composition.pr_wip_cap())


@when(parsers.parse('{sender} dispatches task "{body}" to {recipient}'))
def _dispatch_task(ctx: Ctx, sender: str, body: str, recipient: str) -> None:
    try:
        mail.send(
            sender, recipient, body, root=ctx.mail_root, kind="task", pulls=FakePulls(ctx.prs)
        )
    except WipCapError as err:
        ctx.error = str(err)


@when(parsers.parse('{sender} sends note "{body}" to {recipient}'))
def _send_note(ctx: Ctx, sender: str, body: str, recipient: str) -> None:
    mail.send(sender, recipient, body, root=ctx.mail_root, kind="note", pulls=FakePulls(ctx.prs))


@when("I try to open a PR through tau")
def _open_pr(ctx: Ctx) -> None:
    ctx.error = ""
    try:
        ctx.create_rc = pr_app.create(
            NewPR(title="feat: sample"),
            allow_parallel_reason="wip-cap test",
            pulls=FakePulls(ctx.prs),
            creator=ctx.forge,
        )
    except WipCapError as err:
        ctx.error = str(err)
        ctx.create_rc = 1


@then(parsers.parse("the repo has {waiting:d} units waiting on human review under cap {cap:d}"))
def _assert_counts(ctx: Ctx, waiting: int, cap: int) -> None:
    assert ctx.status is not None
    assert ctx.status.waiting == waiting
    assert ctx.status.cap == cap


@then("the repo is not at the WIP cap")
def _not_capped(ctx: Ctx) -> None:
    assert ctx.status is not None and not ctx.status.capped


@then("the repo is at the WIP cap")
def _capped(ctx: Ctx) -> None:
    assert ctx.status is not None and ctx.status.capped


@then("dispatch is refused with a WIP cap message")
def _dispatch_refused(ctx: Ctx) -> None:
    assert "WIP cap" in ctx.error


@then(parsers.parse("{agent}'s inbox has no unread mail"))
def _inbox_empty(ctx: Ctx, agent: str) -> None:
    assert mail.drain(agent, root=ctx.mail_root) == ()


@then(parsers.parse('{agent} reads "{body}"'))
def _reads(ctx: Ctx, agent: str, body: str) -> None:
    assert [m.body for m in mail.drain(agent, root=ctx.mail_root)] == [body]


@then("opening the PR is refused with a WIP cap message")
def _create_refused(ctx: Ctx) -> None:
    assert "WIP cap" in ctx.error
    assert ctx.create_rc == 1
    assert ctx.forge.created == []


@then("opening the PR succeeds")
def _create_ok(ctx: Ctx) -> None:
    assert ctx.error == ""
    assert ctx.create_rc == 0
    assert ctx.forge.created == ["feat: sample"]
