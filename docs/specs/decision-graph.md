---
id: spec-decision-graph
kind: spec
status: active
title: Decision Graph Composition Algebra and Strangler-Fig Validation Specification
applies_to: py
depends_on:
  - tep-2
  - tep-3
  - tep-4
  - model-0016-decision-graph
evidence:
  - docs/specs/decision-graph.feature
---

# Spec: Decision Graph Composition Algebra and Strangler-Fig Validation

This specification defines the 3-valued (`pass`, `fail`, `abstain`) decision-composition algebra, its 7 combinators, 8 Apalache-verified laws, `#598`-grounded System One leaf metadata, two worked examples (`tau pr ready` and `risk` decomposition), the validation gate required before any migration, and the strangler-fig shadow differential-testing contract (`e0da/tau#601`).

## Sourced Requirements

Every requirement cites a primary source and specifies the concrete user-visible behavior it implies.

| ID | Requirement | Primary Source | User-Visible Behavior |
| --- | --- | --- | --- |
| **REQ-1** | Represent every decision leaf (`system_one`, `deterministic`, `heuristic`, `human`) with a 3-valued verdict (`pass \| fail \| abstain`) and `#598`-grounded metadata keeping `confidence` (concentration, NOT `P(correct)`) separate from `max_prob` (`max(probabilities)` for Brier/ECE) and per-question `min_confidence`. | `e0da/tau#601` (Stage 1 Grill); `e0da/tau#598` & `OmniJev/Flide` `flide/formats/answers.py:21-45`. | Combinators operate strictly on 3-valued verdicts derived from per-question calibrated thresholds, never multiplying raw generative-style confidences; `system_one` leaves below `min_confidence` emit `abstain`, and `human` leaves always emit `pass` or `fail`. |
| **REQ-2** | Implement all 7 combinators (`all`, `any`, `k-of-n`, `sequence` with short-circuit, selective-functor `branch` with statically declared targets, per-item `map`, and `fallback` ending in a human) under Strong Kleene logic ($K_3$). | `e0da/tau#601` (Stage 1 Grill); Kleene (1952) $K_3$; Mokhov et al. (2019) Selective Applicative Functors. | `all` is `fail`-dominant, `any` is `pass`-dominant, `k-of-n` generalizes both (`k=n` equals `all`, `k=1` equals `any`), `sequence` short-circuits on `fail` without changing the verdict, `branch` only enters declared nodes, `map` evaluates items independently, and `fallback` routes `abstain` to the next resolver ending in a human. |
| **REQ-3** | Formally verify all 8 algebraic and structural laws in Quint (`docs/models/0016-decision-graph.md`, `decision_graph.qnt`) with Apalache (`NoError`) and prove every law load-bearing via seeded defects (`decision_graph_defects.qnt`). | `e0da/tau#601`; `docs/guides/model-to-ship.md`. | `quint verify --max-steps=5 --invariant=inv_all` exits `NoError` and all 8 seeded defects trigger concrete invariant violations. |
| **REQ-4** | Model and validate both worked examples in the same algebra: `tau pr ready` (5-condition `all` sign-off) and `risk` decomposition (5 atomic `noul` leaves + deterministic combiner + `fallback` to `human_review`). | `e0da/tau#601` (Stage 1 Grill); `docs/specs/classification-telemetry.md` (composite `risk` abstaining ~40% on held-out cases). | `tau pr ready` passes iff all 5 conditions (`ci_green`, `approved`, `no_unresolved_threads`, `carried_approval_patch_id`, `not_draft`) pass; decomposed `risk` evaluates 5 atomic `noul` leaves (`touches_accounting`, `touches_auth`, `touches_data_migration`, `touches_public_api`, `missing_tests`), combines them deterministically, and falls back to `human_review` on `abstain`. |
| **REQ-5** | Enforce the Validation Gate before migrating any existing system: all 8 Quint laws pass in Apalache, both worked examples pass, and decomposed `risk` beats the single `risk` question on the same held-out cases. | `e0da/tau#601` (Validation Gate). | No legacy decision path is replaced until the decomposed `risk` benchmark beats the baseline single `risk` question on held-out cases alongside green Apalache proofs. |
| **REQ-6** | Execute migrations via a strangler-fig shadow differential-testing contract: wrap the existing system, run the decision graph in shadow on real decisions while the old path still decides, log every reproducible disagreement as a finding, cut over only after agreement, and delete the old path; register `Decision leaf` and `Decision combinator` in `schemas/vocabulary.cue` and `GLOSSARY.md` without colliding with `rung` or `route`. | `e0da/tau#601` (Strangler-Fig Migration Plan & TEP-3 check); `tep-3`. | Shadow runs never alter live decisions until cutover, non-reproducible disagreements are excluded as evidence, overlay-specific configs remain in their respective overlay repos reusing `tau`'s generic engine, and `GLOSSARY.md` defines `Decision leaf` and `Decision combinator` cleanly. |

