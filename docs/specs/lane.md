---
id: spec-lane
kind: spec
status: active
title: Agent Lanes and Reconciliation Specification
applies_to: py
depends_on:
  - tep-0346
  - tep-0004
  - model-0008-waits
evidence:
  - docs/specs/lane.feature
---

# Spec: Agent Lanes

`tau lane` models each agent working on a task as a **lane**, reconciles desired and recorded lanes against observed reality (terminal panes, git clones/worktrees/branches, forge pull requests, harness screens, and overlay-registered resources), reports drift, and executes plans only when given `--apply`.

## Architecture

| Layer | Module(s) | Responsibility |
| --- | --- | --- |
| Contracts | `tau.contracts.lane` | Immutable data shapes: `LaneState`, `LaneSpec`, `LaneRecord`, `Handoff`, `ResourceRef`, `ObservedWorld`, `Drift`, `PlanAction`, `ReconcileResult`, `WipPolicy`. |
| Contracts (Ports) | `tau.contracts.terminal` (`TerminalHost`), `tau.contracts.git` (`GitWorkspace`), `tau.contracts.harness` (`Harness`), `tau.contracts.lane_store` (`LaneStore`), `tau.contracts.resource_registry` (`ResourceProvider`) | Port protocols for terminal panes (fleet-wide via `host`), git workspaces confined to `agent_root`, harness launch/classification, `Bus` KV lane persistence, and overlay resource providers. |
| Domain | `tau.domain.lane` | Pure reconciliation, state-transition validation, tidy/retire planning, and WIP-cap evaluation. Zero I/O; replayable from recorded observations. |
| App | `tau.app.lane` | Use-case orchestration for `observe`, `tidy`, `provision`, `retire`, `recycle`, `control`, and `observe --metrics`. |

## State Machine

Legal transitions:

- `provisioned` → `active`, `retired`
- `active` → `waiting`, `idle`, `retired`
- `waiting` → `active`, `retired`
- `idle` → `active`, `retired`
- `retired` → (terminal; no outgoing transitions)

`stuck` is an observed drift condition (`DriftKind.STUCK_HARNESS`), not a desired state. `recycle` is `retire` (writing a handoff) followed by `provision` for the same task with a fresh pane.

## Reconciliation & Safety Invariants

1. **Recorded ownership (REQ-1):** Every observed resource (`pane`, `worktree`, `branch`, `pr`, or overlay-registered kind) belongs to at most one non-retired `LaneRecord`. Any unowned resource is reported as `DriftKind.ORPHANED_RESOURCE`. An orphan with `unpushed_count > 0` or a dirty working tree is **never** included in `plan_tidy`; it is reported with its unpushed count and dirty status.
2. **Dry-run by default (REQ-2):** Reconciliation and planning produce an explicit `tuple[PlanAction, ...]`. Mutating verbs print the plan and execute it only with `--apply`.
3. **Agent root confinement (REQ-3):** Any lane or worktree whose path lies outside the configured `agent_root` (default `~/src/agents`) is reported as `DriftKind.WRONG_PLACE` and is never moved or deleted by `plan_tidy`.
4. **Stuck harness detection (REQ-4):** A lane whose pane's classified screen is `stuck` (trust prompt, login, crash) is reported as `DriftKind.STUCK_HARNESS` with the captured screen snippet and prompt kind.
5. **Handoff-first retirement (REQ-5):** `plan_retire` writes the `Handoff` record to `Bus` KV (`lane.<lane-id>`) **before** releasing any resource. If the lane owns open pull requests or unpushed commits, `plan_retire` refuses unless `hand_off_to` is provided.
6. **Finished but held:** A non-retired lane whose pull request is merged is reported as `DriftKind.FINISHED_BUT_HELD`; `plan_tidy` schedules removal of its clean worktree and local branch.
7. **Idle lane:** A lane in `idle` state with no task and nothing to wait on is reported as `DriftKind.IDLE_LANE`; `plan_tidy` schedules retirement with a handoff.
8. **WIP cap (REQ-7):** `evaluate_wip_cap` counts open pull requests awaiting human review against `WipPolicy.max_awaiting_review` (default `4`). When the count meets or exceeds the cap, reconciliation reports `DriftKind.OVER_CAP` so new lanes are steered to non-review work.
