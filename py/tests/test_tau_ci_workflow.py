"""The reusable CI runs each project's pinned tools, never a floating `@latest` override."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any, cast

from tau.domain.ci_plan import RepoKind, plan

_WORKFLOWS_DIR = Path(__file__).resolve().parents[2] / ".github" / "workflows"
_WORKFLOW = _WORKFLOWS_DIR / "tau-ci.yml"
_SHA_PIN_RE = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")
_QUINT_CHECK_CMD_RE = re.compile(r"\bmise\s+run\s+(?:model:check|check)\b|\btau\s+ci\s+run\b")


def _load_workflow(path: Path) -> dict[str, Any]:
    output = subprocess.run(
        ["cue", "export", "yaml:", str(path), "--out", "json"],
        text=True,
        capture_output=True,
        check=True,
        timeout=30,
    )
    data: Any = json.loads(output.stdout)
    assert isinstance(data, dict)
    return cast(dict[str, Any], data)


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


def test_nightly_models_workflow_pins_actions_disables_credentials_and_warms_quint() -> None:
    workflow = _load_workflow(_WORKFLOWS_DIR / "nightly-models.yml")
    steps: list[dict[str, Any]] = workflow["jobs"]["models"]["steps"]

    uses_values = [step["uses"] for step in steps if "uses" in step]
    assert uses_values
    for uses in uses_values:
        assert _SHA_PIN_RE.fullmatch(uses), f"unpinned action reference: {uses!r}"

    reusable_cache_shas = set(
        re.findall(
            r"uses:\s*actions/cache(?:/(?:restore|save))?@([0-9a-f]{40})",
            _WORKFLOW.read_text(encoding="utf-8"),
        )
    )
    assert len(reusable_cache_shas) == 1
    nightly_cache_shas = {
        uses.split("@", 1)[1] for uses in uses_values if uses.startswith("actions/cache")
    }
    assert nightly_cache_shas == reusable_cache_shas

    checkout = steps[0]
    assert checkout["uses"].startswith("actions/checkout@")
    assert checkout["with"].get("persist-credentials") is False

    restore_idx = next(
        i
        for i, step in enumerate(steps)
        if step.get("uses", "").startswith("actions/cache/restore@")
        and step.get("with", {}).get("path") == "~/.quint"
    )
    warm_idx = next(
        i for i, step in enumerate(steps) if "quint run --backend=rust" in str(step.get("run", ""))
    )
    save_idx = next(
        i
        for i, step in enumerate(steps)
        if step.get("uses", "").startswith("actions/cache/save@")
        and step.get("with", {}).get("path") == "~/.quint"
    )
    model_check_idx = next(
        i for i, step in enumerate(steps) if "mise run model:check" in str(step.get("run", ""))
    )

    assert restore_idx < warm_idx < save_idx < model_check_idx
    assert "hashFiles('mise.toml')" in str(steps[restore_idx]["with"]["key"])
    assert steps[save_idx]["with"]["key"] == steps[restore_idx]["with"]["key"]
    assert "steps.quint-cache.outputs.cache-hit != 'true'" in str(steps[warm_idx].get("if", ""))
    assert "steps.quint-cache.outputs.cache-hit != 'true'" in str(steps[save_idx].get("if", ""))
    assert "steps.quint-warm.outputs.warmed == 'true'" in str(steps[save_idx].get("if", ""))
    assert steps[model_check_idx].get("env", {}).get("TAU_MODEL_PROFILE") == "nightly"


def test_every_workflow_running_model_or_full_check_warms_quint_beforehand() -> None:
    checked_jobs: set[tuple[str, str]] = set()
    for workflow_path in sorted(_WORKFLOWS_DIR.glob("*.yml")):
        workflow = _load_workflow(workflow_path)
        for job_name, job in workflow.get("jobs", {}).items():
            raw_steps = job.get("steps")
            if not isinstance(raw_steps, list):
                continue
            steps = cast(list[dict[str, Any]], raw_steps)
            check_indices = [
                i
                for i, step in enumerate(steps)
                if _QUINT_CHECK_CMD_RE.search(str(step.get("run", "")))
            ]
            if not check_indices:
                continue
            checked_jobs.add((workflow_path.name, job_name))
            first_check = check_indices[0]
            prior_steps = steps[:first_check]

            restore_indices = [
                i
                for i, step in enumerate(prior_steps)
                if re.fullmatch(r"actions/cache/restore@[0-9a-f]{40}", str(step.get("uses", "")))
                and step.get("with", {}).get("path") == "~/.quint"
            ]
            warm_indices = [
                i
                for i, step in enumerate(prior_steps)
                if "quint run --backend=rust" in str(step.get("run", ""))
            ]
            save_indices = [
                i
                for i, step in enumerate(prior_steps)
                if re.fullmatch(r"actions/cache/save@[0-9a-f]{40}", str(step.get("uses", "")))
                and step.get("with", {}).get("path") == "~/.quint"
            ]
            assert restore_indices, (
                f"{workflow_path.name}:{job_name} missing ~/.quint cache restore before check"
            )
            assert warm_indices, (
                f"{workflow_path.name}:{job_name} missing Quint Rust warmup before check"
            )
            assert save_indices, (
                f"{workflow_path.name}:{job_name} missing ~/.quint cache save before check"
            )
            assert restore_indices[0] < warm_indices[0] < save_indices[0] < first_check

    assert {
        ("nightly-models.yml", "models"),
        ("release.yml", "release"),
        ("tau-ci.yml", "ci"),
    }.issubset(checked_jobs)