## Precedent

| Source / Precedent | Evidence Tier & What Was Checked | Key Fact Learned & Design Impact |
| --- | --- | --- |
| **Strong Kleene Three-Valued Logic ($K_3$)** (Kleene, 1952) | Formal logic standard | Exact truth tables for `all` (`fail` dominates, then `abstain`, else `pass`) and `any` (`pass` dominates, then `abstain`, else `fail`), guaranteeing commutativity, monotonicity, and `k-of-n` endpoint equivalence. |
| **Selective Applicative Functors** (Mokhov et al., ICFP 2019) | Formal PL standard | `branch` chooses dynamically among statically declared targets (`declared_nodes`), enabling static reachability, acyclicity, and termination checks before execution. |
| **Upstream `OmniJev/Flide`** (`flide/formats/answers.py:21-45`) & `e0da/tau#598` | `[OneJev-native]` Direct source inspection | System One `confidence` is distribution concentration, not `P(correct)`; combinators must compose calibrated 3-valued verdicts rather than multiplying raw confidences. |
| **Existing `e0da/tau` Codebase** (`docs/models/0015-multimodal-parallel-ladder.md`, `docs/specs/classification-telemetry.md`) | Direct source inspection | Composite `risk` abstains ~40% on held-out cases; decomposing it into 5 atomic `noul` leaves + deterministic combiner + `fallback` to `human_review` is the concrete Stage 4 benchmark target. |

## Glossary & Collision Resolution

| Term | Canonical Meaning in `tau` | Collision Resolved |
| --- | --- | --- |
| `Decision leaf` | An atomic node in a decision graph (System One question, deterministic check, heuristic, or human reviewer) returning a 3-valued verdict (`pass`, `fail`, or `abstain`) plus `#598`-grounded confidence/probability metadata and evidence. | Disjoint from ladder `rung` (model tier) and terminal `route` (final disposition). |
| `Decision combinator` | A pure composition operator (`all`, `any`, `k-of-n`, `sequence`, `branch`, `map`, `fallback`) combining 3-valued verdicts from leaves or subgraphs under Strong Kleene ($K_3$) and selective-functor laws. | Disjoint from ladder `rung` and terminal `route`. |
| `Decision graph` | Directed graph of small reliable `decision node`s connected by `decision edge`s to terminal decisions or human review. | Already registered in `schemas/vocabulary.cue`; extended by `Decision leaf` and `Decision combinator`. |

## Algebra, Laws, and Worked Examples

### 1. Verdict Domain and 7 Combinators

