---
id: tep-0346
kind: tep
status: accepted
check: "py/tests/test_lane_bdd.py"
title: Agent Lanes and Their Lifecycle
applies_to: repo
depends_on:
  - tep-0000
  - tep-0002
  - tep-0003
  - tep-0004
  - tep-0010
occurrences:
  - date: 2026-12-10
    ref: "#336"
    note: "On one day: agents were started in a person's own checkout instead of an agent clone; a session was killed by a harness's folder-trust prompt and nobody noticed; 87 local branches held unpushed work that no agent owned. Each was found by hand."
glossary:
  - term: Lane
    definition: "One agent on one task: its harness, its clone and worktrees, its terminal pane, its task, its pull requests, and what it is waiting on. A lane is the unit that is provisioned, observed, controlled, recycled and retired."
  - term: Lane state
    definition: "One of provisioned (resources exist, no agent running), active (working), waiting (blocked on a named thing: a review, a merge, a person), idle (running with no task and nothing to wait on) and retired (resources released, handoff written)."
  - term: Reconciliation
    definition: "Comparing the desired lanes with what actually exists (panes, clones, worktrees, branches and pull requests), reporting each difference as drift, and changing nothing unless asked to with `--apply`."
  - term: Lane resource
    definition: "Anything a lane owns that outlives a command: a clone, a worktree, a branch, a pane, a pull request, and overlay-registered kinds such as a database clone or a browser profile. Every resource has exactly one owning lane or is reported as orphaned."
---

# TEP-0346: Agent Lanes and Their Lifecycle

## Summary

A lane is one agent on one task, with everything it owns. tau models lanes as data, reconciles the desired lanes against what actually exists, and reports drift. The verbs are `provision`, `observe`, `control`, `recycle`, `retire` and `tidy`. Every verb is a dry run unless given `--apply`. Ports cover the terminal, git, the forge and each harness. An overlay registers its own resource kinds. Work-in-progress caps and flow metrics live here too, because they are facts about lanes. This TEP absorbs #336 (`tau tidy`).

## Motivation

Running many agents in parallel is now routine, and their resources are managed by hand. On a single day that produced three misses, each found by a person reading terminals:

1. Agents were started in a person's own checkout, where their commits mixed with the person's work.
2. A harness's folder-trust prompt killed a session at startup. Its pane looked alive, and its task sat untouched.
3. 87 local branches held unpushed commits that no agent owned. Some were live work and some were leftovers, and telling them apart took an audit.

Each is a difference between what should exist and what does. Infrastructure tools solved this shape long ago: declare desired state, observe actual state, report the difference, and act only when asked (Kubernetes controllers, Terraform plan and apply, Ansible check mode; TEP-0008 takes the same shape for hosts).

Agent capacity beyond review capacity becomes inventory: stale pull requests, rebase churn and reloaded context. Published telemetry shows merged-PR counts rising with AI use while review time rises faster, and the one randomized trial found experienced developers slower while believing they were faster. So the system must cap work in progress at the review step and measure from git and the forge, not from self-reports.

## Requirements

- **REQ-1.** Every lane resource has exactly one owning lane, or it is reported as orphaned. An orphan with unpushed commits is never deleted; it is reported with its unpushed commit count.
- **REQ-2.** Every verb that changes anything is a dry run by default and prints the plan. `--apply` performs exactly the printed plan.
- **REQ-3.** No verb touches a path outside the configured agent root. A lane provisioned inside a person's checkout is refused at provision and reported as drift if found.
- **REQ-4.** A lane whose harness is stuck at startup (a trust prompt, a login, a crash) is reported within one observation cycle as `stuck`, with the screen text that shows why.
- **REQ-5.** Retiring a lane writes its handoff first and releases its resources second. A lane with open pull requests or unpushed work is not retired without naming who takes them over.
- **REQ-6.** An overlay adds resource kinds and their sweeps through registration (TEP-0002, TEP-0010 D5), with no change to tau.
- **REQ-7.** Work in progress is capped where review is the constraint: pull requests awaiting human review. A lane that would exceed the cap is steered to work that adds no review load.
- **REQ-8.** Flow metrics come from git and the forge only: throughput, review latency, queue depth, rework, abandonment and pull request size.

## Where lanes sit

Lanes are one part of a larger system, the operation: **Work** (the items to do), **Lanes**, **Resources**, **Control**, **Review**, **Knowledge** and **Observation**. The repo chain (TEP-0002), the harnesses (TEP-0010 D8), the event stream (TEP-0009) and roles cut across all of them. Coordinator and reviewer roles are lanes too, held to the same model.

This TEP defines the lane and its interface to each part, and leaves each part its own design:

| Part | The lane's interface |
| --- | --- |
| Work | takes one work item, and returns it done, blocked or handed off |
| Resources | claims and releases resources, and records ownership (REQ-1) |
| Control | obeys caps and accepts control verbs (pause, answer a prompt, retire) |
| Review | opens pull requests into the review queue, under the cap |
| Knowledge | leaves a handoff and the misses it found |
| Observation | emits state changes and drift as events, and answers `observe` |

## Model

