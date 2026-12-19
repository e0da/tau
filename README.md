# tau

`e0da/tau` is a public polyglot monorepo and base layer for CLIs, TUIs, utilities, services, and ML software.

- **Public software:** `e0da/tau` → distributed via `e0da/homebrew-tap`
- **Overlays:** public or private repositories may extend or override `tau`, the base; `tau` never names them ([TEP-0](docs/teps/0-tau-and-overlays.md))
- **Reusable GitHub Actions:** `e0da/actions`

## Core Concepts

- **Hexagonal architecture & flat workspaces:** Runtime-native workspaces (`py/`, `ex/`, `rs/`, `js/`) with strict boundaries—pure `domain/`, isolated `adapters/`, resource-oriented `app/` (`<resource>.<verb>`), and declarative `entrypoints/`—enforced by static analysis and the architecture grammar ([TEP-4](docs/teps/4-architecture.md)).
- **Governed documentation & TEP corpus:** ADRs, formal models (Z3/Quint), BDD specs, standards, guides, and TEPs carry CUE-validated front matter and a checked causal dependency graph (`docs/INDEX.md` and `GLOSSARY.md` are generated).
- **Local System One classification & decision graphs:** Declarative, parallel classifier ladders and composable decision graphs power fast local PR self-review and assurance gates ([TEP-1](docs/teps/1-assurance-by-composition.md)).
- **Stacked PRs & model-to-ship delivery:** Worktree isolation, spike-trunk peeling (`tau git peel`), guarded PR operations (`tau pr`), and a `Model → BDD Spec → Red-Green Build` spine ([Model-to-Ship](docs/guides/model-to-ship.md)).
- **Fleet, bus & desired state:** Cross-machine NATS JetStream event bus (`tau bus`), file-backed agent mailboxes (`tau mail`), declarative host management (`tau host`), and an Elixir live dashboard (`ex/`).

## Quick Start

All devX, CI, and ops tasks run through [`mise`](https://mise.jdx.dev/):

```sh
mise install
mise run check
```

Verify the `tau` CLI and governed docs locally:

```sh doctest
uv --directory py run tau --version
uv --directory py run tau --help
uv --directory py run tau docs check
```

Regenerate `docs/INDEX.md`, `GLOSSARY.md`, and the generated sections of this `README.md`:

```sh
mise run docs:generate
```

## CLI Surface

Generated directly from the live `tau` CLI parser (`mise run docs:generate`):

<!-- BEGIN GENERATED: cli-commands -->
| Command | Purpose |
| :--- | :--- |
| `tau architecture` | Judge a checkout against the grammar (TEP-10) |
| `tau bus` | Publish, subscribe and track state across machines |
| `tau ci` | Run CI, and read or post its results |
| `tau classify` | Declarative classification (#507) |
| `tau deck` | Inspect, validate, add, and answer deck cards |
| `tau docs` | Validate governed docs or render generated ones |
| `tau gate` | Assurance gates (TEP-1) |
| `tau git` | Git workflow commands (e.g. spike-trunk peel) |
| `tau harness-hook` | Bridge an agent harness hook event to lefthook |
| `tau host` | Plan, apply, and check host desired state |
| `tau issue` | File GitHub issues |
| `tau lane` | Agent lanes and reconciliation (TEP-346) |
| `tau mail` | Message other agents through a file mailbox |
| `tau maturity` | Check and report component maturity |
| `tau overlay` | Generate the chain's user-level files |
| `tau pr` | Guarded pull request operations |
| `tau release` | Plan SemVer releases and changelog rollups |
| `tau repo` | Operate on this repository |
| `tau spine` | Model-to-ship spine substance checks (#584) |
| `tau usage` | Read and project local plan utilization |
<!-- END GENERATED: cli-commands -->

## Documentation

- [AGENTS.md](AGENTS.md) — Repo invariants, commands, and progressive-disclosure entrypoints
- [GLOSSARY.md](GLOSSARY.md) — Canonical vocabulary across all workspaces (generated)
- [docs/INDEX.md](docs/INDEX.md) — Full governed documentation index (generated)
- [docs/adrs/](docs/adrs/) — Architecture Decision Records

<!-- BEGIN GENERATED: docs-links -->
### Guides

- [Running a Team of Agents](docs/guides/agent-operations.md) (`guide-agent-operations`)
- [Git, Conventional Commits, Stacked PRs, and GitHub Hygiene](docs/guides/git-and-github.md) (`guide-git-and-github`)
- [Model-to-Ship Delivery Spine](docs/guides/model-to-ship.md) (`guide-model-to-ship`)
- [AI-Driven Pull Request Review Standard](docs/guides/pr-review.md) (`guide-pr-review`)
- [Releases, Homebrew Distribution, Rollback, and Deprecation Lifecycle](docs/guides/releases-and-deprecation.md) (`guide-releases-and-deprecation`)
- [Spike-Trunk Peel Procedure and Stack Hygiene](docs/guides/stacks.md) (`guide-stacks`)
- [Agent Worktree Isolation and Worktrunk Lifecycle](docs/guides/worktrees.md) (`guide-worktrees`)

### Standards

- [Resource-Oriented APIs and Declarative Entrypoints](docs/standards/api-and-entrypoints.md) (`standard-api-and-entrypoints`)
- [Defensive Code Standard and Anti-Patterns](docs/standards/defensive-code.md) (`standard-defensive-code`)
- [Canonical Formats and Schema Pipeline](docs/standards/formats.md) (`standard-formats`)
- [Testing, Static Analysis, Linter Litmus Test, and Cross-Runtime Parity](docs/standards/testing-and-ci.md) (`standard-testing-and-ci`)

### TEPs

- [tau + overlays](docs/teps/0-tau-and-overlays.md) (`tep-0`)
- [Assurance by Composition](docs/teps/1-assurance-by-composition.md) (`tep-1`)
- [The Grammar](docs/teps/10-grammar.md) (`tep-10`)
- [The TEP Process](docs/teps/11-tep-process.md) (`tep-11`)
- [Overlays](docs/teps/2-overlays.md) (`tep-2`)
- [Vocabulary](docs/teps/3-vocabulary.md) (`tep-3`)
- [Agent Lanes and Their Lifecycle](docs/teps/346-agent-lanes.md) (`tep-346`)
- [Architecture Model](docs/teps/4-architecture.md) (`tep-4`)
- [Miss Routing and Repair](docs/teps/5-miss-routing.md) (`tep-5`)
- [Burn-Downs and Derived Verification Structure](docs/teps/7-burn-downs-and-verification-structure.md) (`tep-7`)
- [Hosts as Desired State](docs/teps/8-hosts-as-desired-state.md) (`tep-8`)
- [Reactive Event Router and Job Runners](docs/teps/9-event-router.md) (`tep-9`)
<!-- END GENERATED: docs-links -->