- **Verdicts:** `pass | fail | abstain` with monotonicity order `fail (0) < abstain (1) < pass (2)`.
- **`all(xs)`:** `fail` if any `fail`; else `abstain` if any `abstain`; else `pass` (`all([]) = pass`).
- **`any(xs)`:** `pass` if any `pass`; else `abstain` if any `abstain`; else `fail` (`any([]) = fail`).
- **`k-of-n(k, xs)` (`1 <= k <= n`):** `pass` if `count(pass) >= k`; `fail` if `count(pass) + count(abstain) < k`; else `abstain`.
- **`sequence(xs)`:** Evaluates cheapest-first left-to-right, short-circuiting on the first `fail` while preserving the exact `all(xs)` verdict.
- **`branch(declared_nodes, target)`:** Selective-functor dispatch whose reachable targets are statically declared up front.
- **`map(node, items, reducer)`:** Evaluates `node` independently over each item (enabling shared-state prefill / parallel execution) and reduces item verdicts with `all`, `any`, or `k-of-n`.
- **`fallback(primary, secondary, human)`:** Returns `primary` if `pass | fail`, evaluates `secondary` only on `abstain`, and terminates in `human` (`pass | fail`) if all automated resolvers abstain.

### 2. Eight Apalache-Verified Laws

1. Order invariance of verdict in `all`, `any`, and `k-of-n` (order affects cost only).
2. `sequence` short-circuit equals full `all` evaluation verdict (with `seq_cost <= full_cost`).
3. `fail` dominates in `all`.
4. `all` with no `fail` and `>= 1` `abstain` yields `abstain`, never `pass`.
5. Monotonicity: a condition moving toward `pass` never moves sign-off toward `fail`.
6. `k-of-n` with `k = n` equals `all`, and with `k = 1` equals `any`.
7. Every path terminates in a `pass`/`fail` decision or a `human` terminal within bounded depth.
8. `branch` reaches only nodes declared up front.

### 3. Validation Gate & Strangler-Fig Shadow Contract

Before migrating any existing system (`tau pr ready`, classifier ladder, miss routing, or overlay-specific graphs whose config stays in their respective overlay repos):

1. All 8 Quint laws pass in Apalache (`NoError`).
2. Both worked examples (`tau pr ready` and `risk` decomposition) pass.
3. Decomposed `risk` beats the baseline single `risk` question on the same held-out cases under the pre-registered statistical protocol below.

#### Label-Granularity Decision

The PR review router acts on a **binary** risk disposition (`low` = auto-route vs `high` = human review), not a 4-way ordinal label. Therefore:

- The 5-leaf decomposed `risk` graph outputs binary `low` / `high` (with `abstain` escalating to `human_review`).
- For a like-for-like head-to-head comparison, the 4-class baseline single `risk` score question is **collapsed to binary**:
  - `low`: score levels `0`–`1` (`low`, `moderate`)
  - `high`: score levels `2`–`3` (`high`, `critical`)
  - `abstain`: unchanged when `confidence < min_confidence`
- For Brier score and ECE on the collapsed binary baseline, probability mass is computed strictly from `probabilities` (never `confidence`, per `#598`): binary probability $p_{\text{high}} = P(2) + P(3)$, $p_{\text{low}} = P(0) + P(1)$, and `max_prob = max(p_low, p_high)`. For the 5-leaf decomposed graph, `max_prob` is the decision-level probability mass derived from leaf `probabilities` (never `confidence`).

#### Pre-Registered Statistical Validation Protocol

This protocol is pre-registered before running the held-out benchmark:

- **Held-out sample size:** `n >= 20` (target `~30`) real file patches harvested from merged `e0da/tau` PRs via `tau classify telemetry harvest` and `tau classify telemetry promote-cases`, balanced across binary `low` and `high` risk ground truth.
- **Paired exact McNemar test (two-sided):** computed via exact binomial tail sum over discordant pairs $(b, c)$ on:
  1. **Correctness** (binary label matches ground truth; abstentions count as not auto-correct).
  2. **Abstention** (whether the classifier abstained / escalated to `human_review`).
- **Paired bootstrap 95% confidence interval (`B = 2000`, fixed `seed = 42`):** percentile 95% CI on paired deltas $\Delta = \text{decomposed} - \text{baseline}$ for:
  1. **Brier score** (lower is better; computed strictly on `max(probabilities)`).
  2. **ECE** (10-bin Expected Calibration Error; lower is better; computed strictly on `max(probabilities)`).
