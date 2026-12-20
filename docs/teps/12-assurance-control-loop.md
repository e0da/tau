---
id: tep-12
kind: tep
status: draft
title: Assurance Control Loop
applies_to: repo
depends_on:
  - tep-1
  - tep-2
  - tep-3
  - tep-11
---

# TEP-12: Assurance Control Loop

## Summary

TEP-12 specifies an assurance control loop for `tau` and its overlays. It connects formal process models, calibrated fast classification, three-valued (`pass`, `fail`, `abstain`; $K_3$) gating, deliberative review, typed outcome harvesting, and human governance.

The architecture is organized as a seven-layer shared vocabulary (L0–L6) adopted incrementally (strangler-fig style), not seven standalone services up front. Each layer has explicit responsibilities and graduation rules. Overlays configure domain-specific policy through a single-file contract (`schemas/assurance.cue`) while `tau` provides the engine.

`v0` is advisory-only everywhere until out-of-time graduation criteria are met.

## Motivation

Assurance signals are currently split across static checks, formal models, fast classifiers, review agents, and post-merge outcomes. Without a shared control loop:

1. Feedback loops stay open: passed changes mature slowly while flagged changes are censored by pre-merge review fixes, leaving thresholds uncalibrated and misses unharvested.
2. Signal provenance gets conflated: agreement between fast perception and deliberative review is easily mistaken for ground truth, hiding correlated failures.
3. Human queues go uncapped: escalating every uncertain change to a human reviewer saturates attention — an STPA Unsafe Control Action that degrades review quality.
4. Overlay contracts diverge: overlays risk duplicating assurance plumbing instead of unifying a single declarative policy with `tau`.

## Architecture: L0–L6 Shared Vocabulary

L0–L6 is a shared vocabulary for reasoning about assurance responsibilities and evolving them incrementally (strangler-fig), not a mandate to deploy seven separate services up front.

### L0 — Process Model

Declarative CUE registries (`schemas/vocabulary.cue`, `schemas/architecture.cue`, `schemas/models.cue`, `schemas/assurance.cue`) and automated ratchets define the system's canonical vocabulary, layering, model coverage, and assurance policy. Overlays unify with these registries without modifying `tau`.

### L1 — Formal Behavior

Executable formal specifications in Quint and Apalache capture critical state machines and invariants.

- **Honest verification reporting:** Formal results are always reported as **"bounded to depth *k*"** or **"inductive"**, never "proved".
- **Polyglot ITF replay:** Abstract traces (ITF) replay against both Python and Elixir implementations to keep code refined to the model.
- **Model retirement:** Un-replayed models retire rather than lingering as unverified prose.

### L2 — Fast Perception (System 1)

`OneJev` (invoked via `qev`) provides fast, single-pass calibrated classification over structured inputs — strictly a local System One classifier, never a generative chat interface. The `never` rule in `schemas/vocabulary.cue` intentionally forbids pairing that name with LLM or chatbot framing even in negations so nobody adds an exception.

- **Mandatory debiasing:** `?debias=k` is the mandatory default on the critical path.
- **Information barrier:** L2 scores and thresholds are hidden from coding agents to prevent Goodhart's law and performative prediction.

### L3 — Metacognitive Controller

A three-valued (`pass`, `fail`, `abstain`; $K_3$) controller emits `pass | fail | abstain` for each evaluated subject:

- **`abstain` as open defeater:** `abstain` is always an open defeater that routes to deeper evidence or human judgment, never silently treated as `pass`.
- **No naive multiplication:** Confidence values are never multiplied across correlated layers.
- **Calibration as a dial:** Split Conformal Risk Control (CRC) and Conformal Selection act as an L6 governance dial for bounding risk under exchangeability, not a lifetime guarantee under distribution drift.

### L4 — Deliberative Reasoning (System 2)

Cold, two-axis review agents inspect changes with fresh context when escalated by L3 or policy.

- **Pre-fix review record:** Review agents always post `REQUEST_CHANGES` to GitHub on the pre-fix head SHA before any fix is applied, preserving an auditable record of what was caught.
- **No ground-truth conflation:** L3-vs-L4 agreement is logged as `agreement_l3_l4` for diagnostics only and is **never** used as false-negative-rate (FNR) ground truth.

