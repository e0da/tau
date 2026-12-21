---
id: architecture-joint-cognitive-systems
kind: architecture
status: active
title: Governed Joint Cognitive Systems Synthesis (North Star)
applies_to: repo
depends_on:
  - adr-0001
  - adr-0003
  - principle-engineering
  - guide-model-to-ship
  - standard-adversarial-review-and-stack
  - standard-modeling
  - tep-1
  - tep-3
  - tep-5
  - model-0025-durable-resolver
---

# Governed Joint Cognitive Systems Synthesis (North Star)

> **Status & Scope:** This document is a **North Star reference and consultation map** synthesizing how `tau` combines ontology, epistemology, semiotics, phenomenology, pedagogy, and agent execution into one auditable, executable control plane (see `e0da/tau#676`). It is **not** a mandate to materialize every exploratory concept into CUE schemas wholesale; concrete adoption is strictly evidence-gated and governed by the guardrails in [Section 8](#8-reconciled-guardrails-4-lens-architecture-review).

**`tau` is an app platform — the everything app — for agents.** Where humans use apps that abstract, cache, route, and present clean affordances over messy backends, `tau` lets maintainers build typed, bounded, ring-isolated **agent apps** (with overlays as domain-specific `tau` apps):

- **Agent UI / Affordances:** `schemas/system_model*.cue`, bounded `tau model get --slice --budget`, Blind-Spots-First `tau model explain`, and `schemas/vocabulary.cue`.
- **App Runtime (Cache / Route / Compute):** Model `0025` outside-in durable resolver, journaled state, swappable `ComputeStrategy`, and `CapabilityLadder`.
- **OS Sandbox & Telemetry:** Three-principal authority, `schemas/security_model.cue`, Cold Three-Axis Review / Attack Lenses, and the $K_3$ Assurance Control Loop.

`tau` treats a software engineering organization—maintainers, deterministic tools, formal verifiers, calibrated local classifiers, and generative agents—as a **Joint Cognitive System** (Hollnagel & Woods; Hutchins' Distributed Cognition; de Souza's Semiotic Engineering). Rather than accumulating ad-hoc prose and disconnected scripts, every schema, notation, review lens, and workflow in `tau` is engineered so that intent, verification, and operational feedback form a coherent, self-auditing control plane.

## 1. The Six Compartments at a Glance

| Compartment | Foundational Lineage | Concrete Shipped `tau` Primitives | Primary References |
| :--- | :--- | :--- | :--- |
| **Ontology** (what exists & structural spine) | Guarino (OntoClean), Murphy (Reflexion Models) | `schemas/system_model_defs.cue`, `schemas/system_model.cue`, `schemas/policy_algebra.cue`, `schemas/security_model.cue`, `schemas/capability_ladder.cue`, `tau model check` / `drift` / `status` | `adr-0003`, `tep-4` |
| **Epistemology** (how we know & falsification) | Kelly (Goal Structuring Notation), Goodenough & Weinstock (Eliminative Argumentation), Conformal Risk Control | `schemas/assurance.cue`, `#Claim` & `#EvidenceLevel` in `schemas/system_model_defs.cue`, `models/*/*.qnt` + `*_defects.qnt`, `schemas/models.cue`, `tau assurance explain`, `mise run model:check` | `tep-1`, `standard-modeling` |
| **Semiotics & Semantics** (shared language & bounded slices) | de Souza (Semiotic Engineering), SKOS | `schemas/vocabulary.cue`, `GLOSSARY.md`, `schemas/doc-frontmatter.cue`, `docs/INDEX.md`, `tau model get --slice <target> --budget <tokens>`, `py/tau/domain/cue_errors.py`, `mise run docs:check` | `tep-3`, `tep-10`, `standard-formats` |
| **Phenomenology & DevX** (attention, blind spots & cognitive budgets) | Rasmussen (Ecological Interface Design), Green & Petre (Cognitive Dimensions of Notations) | Blind-Spots-First `tau model explain <target>`, `tau model get --trace <target>`, `--budget` token caps, LiveView `/model` & `/journal`, `schemas/design_tokens.cue`, `schemas/ui.cue` | `principle-engineering` |
| **Pedagogy & Ratchets** (progressive disclosure & miss-driven learning) | Sweller (Cognitive Load Theory), Argyris (Double-Loop Learning) | Progressive disclosure (`README.md` → `docs/INDEX.md` → `guide-model-to-ship` → bounded slices), `docs/retros/`, `docs/models/0021-capability-lifecycle.md`, `docs/models/0019-rework-outcome-harvesting.md`, `docs/models/0020-pr-provenance.md`, `tau classify telemetry` | `tep-5`, `guide-model-to-ship` |
| **Agent Optimization** (distributed cognition, cold review & durable compute) | Hutchins (Distributed Cognition), Kleene `K3` logic, Outside-In Signal-Join | Cold Three-Axis Review & Axis 3 Attack Lenses (`py/tau/domain/attack_lenses.py`), Outside-In Durable Resolver (`models/0025_durable_resolver/`, `py/tau/domain/durable_resolver.py`), Swappable Compute Strategies (`py/tau/domain/compute_strategy.py`), Balance-Trunk Peel-Down Stacks (`docs/guides/stacks.md`), 3-Principal Authority (`model-0023-principal-authority`) | `standard-adversarial-review-and-stack`, `model-0025-durable-resolver` |

---

## 2. Ontology: Federated Spine & Monotonic Policy Algebra

The ontological core declares **what exists**, **who owns it**, and **which structural invariants cannot be violated**:

- **Whole-System Model Room Spine (`schemas/system_model_defs.cue`, `schemas/system_model.cue`):** Declares canonical `#SpineId` entities—`#Process`, `#BackingService`, `#Store`, `#Surface`, `#Behavior`, `#Assumption`, `#Claim`, and `#TrustBoundary`—bound directly to real repository paths (`bound_to`, `implemented_by`). Structural invariants are enforced at CUE evaluation time (for example, a `fleet`-scoped `owner` store cannot be hosted on `backing.local_fs`, and any `#Behavior` implemented in more than one place must declare both `multi_impl_rationale` and `conformance_suite`).
- **Reflexion Drift Detection (`tau model check`, `tau model drift`, `tau model status`):** Compares the declared architectural spine against actual repository files to surface convergences, divergences, absences, and claim audits deterministically.
- **Scoped Monotonic Policy Algebra (`schemas/policy_algebra.cue`):** Provides `#Trait` (carrying optional CUE `#constraint` definitions), order-free `#Archetype` maps, `#PolicySubject`, and a closed tagged-union `#Exemption` (`structural_inapplicability`, `external_platform_mandate`, `intentional_tradeoff`, `staged_migration`, `analyzer_false_positive`). Traits and archetypes apply strictly to high-stakes structural spine subjects (stores, principals, trust boundaries, secret-bearing surfaces, cross-runtime contracts)—never to routine per-verb boilerplate.
- **Trust Boundaries, TMaC Security & Capability Spine (`schemas/system_model_defs.cue`, `schemas/security_model.cue`, `schemas/capability_ladder.cue`):** `#TrustBoundary` and `#AuthorityProfile` (`three_principal` vs. `advisory`) are defined in `schemas/system_model_defs.cue` and instantiated in `schemas/system_model.cue`. `schemas/security_model.cue` encodes Threat Modeling as Code (TMaC)—the `#DataClass` lattice, `#DataHandlingPolicy`, `#CryptoFloor`, and `#ThreatControl` schema—while `schemas/capability_ladder.cue` models capability driver ladders.

---

## 3. Epistemology: Assurance Cases, Falsification & Verification Tiers

Epistemology governs **how claims earn trust** and **how uncertainty is bounded**:

- **GSN-Inspired Assurance Cases (`schemas/system_model_defs.cue`):** Every `#Claim` states a `goal`, `property_class` (`structural`, `algebraic`, `safety`, `liveness`, `statistical`, `hyperproperty`), `subjects`, `required_evidence`, `observed_evidence`, `conformance_bridge`, explicit `assumptions`, and `open_defeaters`. Evidence is ranked across `#EvidenceLevel` (`types`, `db_constraint`, `pbt`, `mutation`, `simulated`, `model_checked`, `bounded_symbolic`, `inductive`, `lean_proved`, `runtime_monitor`).
- **Assurance Control Loop (`schemas/assurance.cue`, `tau assurance explain`):** Encodes `#AssurancePolicy` (`advisory` vs. `enforcing`), `#CostWeights` (`c_fn`, `c_fp`, `c_s2`, `c_human`), typed `#TruthLabelKind` vs. `#DiagnosticLabelKind` sources, and fail-safe graduation: `enforcing` mode requires at least one truth label source and a `#GraduationRecord` meeting the Beta / Conformal Risk Control floor (`positives >= n_min_positive_prs`). `tau assurance explain` renders a read-only explanation of the decision verdict, deciding leaf, and audit sampling.
- **Executable Formal Models (`models/*/*.qnt`, `schemas/models.cue`, `docs/standards/modeling.md`):** Behavioral protocols, state machines, and concurrency invariants are modeled in Quint with paired seeded defect witnesses (`*_defects.qnt`) proving that every invariant catches real bugs rather than passing vacuously. Verification tiers favor Quint models or targeted Lean proofs alongside property-based tests and diff-scoped mutation testing (`mise run model:check`, `mise run mutate`).

---

## 4. Semiotics & Semantics: Controlled Vocabulary, Causal Graphs & Bounded Slices

Semiotics ensures humans, tools, and agents share an **unambiguous notation** without context overload:

- **Single-Source-of-Truth Vocabulary (`schemas/vocabulary.cue`, `GLOSSARY.md`, `tep-3`, `tep-10`):** Defines canonical domain terms, verbs, event words, and retired-word ratchets. `mise run docs:check` scans tracked repository files so retired terms fail deterministically outside Markdown blockquotes, preventing terminology drift across code, schemas, and prose. Cross-overlay alignment enforces upward-only SKOS matches and strict public-boundary privacy.
- **Governed Documentation Graph (`schemas/doc-frontmatter.cue`, `docs/INDEX.md`, `README.md`):** Every governed document carries CUE-validated YAML front matter (`id`, `kind`, `status`, `title`, `depends_on`, `supersedes`, `evidence`). `mise run docs:generate` renders `docs/INDEX.md`, `GLOSSARY.md`, and `README.md` deterministically from this graph.
- **Token-Budgeted Neighborhood Slicing (`tau model get --slice <target> --budget <tokens>`):** Extracts only the local subgraph relevant to a file path or `#SpineId` within an explicit token cap, so agents and reviewers never dump monolithic schemas into working memory.
- **Semiotic Metacommunication (`py/tau/domain/cue_errors.py`, `standard-formats`):** Failing CLI commands, hooks, and CI checks aim to communicate three things at once: (1) what failed, (2) which invariant or policy governs it, and (3) the exact valid command or path to resolve it.

---

## 5. Phenomenology, DevX & Cognitive Ergonomics

Phenomenology designs the **perceptual surface** of the control plane around human and agent attention limits:

- **Blind-Spots-First Perception (`tau model explain <target>`, `tau model get --trace <target>`):** When explaining a repository path or spine element, `tau` prints **Blind Spots** (unmodeled gaps, open defeaters, unverified assumptions, missing conformance bridges) *before* enumerating the full **Blast Radius** (`behaviors`, `processes`, `stores`, `claims`). Attention goes to what is unknown or exposed before confirming what is already covered.
- **Multi-Scale Views & Design Tokens (`ex/`, `schemas/design_tokens.cue`, `schemas/ui.cue`):** The Elixir LiveView `/model` and `/journal` surfaces provide zoomable operational visibility backed by a single declarative token schema (`mise run tokens:generate` / `tokens:check`).
- **Cognitive Dimensions Audit (Lightweight Rubric, Not Ceremony):** Green & Petre's Cognitive Dimensions of Notations inform periodic DevX/AgentX reviews without turning every CLI verb into a CUE trait:
  - *Viscosity:* Changing one concept (renaming a term, bumping a pin, updating a design token) touches one declarative source of truth.
  - *Hidden dependencies:* Cross-file and cross-runtime couplings are declared in `schemas/system_model.cue` and surfaced by `tau model explain`.
  - *Premature commitment:* Outside-in resolvers, draft PRs, and provisional models let maintainers settle boundaries before leaf implementation details.
  - *Minimize reader load:* Deep modules (`principle-engineering`) keep working memory small at each depth.

---

## 6. Pedagogy & Miss-Driven Ratchets

Pedagogy structures **how both new contributors and agents learn the system** and **how misses permanently harden the control plane**:

- **Progressive Disclosure:** Navigation flows from coarse orientation to bounded detail: `README.md` → `docs/INDEX.md` → `docs/guides/model-to-ship.md` → `tau model get --slice` → deep formal models (`docs/models/`) and BDD specs (`docs/specs/`) only when needed.
- **Miss-Driven Ratchets (`tep-5`, `docs/retros/`, `model-0021-capability-lifecycle`):** Every operational miss, review escape, or workflow breakdown is routed into a structured retrospective, capability request, or deterministic Review Stage 0 check so the same failure class becomes impossible by externality rather than relying on prose reminders.
- **Empirical Outcome Harvesting (`model-0019-rework-outcome-harvesting`, `model-0020-pr-provenance`):** `tau classify telemetry` harvests real GitHub rework signals (pre-fix blockers, post-merge fixes, reverts, linked miss issues, matured clean merges), promotes confirmed cases into CUE eval fixtures (`promote-cases`), and calibrates confidence thresholds (`calibrate`, `drift`).

---

## 7. Agent Optimization: Cold Three-Axis Review, Durable Resolvers & Decentered Compute

Agent optimization aligns execution topology with **how deterministic tools, local classifiers, and generative agents actually succeed and fail**:

- **Cold Three-Axis Review & Axis 3 Red-Team (`standard-adversarial-review-and-stack`, `py/tau/domain/attack_lenses.py`):** Review runs as a four-stage heterogeneous decision graph:
  1. *Review Stage 0 (Deterministic / Zero LLM):* Formatting, linting, type checking, import boundaries, CUE vetting, `tau model drift`, `gitleaks`, `actionlint`, Quint models, and diff-scoped mutation testing.
  2. *Review Stage 1 (Surface-Aware Routing):* Maps touched paths and `schemas/system_model.cue` subjects to a review tier and required Attack Lenses while enforcing `TrustBoundary.allowed_harnesses`.
  3. *Review Stage 2 (Orthogonal Narrow-Scope Lenses):* Fans out cold, context-isolated lenses fed only their bounded model slice, including five named Axis 3 Attack Lenses (`deployment_reality`, `hostile_input`, `concurrency_crash_replay`, `security_trust_boundary`, `silent_fallback_tautology`) with a mandatory falsification-evidence rule.
  4. *Review Stage 3 (Deterministic `K3` Aggregation):* Kleene three-valued `Fail`-dominance aggregates `{Pass, Fail, Abstain}` verdicts with zero LLM voting.
- **Outside-In Durable Resolver & Swappable Compute Strategies (`model-0025-durable-resolver`, `py/tau/domain/durable_resolver.py`, `py/tau/domain/compute_strategy.py`):** Formalizes Pull/Push signal-join duality over a journaled data plane with bounded recurrence (`review -> fixup -> re-verify`), eager vs. lazy demand scheduling, journal-before-resolved durability, and replay idempotency, behind typed `ComputeStrategy` seams (`pure_decider`, `columnar_batch`, `wasm_ecs`, `external_worker`).
- **Decentered Multi-Modality Compute & Risk-Proportionate Effort (`principle-engineering`, `model-0014-classifier-ladder`, `model-0015-multimodal-parallel-ladder`):** Routes each task to the cheapest reliable compute modality—deterministic checks, formal verifiers, calibrated local System One classifiers (such as OneJev), classical software, or generative agents—while separating diff size from target design scope through Balance-Trunk Peel-Down stacks (`docs/guides/stacks.md`, `model-0022-stack-operations`, `model-0023-principal-authority`, `model-0024-github-event-loop`).

---

## 8. Reconciled Guardrails (4-Lens Architecture Review)

To keep the Joint Cognitive System lightweight and prevent self-referential over-engineering, four architectural guardrails from `e0da/tau#676` govern all future work under this synthesis:

1. **Single-Writable-Truth & Machine-Derived Evidence:** Never hand-mirror structural facts in both CUE and code; compute `observed_evidence` from CI artifacts rather than hand-typed strings; never let prose strings alone satisfy a CI gate.
2. **Scoped Policy Algebra:** Apply `#Trait`, `#Archetype`, and typed `#Exemption` strictly to high-stakes structural spine subjects (~20–30 stores, principals, trust boundaries, secret-bearing surfaces, cross-runtime contracts)—never per-CLI-verb ceremony. Keep `ring` and `authority_domain` as separate orthogonal axes, and enforce upward-only SKOS alignment and concept-ID privacy across overlays.
3. **Downstream External Falsifier (Anti-Ouroboros Goodhart):** Measure real delivery impact—**maintainer-minutes per merged PR across all rings** and **per-PR overlay CI seconds added**—as the headline return-on-investment check rather than optimizing internal model complexity.
4. **Evidence-Gated Deferrals:** Defer speculative abstractions until concrete pain or profiling demands them—specifically generic durable resolver frameworks (apply the Rule of Three after concrete loops ship), compiled Rust/WASM native ECS backends, Lean 4 proofs where Quint suffices, standalone STRIDE prose matrices, and per-verb Cognitive-Dimensions CUE traits (prefer a shared CLI semiotic error helper and periodic review rubric).

---

## 9. Exploratory Research Horizon (Informal, Evidence-Gated)

The following directions from `e0da/tau#676` are tracked as **informal exploratory pointers**, not active commitments, to revisit only when corpus scale or measured drift pain warrants them:

- **Semantic Roughness as a Local System One Signal:** Combining Graph Laplacian Dirichlet energy over structurally paired fragments (code ↔ spec, adjacent rules, PR description ↔ diff) with a compact local NLI cross-encoder (`entailment` / `neutral` / `contradiction`) to overcome bi-encoder antonym blindness and flag rule clashes, doc-code drift, or duplicate `#Behavior` entries without spending generative LLM tokens.
- **Vector-Space Boolean Algebra & Semantic Atlases:** Using orthogonal complement projection (`(I - U U^T) q`) for exact exclusion (`A AND NOT B`), geometric-mean projections for conjunction (`A AND B`), and span projection for disjunction (`A OR B`) anchored to `schemas/vocabulary.cue` and `schemas/system_model.cue` basis concepts.
- **Local ML & Verifiable-Reward Progression:** Advancing only from lowest data requirement upward—calibrated tabular models for `P(rework)` / `P(CI fail)` routing → off-the-shelf embeddings + NLI → few-shot fine-tuned encoders → co-change/AST graph models → task-specific local adapters → contextual bandits and verifiable-reward training against deterministic verifiers (`cue vet`, `quint`, `pytest`, `mutmut`).
- **Hyperdimensional & Topological Curiosity Probes:** Small offline scratchpad probes into Vector Symbolic Architectures / Fourier Holographic Reduced Representations, Matryoshka adaptive zoom, box embeddings over SKOS hierarchies, and persistent homology for coverage-void discovery.
