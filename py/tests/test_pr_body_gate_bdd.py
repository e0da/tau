"""Executable pytest-bdd bindings for docs/specs/pr-body-gate.feature."""
# pyright: reportUntypedFunctionDecorator=false, reportUnknownMemberType=false

from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given as hypothesis_given
from hypothesis import strategies as st
from pytest_bdd import given, parsers, scenarios, then, when

from tau.app.pr import check, ready
from tau.contracts.pr import PullRequest, Review
from tau.domain.pr_gate import pr_body_errors
from tau.entrypoints.cli import main as cli_main
from tau.testing.fakes.git import FakeGit

REPO_ROOT = Path(__file__).resolve().parents[2]
scenarios(str(REPO_ROOT / "docs" / "specs" / "pr-body-gate.feature"))

VALID_OPENER = (
    "As a **maintainer**, I can **rely on automated PR body checks**, "
    "so that **incomplete PRs never reach my review slate**."
)

REQUIRED_SECTIONS: dict[str, str] = {
    "Verification": "- **Passing checks (Green):** `mise run check` passed.",
    "Defenses": "- Defense: none added",
    "Principles Cited": "- **Prove It Works:** verified with BDD and property tests.",
}


def _render_body(opener: str, sections: dict[str, str]) -> str:
    parts = [opener, "", "## Summary", "", "Adds a mechanical PR-body gate."]
    for heading, content in sections.items():
        parts.extend(["", f"## {heading}", "", content])
    return "\n".join(parts) + "\n"


class _FakeForge:
    def __init__(self, pr: PullRequest) -> None:
        self._pr = pr
        self.marked_ready: list[int] = []

    def view_pr(self, pr_number: int) -> PullRequest:
        return self._pr

    def view_pr_body_and_files(self, pr_number: int) -> tuple[str, tuple[str, ...]]:
        del pr_number
        return self._pr.body, tuple(
            str(entry.get("path") or "") for entry in self._pr.files if entry.get("path")
        )

    def stack_prs(self, pr_number: int) -> list[int]:
        return [pr_number]

    def reviews(self, pr_number: int) -> list[Review]:
        return []

    def approve(self, pr_number: int, *, head_sha: str, body: str) -> int:
        return 0

    def mark_ready(self, pr_number: int) -> int:
        self.marked_ready.append(pr_number)
        return 0

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        return 0


class Ctx:
    def __init__(self) -> None:
        self.body: str = ""
        self.errors: list[str] = []
        self.forge: _FakeForge | None = None
        self.rc: int | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given('a PR body with a bold-slot "I can" opener and all required sections')
def _valid_body(ctx: Ctx) -> None:
    ctx.body = _render_body(VALID_OPENER, REQUIRED_SECTIONS)


@given(parsers.parse('a PR body opening with "{opener}" and all required sections'))
def _custom_opener(ctx: Ctx, opener: str) -> None:
    ctx.body = _render_body(opener, REQUIRED_SECTIONS)


@given(parsers.parse('a PR body with a bold-slot "I can" opener missing the "{section}" section'))
def _missing_section(ctx: Ctx, section: str) -> None:
    sections = {k: v for k, v in REQUIRED_SECTIONS.items() if k != section}
    ctx.body = _render_body(VALID_OPENER, sections)


@given(parsers.parse('a PR body with a bold-slot "I can" opener and an empty "{section}" section'))
def _empty_section(ctx: Ctx, section: str) -> None:
    sections = dict(REQUIRED_SECTIONS)
    sections[section] = "<!-- placeholder comment -->\n-"
    ctx.body = _render_body(VALID_OPENER, sections)


@given("an approved green draft PR with an incomplete body")
def _incomplete_draft_pr(ctx: Ctx) -> None:
    pr = PullRequest(
        base_ref_name="main",
        head_ref_oid="a" * 40,
        is_draft=True,
        merge_state_status="DRAFT",
        review_decision="APPROVED",
        unresolved_threads=0,
        status_check_rollup=(
            {
                "__typename": "CheckRun",
                "name": "Repo Checks",
                "workflowName": "CI",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "startedAt": "2026-12-10T01:00:00Z",
            },
        ),
        body="As a **maintainer**, I want **gates**.",
    )
    ctx.forge = _FakeForge(pr)


