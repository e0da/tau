---
id: workflow-worktrees
kind: workflow
status: active
title: Agent Worktree Isolation and Worktrunk Lifecycle
applies_to: repo
depends_on:
  - adr-0001
  - workflow-git-and-github
---

# Agent Worktree Isolation & Worktrunk (`wt`)

Keep the human's canonical checkout clean while allowing multiple agents to work in parallel without interfering with each other.

## Two-Clone Topology

| Path | Owner | Role |
| :--- | :--- | :--- |
| `~/src/tau` | Human (canonical) | Personal editing, VS Code, and direct inspection. Agents do **not** create worktrees here. |
| `~/src/agents/tau` | Shared agent base | Clean clone tracking `origin/main` (`git@github.com:e0da/tau.git`). All agent worktrees branch off this clone via `wt`. |

## Worktrunk (`wt`) Lifecycle

1. **Create an isolated worktree:**
   ```sh
   wt -C ~/src/agents/tau switch --create <branch>
   ```
   `.config/wt.toml` automatically runs `mise trust`, `mise run setup` (`lefthook install`), and `uv --directory py sync --frozen`.
2. **Work & submit via `gh stack`:** Commit and submit PRs from inside the worktree as normal (`gh stack` shares the clone's catalog cleanly across worktrees).
3. **Teardown after merge:** Remove merged worktrees immediately so stale checkouts do not accumulate:
   ```sh
   wt -C ~/src/agents/tau remove <branch>
   ```

## Agent CLI Workspace Integration (`agy`)

When running `agy` from `~/src/tau`, include `~/src/agents` in the active workspace so every `~/src/agents/tau.*` worktree is writable without repeated per-worktree access prompts:

- **At startup:** `agy --add-dir ~/src/agents`
- **In-session:** `/add-dir ~/src/agents`
