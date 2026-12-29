"""PR template completeness & structure gate tests (#527, #811 observed negative fixture)."""

from __future__ import annotations

from tau.domain.pr_gate import pr_body_errors

# Observed live negative fixture from e0da/tau#811 (missing Which repo? + unnamed Defenses)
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

# Accepted #811 replacement: explicit Which repo?, indented evidence under blank label parents,
# and per-bullet path:line Defenses.
PR_811_ACCEPTED_REPLACEMENT = (
    "As a **maintainer**, I can **require explicit broker credentials across PR and event "
    "commands**, so that **a missing role credential causes a clear failure before any write**.\n\n"
    "## Summary\n\n"
    "Reuse the principal-bound broker settings across Python and Elixir and remove cross-surface "
    "credential fallbacks. Part of #809.\n\n"
    "## Verification\n\n"
    "- **Which repo?** This change names nothing private and nothing specific to one org; "
    "overlay-specific parts go to an overlay.\n"
    "- **Observed failure (Red) / Legacy pin:**\n"
    "  - `pytest py/tests/test_gh_app.py` reproduced ambient journal fallback on missing role.\n"
    "- **Passing checks (Green):**\n"
    "  - `uv --directory py run pytest py/tests/test_gh_app.py` and `mise run check` passed.\n\n"
    "## Defenses\n\n"
    "- `py/tau/adapters/broker_http.py:42`: reject absent role settings before any write (#809).\n"
    "- `ex/lib/tau/entrypoints/journal/router.ex:88`: fail closed on missing broker principal "
    "(#809).\n\n"
    "## Principles Cited\n\n"
    "- **Foundational Thinking** shares configuration at the broker boundary.\n"
    "- **Prove It Works** encodes the regression and verifies rejection through the CLI.\n"
)


def test_pr_811_observed_body_rejected_for_missing_which_repo_and_unnamed_defenses() -> None:
    """Observed #811 body fails closed for missing Which repo? boundary and unnamed Defenses."""
    errors = pr_body_errors(PR_811_BODY, changed_files=PR_811_FILES)
    assert any("Which repo?" in e for e in errors), errors
    assert sum("Defenses" in e and "path:line" in e for e in errors) == 2, errors


def test_accepted_pr_811_replacement_with_indented_label_children_passes() -> None:
    """Accepted #811 replacement with blank parent labels + indented children passes cleanly."""
    assert pr_body_errors(PR_811_ACCEPTED_REPLACEMENT, changed_files=PR_811_FILES) == []


def test_only_missing_which_repo_boundary_rejected() -> None:
    """Valid in every other respect, ONLY missing Which repo? fails closed."""
    body = PR_811_ACCEPTED_REPLACEMENT.replace(
        "- **Which repo?** This change names nothing private and nothing specific to one org; "
        "overlay-specific parts go to an overlay.\n",
        "",
    )
    errors = pr_body_errors(body, changed_files=PR_811_FILES)
    assert len(errors) == 1, errors
    assert "Which repo?" in errors[0]


def test_stray_inline_code_does_not_bypass_missing_verification_fields() -> None:
    """Stray backticked text in Verification cannot satisfy missing template fields."""
    body = (
        "As a **maintainer**, I can **require explicit credentials**, "
        "so that **fallbacks fail closed**.\n\n"
        "## Summary\n\n"
        "Removes fallback credential selection (#809).\n\n"
        "## Verification\n\n"
        "- Ran `foo` locally and checked `main`.\n\n"
        "## Defenses\n\n"
        "- Defense: none added\n\n"
        "## Principles Cited\n\n"
        "- **Prove It Works:** verified.\n"
    )
    errors = pr_body_errors(body, changed_files=PR_811_FILES)
    assert any("Which repo?" in e for e in errors), errors
    assert any("Passing checks (Green)" in e for e in errors), errors
    assert any("Observed failure (Red)" in e for e in errors), errors


def test_mixed_defenses_rejected_both_none_added_and_partial_named() -> None:
    """'none added' must be sole declaration, and one named defense cannot bless unnamed ones."""
    mixed_none = PR_811_ACCEPTED_REPLACEMENT.replace(
        "- `ex/lib/tau/entrypoints/journal/router.ex:88`: fail closed on missing broker principal "
        "(#809).",
        "- Defense: none added",
    )
    errs_none = pr_body_errors(mixed_none, changed_files=PR_811_FILES)
    assert any("mixes 'none added'" in e for e in errs_none), errs_none

    partial_named = PR_811_ACCEPTED_REPLACEMENT.replace(
        "- `ex/lib/tau/entrypoints/journal/router.ex:88`: fail closed on missing broker principal "
        "(#809).",
        "- Event streams reject absent role settings without continuing.",
    )
    errs_partial = pr_body_errors(partial_named, changed_files=PR_811_FILES)
    assert any("entry #2" in e and "path:line" in e for e in errs_partial), errs_partial


def test_untouched_template_placeholders_and_blank_fields_without_children_rejected() -> None:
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


def test_tier_0_doc_only_pr_does_not_require_code_red_green_or_which_repo() -> None:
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
