"""Executable pytest-bdd bindings and unit/CLI tests for docs/specs/pr-body-profile.feature."""
# pyright: reportUntypedFunctionDecorator=false, reportUnknownMemberType=false

from __future__ import annotations

from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tau import composition
from tau.adapters.config import config, load_config
from tau.app.pr import check
from tau.contracts.pr import PullRequest
from tau.domain.pr_gate import (
    DEFAULT_PR_BODY_PROFILE,
    VALID_PR_BODY_PROFILES,
    evaluate_pr,
    evaluate_ready_guard,
    pr_body_errors,
)
from tau.entrypoints.cli import main as cli_main

REPO_ROOT = Path(__file__).resolve().parents[2]
scenarios(str(REPO_ROOT / "docs" / "specs" / "pr-body-profile.feature"))

VALID_SOFTWARE_BODY = (
    "As a **maintainer**, I can **configure PR body profiles**, "
    "so that **research repositories use a fitting template**.\n\n"
    "## Summary\n\n"
    "Adds declarative `pr.body_profile` selection.\n\n"
    "## Verification\n\n"
    "- **Which repo?** `e0da/tau` (base).\n"
    "- **Passing checks (Green):** `mise run check` passed.\n\n"
    "## Defenses\n\n"
    "- `src/model.py:42`: validates profile selection.\n\n"
    "## Principles Cited\n\n"
    "- **Prove It Works:** verified with BDD specs.\n"
)

VALID_RESEARCH_BODY = (
    "**TL;DR** Simulated wave benchmark preserved 3,260 binary signs across 96 steps.\n\n"
    "**Abstract** Can one simulated wave carry multiple payloads while preserving readout? "
    "Across 1,200 synthetic trials, shared storage preserved every sign at moderate phase.\n\n"
    "## Benchmark setup\n\n"
    "Each trial launches a normalized complex vector through a sparse graph.\n\n"
    "## Discussion and conclusion\n\n"
    "Shared storage preserved the payload; readout separation restored baseline accuracy.\n\n"
    "## Reproduce\n\n"
    "### Verification\n\n"
    "Run `pytest tests/test_wave_benchmark.py` and `mise run check`.\n\n"
    "### Defenses\n\n"
    "- `src/model.py:42`: rejects graph reconfiguration while a wave is stored.\n\n"
    "### Commands\n\n"
    "```sh\n"
    "python scripts/run_benchmark.py --steps 96\n"
    "```\n"
)


class Ctx:
    def __init__(self) -> None:
        self.body: str = ""
        self.changed_files: list[str] = []
        self.errors: list[str] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("a valid software PR body")
def _software_body(ctx: Ctx) -> None:
    ctx.body = VALID_SOFTWARE_BODY


@given("a valid research paper PR body")
def _research_body(ctx: Ctx) -> None:
    ctx.body = VALID_RESEARCH_BODY


@given("a valid research paper PR body with inline visual evidence")
def _research_body_with_visual(ctx: Ctx) -> None:
    ctx.body = VALID_RESEARCH_BODY + "\n![Atlas preview](https://example.com/atlas.png)\n"


@given("a valid research paper PR body citing a GitHub blob permalink in Defenses")
def _research_body_with_blob_link(ctx: Ctx) -> None:
    ctx.body = VALID_RESEARCH_BODY.replace(
        "- `src/model.py:42`: rejects graph reconfiguration while a wave is stored.",
        "[Guard check](https://github.com/example/bench/blob/abcdef1234567/src/model.py#L42-L60) "
        "rejects graph reconfiguration while a wave is stored.",
    )


@given("a research paper PR body missing the TL;DR opener")
def _missing_tldr(ctx: Ctx) -> None:
    ctx.body = VALID_RESEARCH_BODY.split("\n\n", 1)[1]


@given("a research paper PR body missing the Abstract paragraph")
def _missing_abstract(ctx: Ctx) -> None:
    parts = VALID_RESEARCH_BODY.split("\n\n")
    ctx.body = "\n\n".join(part for part in parts if not part.startswith("**Abstract**"))


@given("a research paper PR body missing the conclusion section")
def _missing_conclusion(ctx: Ctx) -> None:
    ctx.body = VALID_RESEARCH_BODY.replace(
        "## Discussion and conclusion\n\n"
        "Shared storage preserved the payload; readout separation restored baseline accuracy.\n\n",
        "",
    )


@given("a research paper PR body missing the Reproduce section")
def _missing_reproduce(ctx: Ctx) -> None:
    ctx.body = VALID_RESEARCH_BODY.split("## Reproduce", 1)[0] + "\n## Defenses\n\n- None added\n"


