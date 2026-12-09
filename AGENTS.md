# AGENTS.md — tau

`e0da/tau` is a **public** polyglot personal monorepo and the base layer: overlays may extend or override it, and tau never names them ([ADR-0001](docs/adr/0001-repo-charter-and-ecosystem.md)).

## Hard Guardrails

- **Public boundary:** Never commit secrets, unencrypted `.env` files, work IP, or any overlay's names, internals or secrets.
- **Package managers over hand-edits:** Add, remove, or upgrade dependencies using native CLI commands (`mise use`, `uv add`, `cargo add`, `bun add`, `brew bundle`) rather than hand-editing version pins or lockfiles. Keep direct constraints loose; commit lockfiles.
- **Hexagonal boundaries:** Keep `domain/` pure (zero framework or raw IO imports, no exception swallowing). Isolate raw IO and `os.environ`/env reads inside `adapters/`. Put transport-agnostic, resource-oriented (`<resource>.<verb>`) actions in `app/`. Keep `entrypoints/` strictly declarative (command→action dispatch, rendering, exit codes; never import `adapters/` directly — see [api-and-entrypoints.md](docs/standards/api-and-entrypoints.md)).
- **No unrequested defense:** Every `try/catch`, fallback, guard, default, or optional parameter must serve a named requirement (spec line, trust boundary, integrity invariant, or observed failure).
- **Load-bearing comments only:** Almost never write inline code comments. Only comment to document a non-obvious invariant, external constraint, or surprising "why" that cannot be expressed through clear names and types—never narrate what the code does or explain why a PR/test exists.
- **No half-measures:** This is a single-user monorepo—refactor all callers in one stack rather than leaving transitional layouts, legacy exceptions, or compatibility shims. Version and compatibility pinning is handled by channels, feature flags, and Homebrew/tag pinning.
- **Model-first & BDD:** Every non-trivial change follows `Model (Z3/invariants) → BDD Spec (Given/When/Then) → Red-Green Build` ([model-to-ship.md](docs/workflows/model-to-ship.md)).
- **Causal testing:** Observe the failing test before fixing (`red-green`), or pin legacy behavior and verify breakage (`green-red-green`). Test behavior at deep module boundaries, not private helpers.
- **Worktree & stack-first delivery:** Never edit canonical `~/src/tau` on `main` as an agent. Create an isolated worktree off `~/src/agents/tau` via `wt` ([worktrees.md](docs/workflows/worktrees.md)), plan a `gh stack` (≤200–300 logic lines/layer) before writing code ([git-and-github.md](docs/workflows/git-and-github.md)), and follow [model-to-ship.md](docs/workflows/model-to-ship.md) through independent review ([pr-review.md](docs/workflows/pr-review.md)) and `mise run pr:merge`.

## Zen of Tau

1. **What isn't written doesn't exist.** Your memory and a session's memory don't count.
2. **Fix the problem, not the path around it.** A workaround is a new concept, and it needs a written reason and an owner.
3. **Read the local rules before copying an example.** The nearest example is often the old way.
4. **One obvious way.** A second way spreads, because agents copy what they see.
5. **Never trust your own "done."** Proof comes from outside the agent: a test, a script, or a verifier with no context.
6. **Make a failure loud.** A skipped check is a failure, never a pass.
7. **Spend the human's attention, not the agent's typing.** Optimize for the review.
8. **Every rule carries its reason.** A bare rule gets applied too literally.
9. **Turn each miss into a check.** A lesson written in prose fades; a test keeps it.
10. **Keep the scope narrow.** Bound each task to what it needs.
11. **Layers know only what's beneath them.** An overlay may extend or override; the base never names it, so any overlay can plug in or be removed.

## Commands (`mise` frontend)

- Verify repo checks: `mise run check`
- Format active workspaces: `mise run fmt`
- Lint active workspaces: `mise run lint`
- Run tests: `mise run test`

Scope verification to the task: run fast local/affected checks while iterating, and reserve full-suite or mutation checks for PR/final verification.

## Layout & Progressive Disclosure

- Flat, runtime-native workspaces (`py/`, `ex/`, `rs/`, `js/`, `sh/`): e.g., `py/tau/{domain,contracts,adapters,app,entrypoints}/` + `py/tests/`. Do **not** create `packages/<project>/` folders — programs are thin `entrypoints/` files exposed in `[project.scripts]` and emitted as Homebrew formulas (`tau` is the monolithic repo/platform CLI; standalone tools like `chatgpt-export` are top-level binaries).
- Load nested `<ws>/AGENTS.md` automatically when working inside a workspace.
- Canonical vocabulary: [GLOSSARY.md](GLOSSARY.md)
- Canonical formats & standalone templates: [docs/standards/formats.md](docs/standards/formats.md)
- Resource-oriented APIs & declarative entrypoints: [docs/standards/api-and-entrypoints.md](docs/standards/api-and-entrypoints.md)
- Architectural decisions: [docs/adr/](docs/adr/)
- Model-to-ship spine: [docs/workflows/model-to-ship.md](docs/workflows/model-to-ship.md)
- Git & GitHub workflow: [docs/workflows/git-and-github.md](docs/workflows/git-and-github.md)
- AI PR review standard: [docs/workflows/pr-review.md](docs/workflows/pr-review.md)
- Agent worktrees (`wt`): [docs/workflows/worktrees.md](docs/workflows/worktrees.md)

## Engineering Principles

- Cite which principles shaped non-trivial decisions (*Laziness Protocol*, *Foundational Thinking*, *Subtract Before You Add*, *Prove It Works*, *Test Behavior Not Implementation*).
- Prefer external evidence (running a fast test or tool) over prolonged speculation.
- Every bug or agent miss becomes a durable gate (type/schema → lint/boundary → test → doc rule) via hill-climbing.
