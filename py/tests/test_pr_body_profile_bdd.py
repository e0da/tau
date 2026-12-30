"""Executable pytest-bdd bindings and unit/CLI tests for docs/specs/pr-body-profile.feature."""
# pyright: reportUntypedFunctionDecorator=false, reportUnknownMemberType=false

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tau import composition
from tau.adapters import env as tau_env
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


@given("a research paper PR body with required sections hidden in HTML comments")
def _hidden_in_html_comments(ctx: Ctx) -> None:
    ctx.body = (
        "**TL;DR** Simulated wave benchmark preserved signs across 96 steps.\n\n"
        "**Abstract** Shared storage preserved every sign at moderate phase.\n\n"
        "<!--\n"
        "## Discussion\n\n"
        "Hidden conclusion.\n\n"
        "## Reproduce\n\n"
        "Run pytest.\n\n"
        "### Defenses\n\n"
        "- `src/a.py:1`: fake\n"
        "-->\n"
    )


@given("a research paper PR body with Defenses only inside a fenced code block")
def _defenses_only_in_code_fence(ctx: Ctx) -> None:
    ctx.body = (
        "**TL;DR** Simulated wave benchmark preserved signs across 96 steps.\n\n"
        "**Abstract** Shared storage preserved every sign at moderate phase.\n\n"
        "## Discussion\n\n"
        "Shared storage preserved the payload.\n\n"
        "## Reproduce\n\n"
        "```markdown\n"
        "### Defenses\n\n"
        "- `src/a.py:1`: fake\n"
        "```\n"
    )


@given("a research paper PR body whose Reproduce section contains only Defenses")
def _tautological_reproduce(ctx: Ctx) -> None:
    ctx.body = (
        "**TL;DR** Simulated wave benchmark preserved signs across 96 steps.\n\n"
        "**Abstract** Shared storage preserved every sign at moderate phase.\n\n"
        "## Discussion\n\n"
        "Shared storage preserved the payload.\n\n"
        "## Reproduce\n\n"
        "### Defenses\n\n"
        "- None added\n"
    )


@given("a research paper PR body with disallowed inline math macro")
def _disallowed_inline_math_macro(ctx: Ctx) -> None:
    ctx.body = VALID_RESEARCH_BODY + "\nInline phase uses $\\operatorname{Im}(\\bar a b)$.\n"


@given("a research paper PR body with disallowed display math macro")
def _disallowed_display_math_macro(ctx: Ctx) -> None:
    ctx.body = VALID_RESEARCH_BODY + "\n$$\\operatorname{Re}\\langle x, y \\rangle$$\n"


@given("a research paper PR body with disallowed fenced math macro")
def _disallowed_fenced_math_macro(ctx: Ctx) -> None:
    ctx.body = VALID_RESEARCH_BODY + "\n```math\n\\operatorname{Tr}(A)\n```\n"


@given(
    "a research paper PR body with supported math and code snippets mentioning disallowed macros"
)
def _supported_math_and_code_snippets(ctx: Ctx) -> None:
    ctx.body = (
        VALID_RESEARCH_BODY
        + "\nSupported inline $\\mathrm{Im}(\\bar a b)$ and display:\n\n"
        + "$$c = \\frac{|ix+e|^2 - |ix-e|^2}{4}$$\n\n"
        + "Code mention `\\operatorname{Im}` stays ignored.\n\n"
        + "```tex\n\\operatorname{Im}(\\bar a b)\n```\n"
    )


@given("a valid software PR body containing a LaTeX math macro")
def _software_body_with_math_macro(ctx: Ctx) -> None:
    ctx.body = VALID_SOFTWARE_BODY + "\nFormula: $\\operatorname{Im}(\\bar a b)$.\n"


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


