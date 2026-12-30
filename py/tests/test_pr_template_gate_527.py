"""PR template completeness & structure gate tests (#527, #811 observed negative fixture)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from tau.app import pr as pr_app
from tau.contracts.pr import PullRequest
from tau.domain.pr_gate import evaluate_review_packet, pr_body_errors
from tau.entrypoints.cli import main as cli_main

REPO_ROOT = Path(__file__).resolve().parents[2]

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


def test_hosted_workflows_invoke_numbered_pr_check_with_pull_requests_read() -> None:
    """Neither hosted PR-body workflow may pass --body-file without diff context (#527, #820)."""
    for rel_path in (".github/workflows/pr-body.yml", ".github/workflows/tau-ci.yml"):
        text = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
        assert "tau pr check --body-file" not in text, f"{rel_path} still bypasses diff context"
        assert 'tau pr check "$PR_NUMBER" --repo "$PR_REPO"' in text, rel_path
        assert "pull-requests: read" in text, rel_path


def test_hosted_cli_command_path_rejects_original_811_and_accepts_corrected_811_and_818(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Hosted `tau pr check <num> --repo <slug>` uses PR files through the single validator."""
    doc_818_body = (
        "As a **reviewer**, I can **route cold sessions to the required review tier**, "
        "so that **red-team checks run on tier-2 diffs**.\n\n"
        "## Summary\n\nUpdates review routing docs (#668).\n\n"
        "## Verification\n\n- Verified links and docs check.\n\n"
        "## Defenses\n\n- Defense: none added\n\n"
        "## Principles Cited\n\n- **Plain Language:** clarified review guidance.\n"
    )
    prs_by_num: dict[int, PullRequest] = {
        811: PullRequest(
            body=PR_811_BODY,
            files=tuple({"path": p} for p in PR_811_FILES),
        ),
        8110: PullRequest(
            body=PR_811_ACCEPTED_REPLACEMENT,
            files=tuple({"path": p} for p in PR_811_FILES),
        ),
        818: PullRequest(
            body=doc_818_body,
            files=({"path": "docs/guides/pr-review.md"}, {"path": "docs/guides/model-to-ship.md"}),
        ),
    }
    seen_repos: list[str | None] = []

    class _FakeSubprocessGh:
        def __init__(self, *, repo: str | None = None) -> None:
            seen_repos.append(repo)

        def view_pr_body_and_files(self, pr_number: int) -> tuple[str, tuple[str, ...]]:
            pr = prs_by_num[pr_number]
            return pr.body, tuple(
                str(entry.get("path") or "") for entry in pr.files if entry.get("path")
            )

        def view_pr(self, pr_number: int) -> PullRequest:
            raise AssertionError(
                f"body gate must use narrow view_pr_body_and_files, not view_pr({pr_number})"
            )

    monkeypatch.setattr(pr_app, "SubprocessGh", _FakeSubprocessGh)

    with pytest.raises(SystemExit) as orig_exc:
        cli_main(["pr", "check", "811", "--repo", "e0da/tau"])
    assert orig_exc.value.code == 1
    err = capsys.readouterr().err
    assert "Which repo?" in err
    assert "Defenses" in err

    with pytest.raises(SystemExit) as fixed_exc:
        cli_main(["pr", "check", "8110", "--repo", "e0da/tau"])
    assert fixed_exc.value.code == 0

    with pytest.raises(SystemExit) as doc_exc:
        cli_main(["pr", "check", "818", "--repo", "e0da/tau"])
    assert doc_exc.value.code == 0

    assert seen_repos == ["e0da/tau", "e0da/tau", "e0da/tau"]


def test_subprocess_gh_view_pr_body_and_files_queries_only_body_and_files() -> None:
    """Narrow body/files projection avoids statusCheckRollup and checks:read (#527, #820)."""
    import json
    import subprocess

    from tau.adapters.gh_pr import SubprocessGh

    seen_cmds: list[list[str]] = []

    def _fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        seen_cmds.append(list(cmd))
        payload = {
            "body": PR_811_ACCEPTED_REPLACEMENT,
            "files": [{"path": "py/tau/domain/pr_gate.py"}],
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    gh = SubprocessGh(run=_fake_run, repo="e0da/tau")
    body, files = gh.view_pr_body_and_files(820)
    assert body == PR_811_ACCEPTED_REPLACEMENT
    assert files == ("py/tau/domain/pr_gate.py",)
    assert len(seen_cmds) == 1
    assert seen_cmds[0] == [
        "gh",
        "pr",
        "view",
        "820",
        "-R",
        "e0da/tau",
        "--json",
        "body,files",
    ]
    assert "statusCheckRollup" not in " ".join(seen_cmds[0])


def test_packet_validation_uses_exact_snapshot_before_ci_or_reviews() -> None:
    packet = PullRequest(
        title="feat(pr): verify the review packet",
        head_ref_oid="a" * 40,
        body=PR_811_ACCEPTED_REPLACEMENT,
        files=tuple({"path": path} for path in PR_811_FILES),
        changed_file_count=len(PR_811_FILES),
        is_draft=True,
        mergeable="CONFLICTING",
    )
    assert evaluate_review_packet(packet) == []


def test_packet_validation_rejects_truncated_scope_and_requires_visual_evidence() -> None:
    packet = PullRequest(
        title="Unstructured software title",
        head_ref_oid="a" * 40,
        body=PR_811_ACCEPTED_REPLACEMENT,
        files=({"path": "web/src/Card.tsx"},),
        changed_file_count=1,
    )
    errors = evaluate_review_packet(packet)
    assert any("Conventional Commits" in error for error in errors)
    assert any("inline visual evidence" in error for error in errors)

    errors = evaluate_review_packet(replace(packet, files=()))
    assert any("changed-file scope" in error for error in errors)


@pytest.mark.parametrize("head", ["abc1234", "a" * 39, "a" * 39 + "z", "a" * 40 + "\n"])
def test_packet_validation_requires_an_exact_head(head: str) -> None:
    packet = PullRequest(
        title="feat(pr): verify the review packet",
        head_ref_oid=head,
        body=PR_811_ACCEPTED_REPLACEMENT,
        files=tuple({"path": path} for path in PR_811_FILES),
        changed_file_count=len(PR_811_FILES),
    )
    assert any("head SHA" in error for error in evaluate_review_packet(packet))


@pytest.mark.parametrize(
    ("override", "exit_code"),
    [
        ({}, 0),
        ({"headRefOid": ["a" * 40]}, 1),
        ({"changedFiles": 0, "files": None}, 1),
        ({"changedFiles": 0, "files": []}, 0),
        (
            {"changedFiles": 1, "files": [{"path": "README.md"}, "web/src/Card.tsx"]},
            1,
        ),
        ({"changedFiles": 1, "files": [{"path": False}]}, 1),
    ],
)
def test_packet_cli_reads_only_current_packet_fields(
    monkeypatch: pytest.MonkeyPatch, override: dict[str, object], exit_code: int
) -> None:
    import json
    import subprocess

    from tau.adapters.gh_pr import SubprocessGh

    def run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        assert cmd == [
            "gh",
            "pr",
            "view",
            "854",
            "-R",
            "e0da/tau",
            "--json",
            "body,changedFiles,files,headRefOid,state,title",
        ]
        payload = {
            "title": "feat(pr): verify the review packet",
            "body": PR_811_ACCEPTED_REPLACEMENT,
            "headRefOid": "a" * 40,
            "changedFiles": len(PR_811_FILES),
            "files": [{"path": path} for path in PR_811_FILES],
            "state": "OPEN",
            **override,
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    def gh(*, repo: str | None) -> SubprocessGh:
        return SubprocessGh(run=run, repo=repo)

    monkeypatch.setattr(pr_app, "SubprocessGh", gh)
    with pytest.raises(SystemExit) as outcome:
        cli_main(
            [
                "pr",
                "check",
                "854",
                "--packet",
                "--repo",
                "e0da/tau",
                "--body-profile",
                "software_pr",
            ]
        )
    assert outcome.value.code == exit_code
