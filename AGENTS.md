# AGENTS.md — tau

`e0da/tau` is a **public** polyglot personal monorepo. Its private counterpart is `e0da/theta` (thin private overlay); personal config and data live in `e0da/psi`.

## Hard Guardrails

- **Public boundary:** Never commit secrets, unencrypted `.env` files, work IP, or references to private `theta`, `psi`, or `ops` internals.
- **Package managers over hand-edits:** Add, remove, or upgrade dependencies using native CLI commands (`mise use`, `uv add`, `cargo add`, `bun add`, `brew bundle`) rather than hand-editing version pins or lockfiles. Keep direct constraints loose; commit lockfiles.
- **Hexagonal boundaries:** Keep `domain/` pure (zero framework or raw IO imports, no exception swallowing). Isolate raw IO and `os.environ`/env reads inside `adapters/`. Put top-level error boundaries and wiring in `entrypoints/`.
- **No unrequested defense:** Every `try/catch`, fallback, guard, default, or optional parameter must serve a named requirement (spec line, trust boundary, integrity invariant, or observed failure).
- **Causal testing:** Observe the failing test before fixing (`red-green`), or pin legacy behavior and verify breakage (`green-red-green`). Test behavior at deep module boundaries, not private helpers.
- **Worktree & stack-first delivery:** Never edit canonical `~/src/tau` on `main` as an agent. Create an isolated worktree off `~/src/agents/tau` via `wt` ([worktrees.md](docs/workflows/worktrees.md)), plan a `gh stack` (≤200–300 logic lines/layer) before writing code ([git-and-github.md](docs/workflows/git-and-github.md)), and follow [model-to-ship.md](docs/workflows/model-to-ship.md) through independent review ([pr-review.md](docs/workflows/pr-review.md)) and `mise run pr:merge`.

## Commands (`mise` frontend)

- Verify repo checks: `mise run check`
- Format active workspaces: `mise run fmt`
- Lint active workspaces: `mise run lint`
- Run tests: `mise run test`

Scope verification to the task: run fast local/affected checks while iterating, and reserve full-suite or mutation checks for PR/final verification.

## Layout & Progressive Disclosure

- Workspaces (2 levels deep max): `py/`, `ex/`, `rs/`, `js/`, `sh/` → `packages/<kebab-name>/` → `domain/`, `contracts/`, `adapters/`, `entrypoints/` (create only layers a package uses).
- Start as a **deep module** inside an existing package. Extract a new package only when hitting one of 4 forces: heavy/isolated deps, independent release/Homebrew artifact, reuse across 2+ packages, or explicit isolation boundary.
- Platform packages use `tau-` prefix (`tau-core`, `tau-gov`); products/tools use plain `kebab-case` names.
- Load nested `<ws>/AGENTS.md` automatically when working inside a workspace.
- Canonical vocabulary: [GLOSSARY.md](GLOSSARY.md)
- Canonical formats & templates: [docs/standards/formats.md](docs/standards/formats.md)
- Architectural decisions: [docs/adr/](docs/adr/)
- Model-to-ship spine: [docs/workflows/model-to-ship.md](docs/workflows/model-to-ship.md)
- Git & GitHub workflow: [docs/workflows/git-and-github.md](docs/workflows/git-and-github.md)
- AI PR review standard: [docs/workflows/pr-review.md](docs/workflows/pr-review.md)
- Agent worktrees (`wt`): [docs/workflows/worktrees.md](docs/workflows/worktrees.md)

## Engineering Principles

- Cite which principles shaped non-trivial decisions (*Laziness Protocol*, *Foundational Thinking*, *Subtract Before You Add*, *Prove It Works*, *Test Behavior Not Implementation*).
- Prefer external evidence (running a fast test or tool) over prolonged speculation.
- Every bug or agent miss becomes a durable gate (type/schema → lint/boundary → test → doc rule) via hill-climbing.