@given("a research paper PR body missing the Defenses section")
def _missing_defenses(ctx: Ctx) -> None:
    ctx.body = VALID_RESEARCH_BODY.replace(
        "### Defenses\n\n"
        "- `src/model.py:42`: rejects graph reconfiguration while a wave is stored.\n\n",
        "",
    )


@given("a research paper PR body with an unnamed Defenses entry")
def _unnamed_defenses(ctx: Ctx) -> None:
    ctx.body = VALID_RESEARCH_BODY.replace(
        "- `src/model.py:42`: rejects graph reconfiguration while a wave is stored.",
        "- Added extra validation checks.",
    )


@given(parsers.parse('the changed files include "{path}"'))
def _add_changed_file(ctx: Ctx, path: str) -> None:
    ctx.changed_files.append(path)


@when(parsers.parse('I validate the PR body with profile "{profile}"'))
def _validate_with_profile(ctx: Ctx, profile: str) -> None:
    ctx.errors = pr_body_errors(
        ctx.body,
        changed_files=tuple(ctx.changed_files),
        body_profile=profile,
    )


@then("validation succeeds with no errors")
def _assert_ok(ctx: Ctx) -> None:
    assert ctx.errors == []


@then(parsers.parse('validation fails mentioning "{needle}"'))
def _assert_mentions(ctx: Ctx, needle: str) -> None:
    assert any(needle in err for err in ctx.errors), ctx.errors


def test_research_paper_preserves_universal_hygiene_checks() -> None:
    with_repeat = VALID_RESEARCH_BODY + "\nPassed 5/5 consecutive runs.\n"
    assert any(
        "Repeat-run" in err for err in pr_body_errors(with_repeat, body_profile="research_paper")
    )

    with_backtick_ref = VALID_RESEARCH_BODY + "\nTracks `#527`.\n"
    assert any(
        "Backticked" in err
        for err in pr_body_errors(with_backtick_ref, body_profile="research_paper")
    )

    with_packed_related = VALID_RESEARCH_BODY + "\n## Related\n\n- #527, #820\n"
    assert any(
        "Related" in err
        for err in pr_body_errors(with_packed_related, body_profile="research_paper")
    )


def test_config_and_composition_pr_body_profile_defaults_and_fail_closed() -> None:
    assert DEFAULT_PR_BODY_PROFILE == "software_pr"
    assert set(VALID_PR_BODY_PROFILES) == {"software_pr", "research_paper"}
    assert load_config().get("pr.body_profile") == "software_pr"
    assert composition.pr_body_profile() == "software_pr"

    with config.scope({"pr": {"body_profile": "research_paper"}}):
        assert composition.pr_body_profile() == "research_paper"

    with (
        config.scope({"pr": {"body_profile": "bogus"}}),
        pytest.raises(ValueError, match=r"Unsupported pr\.body_profile 'bogus'"),
    ):
        composition.pr_body_profile()


def test_evaluate_pr_and_ready_guard_fail_closed_on_unknown_body_profile() -> None:
    pr = PullRequest(head_ref_oid="a" * 40, is_draft=False, body=VALID_SOFTWARE_BODY)
    eval_errors = evaluate_pr(pr, allow_draft=True, body_profile="bogus")
    assert any("Unsupported pr.body_profile 'bogus'" in err for err in eval_errors)

    guard_errors = evaluate_ready_guard(pr, body_profile="bogus")
    assert any("Unsupported pr.body_profile 'bogus'" in err for err in guard_errors)


def test_cli_pr_check_body_profile_override_and_config(tmp_path: Path) -> None:
    body_file = tmp_path / "paper.md"
    body_file.write_text(VALID_RESEARCH_BODY, encoding="utf-8")

    assert check(body=VALID_RESEARCH_BODY, body_profile="research_paper") == 0
    assert check(body=VALID_RESEARCH_BODY, body_profile="software_pr") == 1
    assert check(body=VALID_RESEARCH_BODY, body_profile="bogus") == 1

    with pytest.raises(SystemExit) as ok_override:
        cli_main(["pr", "check", "--body-file", str(body_file), "--body-profile", "research_paper"])
    assert ok_override.value.code == 0

    with pytest.raises(SystemExit) as fail_default:
        cli_main(["pr", "check", "--body-file", str(body_file)])
    assert fail_default.value.code == 1

    with config.scope({"pr": {"body_profile": "research_paper"}}):
        with pytest.raises(SystemExit) as ok_from_config:
            cli_main(["pr", "check", "--body-file", str(body_file)])
        assert ok_from_config.value.code == 0

    with pytest.raises(SystemExit) as fail_bogus:
        cli_main(["pr", "check", "--body-file", str(body_file), "--body-profile", "bogus"])
    assert fail_bogus.value.code == 1
