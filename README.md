# tau

`tau` is a public polyglot personal monorepo and **control plane** where repo-owned guidance, executable checks, formal models, and shared services travel cleanly across computers and agent harnesses.

## Why `tau` Exists

When coding agents can produce diffs faster than humans can read them, the real bottlenecks are **attention, understanding, and trust** — not typing speed. `tau` treats the repository itself as an executable control plane so that:

- **Tools-as-environment beat prose reminders:** Repo invariants, hexagonal module boundaries, canonical vocabulary ([GLOSSARY.md](GLOSSARY.md)), and governed docs are enforced by CUE schemas, import-fencing linters, and burn-down baselines ([TEP-4](docs/teps/4-architecture.md), [TEP-7](docs/teps/7-burn-downs-and-verification-structure.md), [TEP-10](docs/teps/10-grammar.md)) rather than hoping an agent remembers a markdown rule.
- **Model-first and fault-containment proofs:** Non-trivial changes start with a [Quint](docs/models/) / Apalache model (with seeded defects and progress witnesses proving invariants catch real failure modes without deadlocking), followed by a BDD spec and red-green tests ([Model-to-Ship](docs/guides/model-to-ship.md)).
- **Decentered multi-modality compute:** Each step runs on the right compute modality — deterministic checks, formal verifiers, hardware-accelerated local System One classifiers ([OneJev](GLOSSARY.md)) composed through a 3-valued (`pass | fail | abstain`) decision-graph algebra ([Decision Graph Model](docs/models/0016-decision-graph.md)), classical software, and LLM agents — instead of brute-forcing everything with an LLM ([TEP-1](docs/teps/1-assurance-by-composition.md)).
- **Maintainable human governance:** Agents work in isolated git worktrees ([Worktrees](docs/guides/worktrees.md)), peel small stacked PRs from holistic target designs ([Stacks](docs/guides/stacks.md)), coordinate over NATS JetStream and file-backed mailboxes ([TEP-346](docs/teps/346-agent-lanes.md), [TEP-9](docs/teps/9-event-router.md)), and pass independent two-axis review ([PR Review](docs/guides/pr-review.md)) so the maintainer decides architecture and trade-offs on derived evidence rather than raw diffs.
- **Overlays via one-way unification (`tau` + overlays):** Other repositories extend `tau` through CUE unification and progressive disclosure, inheriting its control plane, CI, and tooling while adding their own config and rules. `tau` never names any overlay ([TEP-0](docs/teps/0-tau-and-overlays.md), [TEP-2](docs/teps/2-overlays.md)).

## How a Change Ships

```mermaid
flowchart LR
    grill["Grill"] --> model["Quint Model (+ Seeded Defects)"]
    model --> bdd["BDD Spec"]
    bdd --> build["Red-Green Build"]
    build --> classify["Local Classifiers & Decision Graph"]
    classify --> review["Cold Two-Axis Review"]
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
| `tau assurance` | TEP-12 v0 K_3 assurance verdict explanation |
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
| `tau model` | Whole-system Model Room spine and Reflexion drift (#648) |
| `tau overlay` | Generate the chain's user-level files |
| `tau pr` | Guarded pull request operations |
| `tau release` | Plan SemVer releases and changelog rollups |
| `tau repo` | Operate on this repository |
| `tau rollout` | Staged pull-reconciled fleet rollout (#780) |
| `tau spine` | Model-to-ship spine substance checks (#584) |
| `tau stack` | Stacked PR operations and single-stack guard |
| `tau usage` | Read and project local plan utilization |
<!-- END GENERATED: cli-commands -->

</details>

<details>
<summary>Governed Documentation Links (generated from front matter)</summary>

<!-- BEGIN GENERATED: docs-links -->
### Architecture

- [Governed Joint Cognitive Systems Synthesis (North Star)](docs/architecture/joint-cognitive-systems.md) (`architecture-joint-cognitive-systems`)

### Guides

- [Running a Team of Agents](docs/guides/agent-operations.md) (`guide-agent-operations`)
- [Git, Conventional Commits, Stacked PRs, and GitHub Hygiene](docs/guides/git-and-github.md) (`guide-git-and-github`)
- [Model-to-Ship Delivery Spine](docs/guides/model-to-ship.md) (`guide-model-to-ship`)
- [Plain-Language and Structural Text Hygiene (ISO 24495-1)](docs/guides/plain-language.md) (`guide-plain-language`)
- [AI-Driven Pull Request Review Standard](docs/guides/pr-review.md) (`guide-pr-review`)
- [Releases, Homebrew Distribution, Rollback, and Deprecation Lifecycle](docs/guides/releases-and-deprecation.md) (`guide-releases-and-deprecation`)
- [Spike-Trunk Peel Procedure and Stack Hygiene](docs/guides/stacks.md) (`guide-stacks`)
- [Agent Worktree Isolation and Worktrunk Lifecycle](docs/guides/worktrees.md) (`guide-worktrees`)

### Standards

- [Adversarial Red-Team Review (Axis 3) and Balance-Trunk Peel-Down Stack Model](docs/standards/adversarial-review-and-stack.md) (`standard-adversarial-review-and-stack`)
- [Resource-Oriented APIs and Declarative Entrypoints](docs/standards/api-and-entrypoints.md) (`standard-api-and-entrypoints`)
- [Defensive Code Standard and Anti-Patterns](docs/standards/defensive-code.md) (`standard-defensive-code`)
- [Canonical Formats and Schema Pipeline](docs/standards/formats.md) (`standard-formats`)
- [Quint Modeling Standard and Verification Ladder](docs/standards/modeling.md) (`standard-modeling`)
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
