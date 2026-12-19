---
id: spec-ci-run
kind: spec
status: active
title: Unified CI Runner Specification
applies_to: py
depends_on:
  - tep-2
  - tep-4
  - model-0004-config-precedence
evidence:
  - docs/specs/ci-run.feature
---

# Spec: Unified CI Runner (`tau ci run`)

`tau ci run` is the single CI entry point invoked by `.github/workflows/tau-ci.yml` for both `tau` and every consumer overlay. It detects the enclosing repository kind, validates that an overlay declares a non-empty `[tasks.check]` task in `mise.toml`, and executes the ordered stage plan, short-circuiting on the first failure.

## Precedent

| Part | Existing File | Symbol(s) |
| --- | --- | --- |
| Stage plan domain | `py/tau/domain/ci_plan.py` | `RepoKind`, `Stage`, `plan` |
| CI run application orchestration | `py/tau/app/ci/__init__.py` | `run`, `_kind`, `NOT_FOUND_EXIT` |
| Subprocess stage runner adapter | `py/tau/adapters/ci_stage.py` | `run_stage` |
| Overlay discovery adapter | `py/tau/adapters/overlay_fs.py` | `FsOverlay.find` |
| Single reusable CI workflow | `.github/workflows/tau-ci.yml` | `tau-ci.yml` (`workflow_call` → `tau ci run`) |
| Unit & workflow alignment tests | `py/tests/test_ci_run.py`, `py/tests/test_tau_ci_workflow.py` | `test_ci_run.py`, `test_tau_ci_workflow.py` |

## Stage Ordering

`plan(kind: RepoKind) -> tuple[Stage, ...]` returns the immutable, ordered stages for each repository kind:

1. **`RepoKind.TAU`**:
   - `Stage("repo checks", ("mise", "run", "check"))`
2. **`RepoKind.OVERLAY`**:
   - `Stage("lockfile is current", ("uv", "lock", "--check"))`
   - `Stage("config contribution merges", ("tau", "overlay", "sync", "--validate"))`
   - `Stage("repo checks", ("mise", "run", "check"))`

`run()` executes each stage in order and short-circuits immediately on the first non-zero exit code, returning that stage's exit code without invoking subsequent stages.

## Pure Domain Contract: `mise.toml` Check-Task Validation

An overlay must never pass CI by running zero repo checks. Before executing any overlay stage, `tau ci run` reads the overlay's `mise.toml` (at the overlay root) and validates it through a pure domain function in `py/tau/domain/ci_plan.py`:

- **`CheckTaskError(ValueError)`**: Domain exception raised with an actionable diagnostic message explaining what is missing or empty and how to fix it.
- **`validate_check_task(mise_config: Mapping[str, object] | None) -> None`**:
  - When `mise_config is None` (no `mise.toml` at the overlay root): raises `CheckTaskError` stating that `mise.toml` is missing and must define a non-empty `[tasks.check]`.
  - When `tasks.check` is absent or not a mapping: raises `CheckTaskError` stating that `[tasks.check]` is missing from `mise.toml`.
  - When `tasks.check` has neither a non-empty `run` nor a non-empty `depends`: raises `CheckTaskError` stating that `[tasks.check]` must define a non-empty `run` or `depends`.
  - Accepted non-empty forms for `[tasks.check]`:
    - `run` is a non-empty string (after stripping whitespace), e.g. `run = "pytest"`.
    - `run` is a non-empty list containing at least one non-empty string, e.g. `run = ["ruff check", "pytest"]`.
    - `depends` is a non-empty list containing at least one non-empty string, e.g. `depends = ["lint", "test"]`.

`validate_check_task` performs zero I/O; file existence and TOML parsing stay in the adapter/app boundary.

## Exit Codes

| Code | Constant | Meaning |
| --- | --- | --- |
| `0` | — | All stages in the plan succeeded. |
| `2` | `INVALID_CHECK_TASK_EXIT` | Overlay is missing `mise.toml`, omits `[tasks.check]`, or defines an empty `[tasks.check]` (neither `run` nor `depends` non-empty). Distinct from `NOT_FOUND_EXIT` (`5`), `CONFLICT_EXIT` (`4`), and `AUTH_REQUIRED_EXIT` (`6`). |
| `5` | `NOT_FOUND_EXIT` | Working directory is outside `tau` and any overlay. |
| `<stage>` | — | Non-zero exit code returned by the first failing stage. |

## Drift & Alignment Defenses

1. `.github/workflows/tau-ci.yml` MUST invoke `tau ci run` as the single CI entrypoint.
2. Both `plan(RepoKind.TAU)` and `plan(RepoKind.OVERLAY)` MUST include `("mise", "run", "check")`.

## Executable BDD Specification

Executable Gherkin scenarios live in [ci-run.feature](ci-run.feature).