| Part | TEP-0004 layer | What it is |
| --- | --- | --- |
| Lane, lane state, lane resource | contracts | The data shapes, with a lane id that names its owner's namespace (TEP-0010 scoped ids). |
| Desired lanes | config (TEP-0002) | Which lanes should exist: task, harness, clone root, caps. An overlay contributes its own. |
| Observation | adapters | Ports read actual state: panes, clones, worktrees, branches, pull requests, harness screens. |
| Reconcile | domain | A pure function from desired and observed state to drift and a plan. Replayable from recorded observations. |
| Verbs | app | `lane.provision`, `lane.observe`, `lane.control`, `lane.recycle`, `lane.retire`, `lane.tidy`. |

States move only along these edges: provisioned → active; active ↔ waiting; active → idle; idle → active; any → retired. `recycle` is retire followed by provision with the same task and a fresh context, carrying the handoff forward.

### Drift kinds

| Drift | Example | `--apply` does |
| --- | --- | --- |
| Orphaned resource | a branch no lane owns | clean and pushed: delete; unpushed: report only (REQ-1) |
| Wrong place | a lane's working tree inside a person's checkout | report; never moves it |
| Stuck harness | a pane showing a trust prompt | report with the screen text; `control` can answer a known prompt |
| Finished but held | a worktree whose pull request merged | remove the worktree and local branch |
| Idle lane | running, no task, nothing to wait on | retire, with a handoff |
| Over cap | review queue above the cap | report; steer new work to non-review tasks |

## Ports

- **Terminal:** list panes, read a pane's screen, send input, open and close panes. The first driver is rex.
- **Git:** clones, worktrees, branches, unpushed counts, through tau's existing git port.
- **Forge:** pull requests, stacks, review state, check runs, through the existing forge port.
- **Harness:** start a session with a task, read its state, and recognize startup prompts. One driver each for Claude Code, Codex and Antigravity. They share one contract, and the harness-neutral sources of TEP-0010 D8 give every harness the same rules.
- **Resource registry:** an overlay registers a kind (a database clone, a browser profile), with how to list, own, and release it.

## Caps and metrics

The cap sits on pull requests awaiting human review, because Little's law makes lead time grow with work in progress when throughput is fixed by review. The default starts at what one review session clears and is a policy an overlay may move with a reason (TEP-0002). The maintainer's approved starting settings: a cap of 4 pull requests awaiting the maintainer; cloud sandbox lanes (Codex cloud) for tau only, never with overlay secrets; the pre-reviewer on a model family different from the author's; and a weekly metrics script over `gh` output as the first form of `observe --metrics`. Lanes beyond the cap do tests, research, specs and restacks. A coupled change is one lane, one stack and one worktree; parallelism is across independent stacks.

`lane.observe --metrics` writes the weekly table from git and the forge: throughput by harness and size, ready-to-first-review and ready-to-merge latency, daily queue depth, rework (a second review round, or a revert or fix-forward within 14 days), abandonment, median pull request size, and the pre-review yield (defects a person found that the agent reviewer missed). One limit or rule changes at a time, read against this table.

## Decisions

- **D1** Reconciliation, not scripts. Desired state plus observation plus a pure planner make every verb a dry run by default and make each miss above a drift kind with a test. Rejected: one cleanup script per miss, which is how the misses happened.
- **D2** One TEP for the lifecycle, absorbing #336. `tidy` is `observe` plus the safe subset of `--apply` (orphans that are clean and pushed, finished worktrees, idle panes). Rejected: `tidy` as its own design, which would duplicate ownership and observation.
- **D3** Ownership is recorded, not inferred. A lane records the resources it creates when it creates them. Inference from names or paths runs only once, to adopt resources that existed before this TEP, and everything it can't attribute is reported as orphaned. Rejected: deleting by name pattern, which removed a live branch on 2026-12-10.
- **D4** Lanes store state in the bus KV store, without depending on the event router. Recorded lane ownership and handoffs live in `Bus` KV under `lane.<lane-id>` (atomic CAS updates, shared across hosts, with automatic state-change events). TEP-0009's router can consume those events later, while `observe` polls terminals, git, and the forge directly. Rejected: a local JSON fallback store that duplicates state across hosts, or blocking lanes on the event router.
- **D5** WIP caps belong to lanes. A cap is a fact about the lanes a person can absorb, and the forge port already reads review state. Rejected: a separate flow-management tool.

## Considered

- **Existing agent managers** (multi-session terminal tools and the harnesses' own managers): each manages its own harness's sessions, not clones, branches, pull requests and overlay resources together, and none reconciles against declared lanes. tau's harness port can drive them as backends.
- **Kubernetes-style controllers:** the right shape, at the wrong weight for one machine. The shape is reused (desired, observed, drift, plan); the runtime is a CLI.

## Rollout

1. Contracts and pure reconciler (`tau.contracts.lane`, `tau.domain.lane`) with replay tests covering the three motivating misses and the WIP cap.
2. `lane.observe`, read-only: list lanes, resources, owners, states, orphans and drift, backed by `Bus` KV, multi-host `rex` (`-S <host>`), `GitWorkspace`, and harness screen classifiers, plus a one-time `--adopt` pass.
3. `lane.tidy`: the safe `--apply` subset.
4. `lane.provision` and `lane.retire`, with handoffs in `Bus` KV; then `recycle` and `control`.
5. `lane.observe --metrics` and overlay resource kinds through registration.

## Minimalism test

Cut any part and a requirement fails: without recorded ownership, REQ-1 and the 87-branch case; without dry-run plans, REQ-2; without the harness port, REQ-4 and the trust-prompt case; without the cap, REQ-7. Parallel scheduling, cross-machine lanes and cloud sandboxes stay out until a lane needs them.