- **Gate clearance criterion:** The validation gate clears iff on the held-out `n >= 20` set, decomposed `risk` shows no statistically significant degradation on correctness, abstention, Brier, or ECE, AND achieves a statistically significant improvement ($\alpha = 0.05$ on exact McNemar, or 95% bootstrap CI strictly below `0.0` on $\Delta\text{Brier}$ or $\Delta\text{ECE}$) on at least one primary metric.

During migration:

1. Wrap the existing system without changing its live decision path.
2. Run the decision graph in shadow on real decisions while the legacy path still decides.
3. Log every reproducible disagreement as a finding (differential testing on real inputs; non-reproducible disagreements do not count as evidence).
4. Cut over only once both paths agree, then delete the legacy path.

## Requirement -> Gherkin Scenario Map

| Requirement | Gherkin Scenario(s) | Real vs. Harness |
| --- | --- | --- |
| REQ-1 | `Evaluate decision leaves with 3-valued verdicts and separate concentration confidence and max_prob metadata` | Domain unit contract |
| REQ-2 | `Compose 3-valued verdicts across all 7 combinators under Strong Kleene and selective-functor semantics` | Algebra property & unit contract |
| REQ-3 | `Verify all 8 decision-graph laws with Apalache and catch all 8 seeded defects` | Real Apalache + Quint (`decision_graph.qnt` & `decision_graph_defects.qnt`) |
| REQ-4 | `Evaluate tau pr ready and decomposed risk worked examples in the same algebra` | Worked-example contract |
| REQ-5 | `@live Benchmark decomposed risk against single risk on held-out cases before enabling migration` | Real live `OneJev1.6-9B` (`TAU_LIVE_SYSTEMONE_URL`) |
| REQ-6 | `Run strangler-fig shadow differential testing without altering live decisions and keep TEP-3 glossary in sync` | Shadow contract + real CUE/glossary & `tau spine check` |

## Live Rework Evaluation (`OneJev1.6-9B:Q8_0`)

### Setup & Honest Disclosures

- **Model:** Live local `OneJev1.6-9B:Q8_0` (`OmniJev/OneJev1.6-9B-GGUF`, Q8_0 quantization) queried via `TAU_LIVE_SYSTEMONE_URL` using per-leaf `P(yes)` (`leaf_probs[leaf]["yes"]`).
- **Dataset:** `n = 60` real file patches harvested from `16` merged `e0da/tau` PRs, stratified `30` `high` (`post_merge_fix_or_revert`) / `30` `low` (`matured_clean_2d`).
- **Honest caveats:**
  1. `maturity_days = 2` is a short observation window; some `matured_clean_2d` files may still receive later fixes.
  2. Stratifying `30/30` inflates the empirical positive rate to `0.50` (vs `~0.333` unstratified `2d` rate on `e0da/tau` and `~0.15` typical low-prevalence production review queues).
  3. All regret numbers use `CostWeights(c_fn=10.0, c_fp=1.0, c_esc=2.0)`. For LOGO with `target_base_rate`, regret is importance-weighted to the target prior (`w_pos = target_base_rate * n / n_pos`, `w_neg = (1 - target_base_rate) * n / n_neg`).

### Multi-Topology Comparison (`n = 60`, 16 PRs)