def test_fenced_defenses_does_not_shadow_real_defenses_below() -> None:
    body_valid_below = (
        "**TL;DR** Simulated wave benchmark preserved signs.\n\n"
        "**Abstract** Shared storage preserved every sign.\n\n"
        "## Discussion\n\n"
        "Shared storage preserved the payload.\n\n"
        "## Reproduce\n\n"
        "```markdown\n"
        "### Defenses\n\n"
        "- `src/fake.py:1`: inside code fence\n"
        "```\n\n"
        "### Defenses\n\n"
        "- `src/real.py:42`: real guard outside code fence.\n"
    )
    assert pr_body_errors(body_valid_below, body_profile="research_paper") == []

    body_invalid_below = body_valid_below.replace(
        "- `src/real.py:42`: real guard outside code fence.",
        "- Unnamed real defense entry.",
    )
    errors = pr_body_errors(body_invalid_below, body_profile="research_paper")
    assert any("Defenses" in err for err in errors), errors

    body_tilde_fence = (
        "**TL;DR** Simulated wave benchmark preserved signs.\n\n"
        "**Abstract** Shared storage preserved every sign.\n\n"
        "## Discussion\n\n"
        "Shared storage preserved the payload.\n\n"
        "## Reproduce\n\n"
        "~~~markdown\n"
        "### Defenses\n\n"
        "- `src/fake.py:1`: inside tilde fence\n"
        "~~~\n"
    )
    tilde_errors = pr_body_errors(body_tilde_fence, body_profile="research_paper")
    assert any("Defenses" in err for err in tilde_errors), tilde_errors


def test_reproduce_accepts_content_before_or_after_nested_defenses() -> None:
    before = (
        "**TL;DR** Simulated wave benchmark preserved signs.\n\n"
        "**Abstract** Shared storage preserved every sign.\n\n"
        "## Discussion\n\n"
        "Shared storage preserved the payload.\n\n"
        "## Reproduce\n\n"
        "Run `pytest tests/test_wave_benchmark.py`.\n\n"
        "### Defenses\n\n"
        "- None added\n"
    )
    assert pr_body_errors(before, body_profile="research_paper") == []

    after = (
        "**TL;DR** Simulated wave benchmark preserved signs.\n\n"
        "**Abstract** Shared storage preserved every sign.\n\n"
        "## Discussion\n\n"
        "Shared storage preserved the payload.\n\n"
        "## Reproduce\n\n"
        "### Defenses\n\n"
        "- None added\n\n"
        "### Commands\n\n"
        "```sh\n"
        "pytest tests/test_wave_benchmark.py\n"
        "```\n"
    )
    assert pr_body_errors(after, body_profile="research_paper") == []


