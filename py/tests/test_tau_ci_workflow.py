"""The reusable CI runs each project's pinned tools, never a floating `@latest` override."""

import re
from pathlib import Path

from tau.domain.ci_plan import RepoKind, plan

_WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "tau-ci.yml"


def _step_blocks() -> list[str]:
    text = _WORKFLOW.read_text(encoding="utf-8")
    return re.split(r"(?m)^      - name: ", text)[1:]


def test_reusable_ci_never_overrides_a_projects_tool_pin_with_latest() -> None:
    # A project pins its tools in mise.toml (and uv in pyproject's required-version). `mise exec
    # tool@latest` skips that pin, so a new release broke every pinned project's CI (uv 0.14.0,
    # 2026-12-18). Pin a tool with an exact version here only when no project pins it.
    text = _WORKFLOW.read_text(encoding="utf-8")
    assert re.findall(r"mise exec [\w.-]+@latest", text) == []


def test_reusable_ci_invokes_tau_ci_run_and_both_plans_run_mise_check() -> None:
    text = _WORKFLOW.read_text(encoding="utf-8")
    assert "tau ci run" in text
    assert ("mise", "run", "check") in [s.argv for s in plan(RepoKind.TAU)]
    assert ("mise", "run", "check") in [s.argv for s in plan(RepoKind.OVERLAY)]


def test_reusable_ci_caches_quint_with_same_pinned_cache_sha() -> None:
    blocks = _step_blocks()
    text = _WORKFLOW.read_text(encoding="utf-8")
    cache_shas = re.findall(r"uses:\s*actions/cache(?:/(?:restore|save))?@(\S+)", text)
    assert cache_shas
    assert len(set(cache_shas)) == 1
    assert re.fullmatch(r"[0-9a-f]{40}", cache_shas[0])

    restore_blocks = [
        b
        for b in blocks
        if re.search(r"uses:\s*actions/cache/restore@[0-9a-f]{40}", b)
        and re.search(r"path:\s*~/.quint\b", b)
    ]
    assert len(restore_blocks) == 2
    assert all("hashFiles('mise.toml')" in b for b in restore_blocks)

    warm_blocks = [
        b
        for b in blocks
        if b.startswith("Warm Quint Rust evaluator\n")
        and "quint run --backend=rust" in b
        and "steps.quint-cache.outputs.cache-hit != 'true'" in b
    ]
    assert len(warm_blocks) == 2

    save_blocks = [
        b
        for b in blocks
        if re.search(r"uses:\s*actions/cache/save@[0-9a-f]{40}", b)
        and re.search(r"path:\s*~/.quint\b", b)
        and "steps.quint-warm.outputs.warmed == 'true'" in b
    ]
    assert len(save_blocks) == 2
    assert all("hashFiles('mise.toml')" in b for b in save_blocks)


def test_reusable_ci_passes_github_token_to_ci_run_step() -> None:
    blocks = _step_blocks()
    ci_run_blocks = [b for b in blocks if b.startswith("Run this repo's CI\n")]
    assert len(ci_run_blocks) == 1
    assert re.search(
        r"(?m)^        env:\n(?:          .+\n)*?"
        r"          GITHUB_TOKEN:\s*\$\{\{\s*github\.token\s*\}\}\s*$",
        ci_run_blocks[0],
    )


def test_reusable_ci_enforces_pr_hygiene_for_tau_and_overlays() -> None:
    text = _WORKFLOW.read_text(encoding="utf-8")
    assert "name: Check PR title" in text
    assert "pull-requests: read" not in text
    assert "--stack-membership" not in text
    assert "uv --directory py run tau pr check --body-file" in text
    assert "uv run --frozen tau pr check --body-file" in text
    assert "needs: [pr-hygiene, lint-and-docs, py-tests, ex-tests]" in text


def test_ci_workflow_enforces_pr_stack_membership_with_pull_requests_read() -> None:
    ci_workflow = _WORKFLOW.with_name("ci.yml").read_text(encoding="utf-8")
    assert "pr-stack-membership:" in ci_workflow
    assert "pull-requests: read" in ci_workflow
    assert (
        "github.event.pull_request.base.ref != github.event.repository.default_branch"
        in ci_workflow
    )
    assert "--stack-membership" in ci_workflow


def test_ci_workflow_enforces_pr_ready_guard_without_widening_reusable_ci_permissions() -> None:
    reusable = _WORKFLOW.read_text(encoding="utf-8")
    assert "actions: read" not in reusable
    assert "pull-requests: read" not in reusable
    assert "checks: read" not in reusable
    assert "statuses: read" not in reusable
    assert "--ready-guard" not in reusable

    ci_workflow = _WORKFLOW.with_name("ci.yml").read_text(encoding="utf-8")
    assert "pr-ready-guard:" in ci_workflow
    assert "!github.event.pull_request.draft" in ci_workflow
    assert "ready_for_review" in ci_workflow
    assert "converted_to_draft" in ci_workflow
    ready_guard_block = re.split(
        r"(?m)^  [a-z0-9-]+:\n",
        ci_workflow.split("  pr-ready-guard:\n", 1)[1],
    )[0]
    assert "actions: read" in ready_guard_block
    assert "checks: read" in ready_guard_block
    assert "statuses: read" in ready_guard_block
    assert "--ready-guard" in ready_guard_block