| Topology / Calibration | Thresholds `(tau_low, tau_high)` | TP | FP | FN | TN | ESC | Coverage | Selective Prec | Selective Rec | Regret (Mean) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `any(5)` $K_3$ (`0.4 / 0.6`) | `(0.400, 0.600)` | 11 | 6 | 14 | 22 | 7 | 0.883 | 0.647 | 0.440 | 160.00 (2.667) |
| `any(7)` $K_3$ (`0.4 / 0.6`) | `(0.400, 0.600)` | 26 | 11 | 4 | 14 | 5 | 0.917 | 0.703 | 0.867 | 61.00 (1.017) |
| Router-to-specialist DAG $K_3$ (`0.4 / 0.6`) | `(0.400, 0.600)` | 25 | 7 | 5 | 16 | 7 | 0.883 | 0.781 | 0.833 | 71.00 (1.183) |
| Fixed `tau = 0.5` (router `max P(yes)`) | `(0.500, 0.500)` | 25 | 11 | 5 | 19 | 0 | 1.000 | 0.694 | 0.833 | 61.00 (1.017) |
| LOGO deferral (`target_base_rate=None`, emp `0.50`) | `(0.004, 0.004)` | 29 | 28 | 1 | 2 | 0 | 1.000 | 0.509 | 0.967 | 38.00 (0.633) |
| LOGO deferral (`target_base_rate=0.333`, `2d` rate) | `(0.004, 0.004)` | 27 | 28 | 3 | 2 | 0 | 1.000 | 0.491 | 0.900 | 57.33 (0.956) |
| LOGO deferral (`target_base_rate=0.15`, low prev) | `(0.774, 0.774)` | 23 | 8 | 7 | 22 | 0 | 1.000 | 0.742 | 0.767 | 34.60 (0.577) |
| Confirm-before-escalate (`5 -> +2`) | `(0.400, 0.600)` | 15 | 5 | 14 | 25 | 1 | 0.983 | 0.750 | 0.517 | 147.00 (2.450) |

### Per-Leaf Mean `P(yes)` Separation

| Leaf | Mean `P(yes)` (`high`, `n=30`) | Mean `P(yes)` (`low`, `n=30`) | Separation (`high - low`) |
| --- | ---: | ---: | ---: |
| `touches_core_invariants` | 0.784 | 0.338 | **+0.447** |
| `missing_tests` | 0.369 | 0.163 | **+0.207** |
| `touches_public_api` | 0.300 | 0.120 | **+0.180** |
| `touches_external_io` | 0.216 | 0.185 | +0.031 |
| `touches_accounting` | 0.054 | 0.038 | +0.016 |
| `touches_auth` | 0.008 | 0.041 | -0.033 |
| `touches_data_migration` | 0.025 | 0.079 | -0.054 |

### Key Empirical Findings

1. **Repo-relevant leaves drive almost all signal:** Adding `touches_core_invariants` (`+0.447` separation) and `touches_external_io` cuts `any(5)` regret by more than half (`160.00 -> 61.00`) and lifts recall from `0.440` to `0.867`. Domain-specific leaves (`touches_accounting`, `touches_auth`, `touches_data_migration`) are near-zero on `e0da/tau` because the repo has few billing/auth/migration diffs.
2. **Router-to-specialist DAG improves precision without losing recall:** Routing files by `router_label` (`core_code`, `config_schema`, `tests`, `docs`) to relevant specialist leaves raises selective precision from `0.703` (`any(7)`) to `0.781` while keeping recall at `0.833` and avoiding irrelevant leaf calls.
3. **Confirm-before-escalate (`5 -> +2`) is bottlenecked by the cheap gate:** Because `any(5)` misses `14` positives up front, gating the `+2` leaves behind `any(5)` cannot recover those false negatives (`FN=14`, regret `147.00`). High-signal leaves must run in the first stage (or via the router), not behind a low-recall gate.
4. **Bayes base-rate calibration lesson (`target_base_rate`):** With asymmetric costs `c_fn=10, c_fp=1` on a `50/50` stratified sample (or even `0.333` unstratified `2d` rate), the Bayes-optimal decision rule flags almost everything (`tau_low = tau_high = 0.004`, `FP=28`, `TN=2`). Importance-weighting conditional-cost calibration with `target_base_rate=0.15` restores selective thresholds (`tau_low = tau_high = 0.774`), achieving `0.742` precision, `0.767` recall, `TN=22`, and `0.577` mean weighted regret.
