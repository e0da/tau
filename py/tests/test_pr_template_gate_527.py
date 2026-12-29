"""PR template completeness & applicability gate tests (#527, #811 observed negative fixture)."""

from __future__ import annotations

from tau.domain.pr_gate import pr_body_errors

# Observed live negative fixture from e0da/tau#811
PR_811_BODY = (
    "As a **maintainer**, I can **require explicit broker credentials across PR and event "
    "commands**, so that **a missing role credential causes a clear failure before any write**.\n\n"
    "## Summary\n\n"
    "Reuse the principal-bound broker settings across Python and Elixir and remove cross-surface "
    "credential fallbacks. Add a policy check to prevent those paths from returning. "
    "Part of #809.\n\n"
    "## Verification\n\n"
    "- **Observed failure (Red) / Legacy pin:** An absent broker setting could select a journal "
    "credential, and some broker failures escaped to the user as tracebacks.\n"
    "- **Passing checks (Green):** Focused builder tests and the normal hook passed. The delivery "
    "reran the full suite on the exact reviewed tip.\n\n"
    "## Defenses\n\n"
    "- Broker clients and event streams reject absent role settings. The PR and Check Run commands "
    "report broker failures without continuing.\n"
    "- The test hygiene suite scans Python and Elixir for the removed fallback paths.\n\n"
    "## Principles Cited\n\n"
    "- **Foundational Thinking** shares configuration at the broker boundary.\n"
    "- **Prove It Works** encodes the regression and verifies the rejection through the CLI."
)

PR_811_FILES: tuple[str, ...] = (
    "ex/lib/tau/entrypoints/journal/event_stream.ex",
    "ex/lib/tau/entrypoints/journal/router.ex",
    "py/tau/adapters/broker_http.py",
    "py/tau/adapters/config.py",
    "py/tau/entrypoints/cli.py",
)


def test_pr_811_observed_body_rejected_for_generic_verification_and_unnamed_defenses() -> None:
    """Observed #811 body fails closed for generic Verification prose and unnamed Defenses."""
    errors = pr_body_errors(PR_811_BODY, changed_files=PR_811_FILES)
    assert any("Verification" in e and "concrete runnable" in e for e in errors), errors
    assert any("Defenses" in e and "path:line" in e for e in errors), errors


def test_missing_summary_boundary_rejected_for_code_pr() -> None:
    body = (
        "As a **maintainer**, I can **enforce explicit credentials**, "
        "so that **fallbacks fail closed**.\n\n"
        "## Summary\n\n"
        "Refactors credential handling cleanly.\n\n"
        "## Verification\n\n"
        "- **Observed failure (Red) / Legacy pin:** `pytest tests/test_broker.py` failed.\n"
        "- **Passing checks (Green):** `mise run check` passed.\n\n"
        "## Defenses\n\n"
        "- Defense: none added\n\n"
        "## Principles Cited\n\n"
        "- **Prove It Works:** verified via pytest.\n"
    )
    errors = pr_body_errors(body, changed_files=PR_811_FILES)
    assert any("Summary" in e and "scope/boundary" in e for e in errors), errors


def test_untouched_template_placeholders_and_blank_fields_rejected() -> None:
    body = (
        "As a **maintainer**, I can **block untouched PR templates**, "
        "so that **blank fields never ship**.\n\n"
        "## Summary\n\n"
        "<!-- comment only -->\n"
        "TBD\n\n"
        "## Verification\n\n"
        "- **Observed failure (Red) / Legacy pin:**\n"
        "- **Passing checks (Green):** ...\n\n"
        "## Defenses\n\n"
        "- Defense: none added\n\n"
        "## Principles Cited\n\n"
        "- **Prove It Works:** verified.\n"
    )
    errors = pr_body_errors(body)
    assert any("Summary" in e and "must not be empty" in e for e in errors), errors
    assert any("Observed failure (Red) / Legacy pin" in e for e in errors), errors
    assert any("Passing checks (Green)" in e for e in errors), errors


def test_tier_2_positive_control_with_named_defenses_and_concrete_verification_passes() -> None:
    body = (
        "As a **maintainer**, I can **require explicit broker credentials**, "
        "so that **missing role credentials fail closed before any write**.\n\n"
        "## Summary\n\n"
        "Scope: `py/tau/adapters/broker_http.py` and `ex/lib/tau/entrypoints/journal/router.ex` "
        "(part of #809). Removes cross-surface credential fallbacks.\n\n"
        "## Verification\n\n"
        "- **Observed failure (Red) / Legacy pin:** `pytest py/tests/test_gh_app.py` failed when "
        "missing role credentials fell back to journal auth.\n"
        "- **Passing checks (Green):** `uv --directory py run pytest py/tests/test_gh_app.py` and "
        "`mise run check` passed.\n\n"
        "## Defenses\n\n"
        "- `py/tau/adapters/broker_http.py:42`: fail-closed check for missing principal credential "
        "(#809).\n\n"
        "## Principles Cited\n\n"
        "- **Prove It Works:** verified rejection via CLI and unit tests.\n"
    )
    assert pr_body_errors(body, changed_files=PR_811_FILES) == []


def test_tier_0_doc_only_pr_does_not_require_code_red_green_or_model_ref() -> None:
    body = (
        "As a **contributor**, I can **read updated guide prose**, "
        "so that **onboarding steps stay accurate**.\n\n"
        "## Summary\n\n"
        "Clarifies wording in the contributor guide.\n\n"
        "## Verification\n\n"
        "- Verified links render cleanly in markdown preview.\n\n"
        "## Defenses\n\n"
        "- Defense: none added\n\n"
        "## Principles Cited\n\n"
        "- **Plain Language:** removed ambiguous phrasing.\n"
    )
    assert pr_body_errors(body, changed_files=("docs/guides/pr-review.md",)) == []