### L5 — Closed Feedback Loop

L5 harvests typed outcomes and turns every observed miss into a durable external guardrail.

- **Honest censoring:** Passed items mature slowly (defects surface post-merge via reverts, fix PRs, or production bugs), while flagged items are censored by pre-merge review fixes. Pre-merge review outcomes are logged explicitly as typed `review_defect_found` or `review_clean` records rather than conflated with post-merge truth.
- **Randomized audit of passes:** Auditing a configured fraction (`audit_pass_rate`) of passed changes buys faster labels, provides an SZZ noise check, and deters Goodhart gaming. Randomized audits routed to L4 emit `agreement_l3_l4` with their logged propensity — measuring L3/L4 agreement, not ground-truth FNR. Ground truth comes from matured post-merge outcomes (`revert`, `fix_pr`, `miss_issue`, `prod_bug`), `human_uat`, or `review_defect_found`, with propensity recorded on audited labels for inverse-propensity scoring (IPS).
- **Human audit rate:** `audit_human_rate = 0.0` by default for code-level defects.
- **Typed provenance and maturity:** Every label carries its provenance kind — split into truth labels (`revert`, `fix_pr`, `miss_issue`, `prod_bug`, `human_uat`, `review_defect_found`) and diagnostic labels (`agreement_l3_l4`, `review_clean`, `randomized_audit`) — and respects per-overlay maturity windows (`maturity_days`).
- **Miss to guardrail:** Every observed miss must produce an executable external guardrail (schema, lint, boundary, model, or test check).

### L6 — Human Governor

Humans govern behavior, shape, and policy — not every individual diff.

- **Explicit cost weights:** Policy encodes asymmetric error and routing costs via `CostWeights(c_fn=10, c_fp=1, c_s2=2, c_human=5)`.
- **Queue saturation as UCA:** `max_human_queue_rate = 0.20` caps the fraction of changes routed to human review; saturating the human queue is treated as an STPA Unsafe Control Action.
- **Enforcing vs observe-only:** Policy explicitly distinguishes enforcing controllers from `observe_only_controllers` so new checks can shadow-run before gating.

## Statistical & Graduation Rules

1. **PR as the statistical unit:** All evaluation metrics use PR-clustered bootstrap confidence intervals so multi-file or multi-commit PRs do not inflate effective sample size.
2. **Mandatory baselines:** Every evaluation reports `lines_changed` and `path_rule` baselines alongside the assurance policy.
3. **Public OSS datasets:** Public datasets validate methods and topologies only; they are **never** used to set local thresholds.
4. **Minimum sample size (`n_min_positive_prs`):** Derived from Beta / Conformal Risk Control math (`alpha = 0.1` becomes non-trivial at ~9 positives, with ~2 misses tolerated at 25 positives; default `n_min_positive_prs = 25`, floor `>= 9`).
5. **Strict out-of-time evaluation:** Freeze the policy configuration hash before timestamp `T`, then evaluate strictly on PRs opened after `T`. Enforcing mode requires a `graduation` record (`config_hash`, `eval_report`, `positives >= n_min_positive_prs`).
6. **Advisory-only `v0`:** `v0` is strictly `mode: "advisory"` everywhere until out-of-time graduation criteria are satisfied.

## Single-File Overlay Contract (`schemas/assurance.cue`)

- **`tau` supplies:** the control-loop engine, calibration dials, content-hashed evidence cache, typed outcome harvester, randomized audit sampler, ITF replay harness, `tau assurance explain <pr>`, and the PR-clustered measurement harness.
- **Overlays supply:** one optional `assurance.cue` file unifying with `tau` that declares domain leaves, `evidence_producers` with `freshness_key`s, typed `truth_label_sources` and `diagnostic_label_sources`, `maturity_days`, `observe_only_controllers`, `graduation` evidence when enforcing, and tuned `CostWeights` / `max_human_queue_rate` / `audit_pass_rate`.
- **Fail-safe default:** `schemas/assurance.cue` rejects `mode: "enforcing"` unless at least one `#TruthLabelKind` is configured in `truth_label_sources` and a valid `graduation` record with `positives >= n_min_positive_prs` is present. Diagnostic-only labels (`agreement_l3_l4`, `review_clean`, `randomized_audit`) cannot satisfy graduation.