@pytest.mark.parametrize(
    "argv",
    [
        ["pr", "check", "--body-file", "{body_file}"],
        ["pr", "check", "1", "--ready-guard"],
        ["pr", "ready", "1"],
        ["pr", "merge", "1"],
    ],
)
def test_cli_pr_subcommands_fail_cleanly_on_invalid_body_profile_env(
    argv: list[str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    body_file = tmp_path / "paper.md"
    body_file.write_text(VALID_RESEARCH_BODY, encoding="utf-8")
    resolved_argv = [arg.format(body_file=body_file) for arg in argv]

    with tau_env.scope({"TAU_PR_BODY_PROFILE": "bogus"}), pytest.raises(SystemExit) as exc_info:
        cli_main(resolved_argv)
    assert exc_info.value.code == 1
    err = capsys.readouterr().err
    assert "error:" in err
    assert "bogus" in err


def test_mise_toml_env_body_profile_reaches_pr_check_and_ready_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body_file = tmp_path / "paper.md"
    body_file.write_text(VALID_RESEARCH_BODY, encoding="utf-8")
    (tmp_path / "mise.toml").write_text(
        '[env]\nTAU_PR_BODY_PROFILE = "research_paper"\n',
        encoding="utf-8",
    )

    workflow_text = (REPO_ROOT / ".github" / "workflows" / "tau-ci.yml").read_text(encoding="utf-8")
    hygiene_cmd = 'mise exec -- uv run --frozen tau pr check "$PR_NUMBER" --repo "$PR_REPO"'
    assert hygiene_cmd in workflow_text
    assert 'mise exec -- uv run --frozen tau pr check "$PR_NUMBER" \\\n' in workflow_text
    assert "--ready-guard" in workflow_text

    mise_bin = shutil.which("mise")
    if mise_bin is not None:
        env = dict(os.environ)
        env.pop("TAU_PR_BODY_PROFILE", None)
        env["MISE_TRUSTED_CONFIG_PATHS"] = str(tmp_path)
        env["PYTHONPATH"] = str(REPO_ROOT / "py")
        proc = subprocess.run(
            [
                mise_bin,
                "exec",
                "--",
                sys.executable,
                "-m",
                "tau.entrypoints.cli",
                "pr",
                "check",
                "--body-file",
                str(body_file),
            ],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout

    captured_profiles: list[str] = []

    def _fake_pr_check(
        pr_number: int | None = None,
        *,
        body_profile: str = DEFAULT_PR_BODY_PROFILE,
        **_kwargs: object,
    ) -> int:
        assert pr_number == 42
        captured_profiles.append(body_profile)
        return 0

    monkeypatch.setattr("tau.composition.actions.pr_check", _fake_pr_check)
    monkeypatch.setattr("tau.composition.system_model", lambda: object())
    with (
        tau_env.scope({"TAU_PR_BODY_PROFILE": "research_paper"}),
        pytest.raises(SystemExit) as ready_guard_exit,
    ):
        cli_main(["pr", "check", "42", "--ready-guard"])
    assert ready_guard_exit.value.code == 0
    assert captured_profiles == ["research_paper"]


def test_research_paper_math_macro_lint_boundaries() -> None:
    multiline_display = VALID_RESEARCH_BODY + "\n$$\n\\operatorname{Re}\\langle x, y \\rangle\n$$\n"
    errors = pr_body_errors(multiline_display, body_profile="research_paper")
    assert any("\\operatorname" in err and "\\mathrm{...}" in err for err in errors), errors

    tilde_math = VALID_RESEARCH_BODY + "\n~~~math\n\\operatorname{Tr}(A)\n~~~\n"
    tilde_errors = pr_body_errors(tilde_math, body_profile="research_paper")
    assert any("\\operatorname" in err for err in tilde_errors), tilde_errors

    non_math_fences = (
        VALID_RESEARCH_BODY
        + "\n```python\nexpr = r'\\operatorname{Im}'\n```\n"
        + "\n```\n\\operatorname{Im}\n```\n"
    )
    assert pr_body_errors(non_math_fences, body_profile="research_paper") == []


def test_research_paper_math_macro_currency_and_backtick_math_boundaries() -> None:
    currency_then_math = VALID_RESEARCH_BODY + "\nCosts $5, see $\\operatorname{Im}(z)$.\n"
    errors = pr_body_errors(currency_then_math, body_profile="research_paper")
    assert any("\\operatorname" in err for err in errors), errors

    currency_prose_only = VALID_RESEARCH_BODY + "\nCosts $5 for \\operatorname{Im} and $10.\n"
    assert pr_body_errors(currency_prose_only, body_profile="research_paper") == []

    gfm_backtick_math = VALID_RESEARCH_BODY + "\nInline $`\\operatorname{Im}(z)`$.\n"
    bt_errors = pr_body_errors(gfm_backtick_math, body_profile="research_paper")
    assert any("\\operatorname" in err for err in bt_errors), bt_errors

    safe_controls = (
        VALID_RESEARCH_BODY
        + "\nEscaped \\$\\operatorname{Im}(z)\\$ stays prose.\n"
        + "Budget is $5 and $10 total.\n"
        + "Multi-backtick code span ``\\operatorname{Im}`` stays ignored.\n"
    )
    assert pr_body_errors(safe_controls, body_profile="research_paper") == []
