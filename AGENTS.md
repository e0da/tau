# AGENTS.md — tau

`e0da/tau` is a **public** polyglot personal monorepo and the base: overlays may extend or override it, and tau never names them ([ADR-0001](docs/adrs/0001-repo-charter-and-ecosystem.md)).

Start here for overlay resolution and progressive disclosure: [TEP-0: tau + overlays](docs/teps/0-tau-and-overlays.md).

For a PR or stack handoff, start with the [Integrator guide](https://github.com/e0da/tau/issues/494) and the [review routing standard](docs/standards/adversarial-review-and-stack.md#1-four-stage-heterogeneous-review-decision-graph). Follow the routed tier before briefing reviewers. When resuming a lane, recover its current handoff and verify live state using the [agent operations guide](docs/guides/agent-operations.md#starting-or-resuming-a-lane).

## Hard Guardrails

- **Public boundary:** Never commit secrets, unencrypted `.env` files, work IP, or any overlay's names, internals or secrets.
- **Package managers over hand-edits:** Add, remove, or upgrade dependencies using native CLI commands (`mise use`, `uv add`, `cargo add`, `bun add`, `brew bundle`) rather than hand-editing version pins or lockfiles. Keep direct constraints loose; commit lockfiles.
- **Prefer Bun over Node.js:** Use Bun to install and run npm tooling. Use Node.js only when a tool requires it, and document the reason in the owning workspace ([ADR-0002](docs/adrs/0002-runtime-and-toolchain-stack.md)).
- **Hexagonal boundaries:** Keep `domain/` pure (zero framework or raw IO imports, no exception swallowing). Isolate raw IO and `os.environ`/env reads inside `adapters/`. Put transport-agnostic, resource-oriented (`<resource>.<verb>`) actions in `app/`. Keep `entrypoints/` strictly declarative (command→action dispatch, rendering, exit codes; never import `adapters/` directly — see [api-and-entrypoints.md](docs/standards/api-and-entrypoints.md)).
- **No unrequested defense:** Every `try/catch`, fallback, guard, default, or optional parameter must serve a named requirement (spec line, trust boundary, integrity invariant, or observed failure).
- **Load-bearing comments only:** Almost never write inline code comments. Only comment to document a non-obvious invariant, external constraint, or surprising "why" that cannot be expressed through clear names and types—never narrate what the code does or explain why a PR/test exists.
- **No half-measures:** This is a single-user monorepo—refactor all callers in one stack rather than leaving transitional layouts, legacy exceptions, or compatibility shims. Version and compatibility pinning is handled by channels, feature flags, and Homebrew/tag pinning.
- **Model-first & BDD:** Every non-trivial change follows `Model (Quint/invariants) → BDD Spec (Given/When/Then) → Red-Green Build` ([model-to-ship.md](docs/guides/model-to-ship.md)).
- **Causal testing:** Observe the failing test before fixing (`red-green`), or pin legacy behavior and verify breakage (`green-red-green`). Test behavior at deep module boundaries, not private helpers.
- **Issue-backed records:** File new TEPs, ADRs, initiatives, projects, concerns, misses, and retro proposals as canonical GitHub issues in the owning repo via `tau issue create owner/repo --kind <kind> --title "..." --body-file <file>` — never as new files in `docs/teps/` or `docs/adrs/` ([git-and-github.md](docs/guides/git-and-github.md#issue-filing)). Use PRs for code, rules, schemas, specs, and tests.
- **Worktree & stack-first delivery:** Never edit canonical `~/src/tau` on `main` as an agent. Create an isolated worktree off `~/src/agents/tau` via `wt` ([worktrees.md](docs/guides/worktrees.md)), plan a `gh stack` (≤200–300 logic lines per branch) before writing code ([git-and-github.md](docs/guides/git-and-github.md)), and follow [model-to-ship.md](docs/guides/model-to-ship.md) through independent review ([pr-review.md](docs/guides/pr-review.md)) so the maintainer can set auto-merge on the merge point.
- **User story first on issues and PRs:** Every issue and PR opens with a user story in plain sentence-case boilerplate with bold slot contents (`As a **<role>**, I can **<capability>**, so that **<benefit>**.` — no ALL CAPS, no bold/italic on the boilerplate; per Connextra/Mike Cohn on the three-part template, NN/g on scanning and bolding meaningful keywords, and PlainLanguage.gov/ISO 24495-1 against all caps for readability and screen readers), unless a repository template or explicit repo rule forbids it.

## Stacks

A **stack** is a chain of dependent **stacked PRs** off **trunk** (foundations **downstack**, dependents **upstack**). A **spike** holds the whole feature end to end; **peel** ready pieces into stacked PRs, then **rebase the spike** so peeled commits **drop out**. A **shippable** PR leaves trunk working; the **merge point** is the highest stacked PR whose downstack is reviewed, green, QA'd and shippable.

- **Never restack or push after a merge below:** the stack service (GitHub native stacks) rebases and retargets upstack PRs automatically. Sync your local copy only.
- **Stack hygiene:** Every PR is standalone (`base=<default>`) or a real `gh stack` (verified with `gh stack view`); never merge a branch into a branch. Rebasing is normal and desirable.
- **Spike-trunk peel:** Follow [docs/guides/stacks.md](docs/guides/stacks.md) or run `tau git peel {new,fix,sync,status}` (`git peel`).
- **Only the maintainer sets auto-merge**, and only on the merge point. Agents never merge or set auto-merge.
- **Order urgent, small, risky work downstack**, so it can merge first.
- **Builders commit; the integrator pushes.**
- **Commit review fixes separately.** Preserve the original revision and each fix so we can trace regressions.
- Full guide (Coordinator and Integrator sections): [e0da/tau#494](https://github.com/e0da/tau/issues/494).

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
11. **An overlay knows only what is beneath it.** An overlay may extend or override; the base never names it, so any overlay can plug in or be removed.

## Design & Placement

- **Model ideal first:** Design the ideal before weighing cost, and don't hedge toward the cheaper version (ADR-0001 rule 2, *Ideal → Correct → Adequate → Balanced*).
- **A move is a redesign:** Moving code, docs or config (between modules, repos or overlays) is *Redesign from First Principles* ([engineering-principles.md](docs/principles/engineering-principles.md)): derive the ideal naming, design, organization and CLI integration first. Current behavior and tests are requirements, not a template; never cut and paste.
- **Derive names and places:** Before naming, creating or moving anything, run the vocabulary derivation ([TEP-3](docs/teps/3-vocabulary.md), [GLOSSARY.md](GLOSSARY.md)) and place it in the architecture registry ([TEP-4](docs/teps/4-architecture.md)). No name is sacred: prefer industry-standard terms and least surprise, and rename freely when a better one exists.
- **As close to the base as possible:** Put each piece in the least specific repo that can hold it: tau, the base, when it can, so it reaches every overlay. Software is rarely specific to one use; its config and state are. Keep config and state apart from the software, and move only them into a more specific overlay ([TEP-2](docs/teps/2-overlays.md)).
- **Overlays reuse tau's plumbing:** An overlay runs tau's reusable CI and tooling and contributes config; it never copies or reimplements them.
- **Thin harness:** Keep agent-harness customization and state thin. The repo carries the knowledge, so a harness can be swapped without porting config.
- **Audit as you build:** Check design and architecture against these rules while working, and fix a finding when it is found rather than deferring it.
- **Route a miss toward the base:** Fix a miss where the fix has the most reach: the least specific repo whose code can hold its check, not the most specific one where it was noticed.
- **Docs carry no amendment history:** git keeps a doc's history. The exception is a historical record (a retro, an ADR) changed after the fact: note the rewrite or redaction, or annotate it instead of editing.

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
- Architectural decisions & proposals: new ADRs/TEPs are GitHub issues ([git-and-github.md](docs/guides/git-and-github.md#issue-filing)); legacy file-backed records live in [docs/adrs/](docs/adrs/) and [docs/teps/](docs/teps/) during the transition.
- Model-to-ship spine: [docs/guides/model-to-ship.md](docs/guides/model-to-ship.md)
- Git & GitHub workflow: [docs/guides/git-and-github.md](docs/guides/git-and-github.md)
- Stacked PRs & spike-and-peel guide: [e0da/tau#494](https://github.com/e0da/tau/issues/494)
- AI PR review standard: [docs/guides/pr-review.md](docs/guides/pr-review.md)
- Agent worktrees (`wt`): [docs/guides/worktrees.md](docs/guides/worktrees.md)
- Running a team of agents: [docs/guides/agent-operations.md](docs/guides/agent-operations.md)

## Engineering Principles

- Cite which principles shaped non-trivial decisions (*Holistic Target Design, Small Stacked Diffs*, *Never Not Building the Machine*, *Decentered Multi-Modality Compute*, *Maintainable Human Governance*, *Nothing Is Sacred*, *Foundational Thinking*, *Subtract Before You Add*, *Prove It Works*, *Test Behavior Not Implementation*).
- Prefer external evidence (running a fast test or tool) over prolonged speculation.
- Every bug or agent miss becomes a durable gate (type/schema → lint/boundary → test → doc rule) via corrective action.