@when("I validate the PR body")
def _validate(ctx: Ctx) -> None:
    ctx.errors = pr_body_errors(ctx.body)


@when("I run tau pr ready on the PR")
def _run_ready(ctx: Ctx) -> None:
    assert ctx.forge is not None
    ctx.rc = ready(527, gh=ctx.forge, git=FakeGit(()))


@then("validation succeeds with no errors")
def _assert_ok(ctx: Ctx) -> None:
    assert ctx.errors == []


@then("validation fails mentioning the user-story opener")
def _assert_opener_error(ctx: Ctx) -> None:
    assert any("As a/an **...**, I can **...**, so that **...**." in err for err in ctx.errors)


@then(parsers.parse('validation fails mentioning "{needle}"'))
def _assert_mentions(ctx: Ctx, needle: str) -> None:
    assert any(needle in err for err in ctx.errors)


@then(parsers.parse("tau pr ready fails with exit code {code:d}"))
def _assert_ready_rc(ctx: Ctx, code: int) -> None:
    assert ctx.rc == code
    assert ctx.forge is not None
    assert ctx.forge.marked_ready == []


_SLOT = st.text(
    alphabet=st.characters(blacklist_categories=("Cc", "Cs"), blacklist_characters="*"),
    min_size=1,
    max_size=40,
).filter(lambda s: bool(s.strip()) and s.strip() != "...")


@hypothesis_given(article=st.sampled_from(("a", "an")), role=_SLOT, capability=_SLOT, outcome=_SLOT)
def test_property_valid_bold_slot_openers_always_pass(
    article: str, role: str, capability: str, outcome: str
) -> None:
    opener = f"As {article} **{role}**, I can **{capability}**, so that **{outcome}**."
    assert pr_body_errors(_render_body(opener, REQUIRED_SECTIONS)) == []


def test_as_an_and_technical_acronyms_in_bold_slots_pass() -> None:
    openers = (
        "As an **overlay maintainer**, I can **load the pinned CUE schema**, "
        "so that **PRs stay in sync**.",
        "As a **CI operator**, I can **inspect CUE, PR, CI, FN, and FP metrics**, "
        "so that **API and ITF regressions are caught early**.",
    )
    for opener in openers:
        assert pr_body_errors(_render_body(opener, REQUIRED_SECTIONS)) == []


def test_non_user_story_openings_and_i_want_still_fail() -> None:
    bad_openers = (
        "## Summary",
        "Fixes a bug in the PR body check.",
        "As an **overlay maintainer**, I want **pinned CUE schemas**, "
        "so that **PRs stay in sync**.",
    )
    for opener in bad_openers:
        assert pr_body_errors(_render_body(opener, REQUIRED_SECTIONS))


@hypothesis_given(role=_SLOT, capability=_SLOT, outcome=_SLOT)
def test_property_i_want_or_all_caps_always_fails(role: str, capability: str, outcome: str) -> None:
    i_want = f"As a **{role}**, I want **{capability}**, so that **{outcome}**."
    all_caps = f"AS A **{role}**, I CAN **{capability}**, SO THAT **{outcome}**."
    assert pr_body_errors(_render_body(i_want, REQUIRED_SECTIONS))
    assert pr_body_errors(_render_body(all_caps, REQUIRED_SECTIONS))


def test_pr_check_action_and_cli(tmp_path: Path) -> None:
    valid = _render_body(VALID_OPENER, REQUIRED_SECTIONS)
    invalid = "As a **maintainer**, I want **gates**."
    assert check(body=valid) == 0
    assert check(body=invalid) == 1
    assert check(527, body_reader=_FakeForge(PullRequest(body=valid))) == 0
    assert check(527, body_reader=_FakeForge(PullRequest(body=invalid))) == 1
    with pytest.raises(ValueError, match="pr_number or body"):
        check()

    body_file = tmp_path / "body.md"
    body_file.write_text(valid, encoding="utf-8")
    for argv, expected in (
        (["pr", "check", "--body-file", str(body_file)], 0),
        (["pr", "check", "--body", invalid], 1),
        (["pr", "check"], 2),
        (["pr", "check", "--body-file", str(tmp_path / "missing.md")], 2),
    ):
        with pytest.raises(SystemExit) as exc:
            cli_main(argv)
        assert exc.value.code == expected
