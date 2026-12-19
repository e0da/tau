# tau

`tau` is an engineering operating system for autonomous coding agents. It is built on a simple bet: you do not make agents reliable by asking them to "be careful" in prompts—you replace prose discipline with mechanical, composable assurance. Every invariant, boundary, and delivery step is encoded as a formal model, schema, classifier, or ratchet so mistakes fail fast and loudly instead of slipping into review.

## What Makes `tau` Different

- **Model before code:** Prove invariants in Quint/Apalache—and prove the model catches seeded defects—before writing runtime code. From there, implementation is driven by executable BDD specs and causal red-green tests so behavior is pinned at deep module boundaries ([Model-to-Ship](docs/guides/model-to-ship.md)).
- **System One decision graphs, not one-shot experts:** Instead of asking one giant prompt to judge everything at once, `tau` runs fast, hardware-accelerated local System One classifiers that each answer a single calibrated question. Their outputs compose through a formally verified 3-valued (`pass | fail | abstain`) algebra ([Decision Graph Model](docs/models/0016-decision-graph.md)), with scope-isolated telemetry and outcome harvesting closing the loop ([TEP-1](docs/teps/1-assurance-by-composition.md)).
- **Architecture and docs as checked code:** Hexagonal boundaries across polyglot workspaces (`py/`, `ex/`, `rs/`, `js/`), canonical vocabulary ([GLOSSARY.md](GLOSSARY.md)), and governed docs are enforced by CUE schemas and CI ratchets ([TEP-4](docs/teps/4-architecture.md), [TEP-7](docs/teps/7-burn-downs-and-verification-structure.md), [TEP-10](docs/teps/10-grammar.md)). Architectural drift is a build error, not a review comment.
- **Composable overlays without coupling (`tau` + overlays):** `tau` is a public base layer that private or domain-specific repositories extend via CUE unification and progressive disclosure. Overlays inherit tau's plumbing and contribute their own config and state, while the base never knows or names its overlays ([TEP-0](docs/teps/0-tau-and-overlays.md), [TEP-2](docs/teps/2-overlays.md)).
- **Fleet-native delivery:** Agents work across machines in isolated worktrees ([Worktrees](docs/guides/worktrees.md)), peel small stacked PRs from spike trunks ([Stacks](docs/guides/stacks.md)), and coordinate over NATS JetStream and file mailboxes ([TEP-346](docs/teps/346-agent-lanes.md), [TEP-9](docs/teps/9-event-router.md)). Every change passes an independent cold two-axis review ([PR Review](docs/guides/pr-review.md)) before a human ever looks at the PR.

## How a Change Ships

```mermaid
flowchart LR
    grill["Grill"] --> model["Quint Model (+ Seeded Defects)"]
    model --> bdd["BDD Spec"]
    bdd --> build["Red-Green Build"]
    build --> graph["Local Classifiers & Decision Graph"]
    graph --> review["Cold Two-Axis Review"]
    review --> pr["Stacked PR"]
```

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

Regenerate `docs/INDEX.md`, `GLOSSARY.md`, and the generated reference sections below:

```sh
mise run docs:generate
```

## Reference

- [AGENTS.md](AGENTS.md) — Repo invariants, commands, and progressive-disclosure entrypoints
- [GLOSSARY.md](GLOSSARY.md) — Canonical vocabulary across all workspaces (generated)
- [docs/INDEX.md](docs/INDEX.md) — Full governed documentation index (generated)
- [docs/adrs/](docs/adrs/) — Architecture Decision Records

<details>
<summary>CLI Surface (generated from the live <code>tau</code> CLI parser)</summary>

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

</details>

<details>
<summary>Governed Documentation Links (generated from front matter)</summary>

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
- [Overlays](docs/teps/2-overlays.md) (`tep-2`)
- [Vocabulary](docs/teps/3-vocabulary.md) (`tep-3`)
- [Architecture Model](docs/teps/4-architecture.md) (`tep-4`)
- [Miss Routing and Repair](docs/teps/5-miss-routing.md) (`tep-5`)
- [Burn-Downs and Derived Verification Structure](docs/teps/7-burn-downs-and-verification-structure.md) (`tep-7`)
- [Hosts as Desired State](docs/teps/8-hosts-as-desired-state.md) (`tep-8`)
- [Reactive Event Router and Job Runners](docs/teps/9-event-router.md) (`tep-9`)
- [The Grammar](docs/teps/10-grammar.md) (`tep-10`)
- [The TEP Process](docs/teps/11-tep-process.md) (`tep-11`)
- [Agent Lanes and Their Lifecycle](docs/teps/346-agent-lanes.md) (`tep-346`)
<!-- END GENERATED: docs-links -->

</details>
