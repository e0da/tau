# AGENTS.md — tau

`e0da/tau` is a **public** polyglot personal monorepo. Its private counterpart is `e0da/theta` (a thin overlay, kept private); personal config and data live in `e0da/psi`.

## Hard Guardrails

- **Public boundary:** Never commit secrets, unencrypted `.env` files, work IP, or references to private `theta`, `psi`, or `ops` internals.
- **Package managers over hand-edits:** Add, remove, or upgrade dependencies using native CLI commands (`mise use`, `uv add`, `cargo add`, `bun add`, `brew bundle`) rather than hand-editing version pins or lockfiles. Keep direct constraints loose; commit lockfiles.
- **Hexagonal boundaries:** Keep `domain/` pure (zero framework or raw IO imports, no exception swallowing). Isolate raw IO and `os.environ`/env reads inside `adapters/`. Put transport-agnostic, resource-oriented (`<resource>.<verb>`) actions in `app/`. Keep `entrypoints/` strictly declarative (command→action dispatch, rendering, exit codes; never import `adapters/` directly — see [api-and-entrypoints.md](docs/standards/api-and-entrypoints.md)).
- **No unrequested defense:** Every `try/catch`, fallback, guard, default, or optional parameter must serve a named requirement (spec line, trust boundary, integrity invariant, or observed failure).
- **Load-bearing comments only:** Almost never write inline code comments. Only comment to document a non-obvious invariant, external constraint, or surprising "why" that cannot be expressed through clear names and types—never narrate what the code does or explain why a PR/test exists.
- **No half-measures:** This is a single-user monorepo—refactor all callers in one stack rather than leaving transitional layouts, legacy exceptions, or compatibility shims. Version and compatibility pinning is handled by channels, feature flags, and Homebrew/tag pinning.
- **Model-first & BDD:** Every non-trivial change follows `Model (Z3/invariants) → BDD Spec (Given/When/Then) → Red-Green Build` ([model-to-ship.md](docs/workflows/model-to-ship.md)).
- **Causal testing:** Observe the failing test before fixing (`red-green`), or pin legacy behavior and verify breakage (`green-red-green`). Test behavior at deep module boundaries, not private helpers.
- **Worktree & stack-first delivery:** Never edit canonical `~/src/tau` on `main` as an agent. Create an isolated worktree off `~/src/agents/tau` via `wt` ([worktrees.md](docs/workflows/worktrees.md)), plan a `gh stack` (≤200–300 logic lines/layer) before writing code ([git-and-github.md](docs/workflows/git-and-github.md)), and follow [model-to-ship.md](docs/workflows/model-to-ship.md) through independent review ([pr-review.md](docs/workflows/pr-review.md)) and `mise run pr:merge`.

## Commands (`mise` frontend)

- Verify repo checks: `mise run check`
- Format active workspaces: `mise run fmt`
- Lint active workspaces: `mise run lint`
- Run tests: `mise run test`

Scope verification to the task: run fast local/affected checks while iterating, and reserve full-suite or mutation checks for PR/final verification.

## Layout & Progressive Disclosure

- Flat, runtime-native workspaces (`py/`, `ex/`, `rs/`, `js/`): e.g., `py/tau/{domain,contracts,adapters,app,entrypoints}/` + `py/tests/`. Do **not** create `packages/<project>/` folders — programs are thin `entrypoints/` files exposed in `[project.scripts]` and emitted as Homebrew formulas (`tau` is the monolithic repo/platform CLI; standalone tools like `chatgpt-export` are top-level binaries).
- Load nested `<ws>/AGENTS.md` automatically when working inside a workspace.
- Canonical vocabulary: [GLOSSARY.md](GLOSSARY.md)
- Canonical formats & standalone templates: [docs/standards/formats.md](docs/standards/formats.md)
- Resource-oriented APIs & declarative entrypoints: [docs/standards/api-and-entrypoints.md](docs/standards/api-and-entrypoints.md)
- Architectural decisions: [docs/adrs/](docs/adrs/)
- Model-to-ship spine: [docs/workflows/model-to-ship.md](docs/workflows/model-to-ship.md)
- Git & GitHub workflow: [docs/workflows/git-and-github.md](docs/workflows/git-and-github.md)
- AI PR review standard: [docs/workflows/pr-review.md](docs/workflows/pr-review.md)
- Agent worktrees (`wt`): [docs/workflows/worktrees.md](docs/workflows/worktrees.md)

## Engineering Principles

- Cite which principles shaped non-trivial decisions (*Laziness Protocol*, *Foundational Thinking*, *Subtract Before You Add*, *Prove It Works*, *Test Behavior Not Implementation*).
- Prefer external evidence (running a fast test or tool) over prolonged speculation.
- Every bug or agent miss becomes a durable gate (type/schema → lint/boundary → test → doc rule) via corrective action.
