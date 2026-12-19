---
id: spec-classifier-ladder
kind: spec
status: active
title: Declarative Classifier and Self-Review Ladder Specification
applies_to: py
depends_on:
  - tep-2
  - tep-4
  - model-0014-classifier-ladder
evidence:
  - docs/specs/classifier-ladder.feature
---

# Spec: Declarative Classifier and Self-Review Ladder

`tau classify` and `tau gate ladder` provide a declarative, calibration-gated classification runtime (`e0da/tau#507`) and a deterministic-first self-review classifier ladder (`e0da/tau#554`) that runs cheap deterministic checks first, gates classifier rungs behind calibrated precision/recall bars (`>= 0.95`), caches evaluations by `(content_hash, rule_hash, cache_scope)`, degrades loudly when no local classifier backend is reachable, and binds `tau pr ready` to an exact-SHA green ladder.

## Precedent

Every subsystem in this specification builds directly on existing repository contracts, schemas, domain modules, formal models, and runtime boundaries:

| Spec Area | Existing Precedent |
| --- | --- |
| Process execution port | `py/tau/contracts/process.py` — command invocation contract isolating subprocess execution from pure `domain/` logic. |
| PR gate & readiness domain | `py/tau/domain/pr_gate.py` — pure PR readiness and gate-evaluation rules extended with exact head-SHA ladder freshness checks. |
| PR application actions | `py/tau/app/pr/__init__.py` — transport-agnostic `pr.ready` orchestration where the head-SHA ladder gate is wired. |
| Local hook orchestration | `lefthook-tau.yml` — declarative local hook configuration for deterministic-first pre-commit / pre-push / pre-review checks. |
| Architecture, vocabulary & maturity schemas | `schemas/architecture.cue` (TEP-4 component registry), `schemas/vocabulary.cue` (canonical resource/verb vocabulary), and `schemas/maturity.cue` (`#551` component-completeness tracking). |
| Formal model & Apalache proof | `docs/models/0014-classifier-ladder.md` and `docs/models/classifier-ladder/classifier_ladder.qnt` — Apalache-verified Level 2 Quint model (`inv_all` proven at `--max-steps=5`, 10 seeded defects verified) defining all safety invariants and the 7 canonical components. |
| Cache scope partitioning (`cache_scope`) | `ex/lib/tau/contracts/data_access.ex` — `public | private:<ring> | principal` visibility/partitioning precedent ensuring cache entries never cross-contaminate across scopes. |
| Local inference backend | Local OneJev (`llama.cpp`) HTTP inference backend accessed strictly behind `ClassifierPort` (`py/tau/contracts/classification.py`). |

## Architecture & Hexagonal Layout

All 7 canonical components from `model-0014-classifier-ladder` (`#551`) map onto `tau`'s hexagonal layout:

| Layer | Path | Canonical Component | Responsibility |
| --- | --- | --- | --- |
| Schemas | `schemas/classification.cue` | `classification_schemas` | Closed CUE definitions for `#Label`, `#CompositionConfig`, `#EvalCase`, `#TaskSpec`, and `#GateRuleSpec` (enforcing `precision_bar >= 0.95` and `recall_bar >= 0.95` floor). |
| Contracts | `py/tau/contracts/classification.py` | — | `ClassifierPort`, `ContentHashCachePort`, and immutable DTOs (`ClassificationInput`, `ClassificationDecision`, `CalibrationMetrics`, `RungSpec`, `RungEvaluation`, `LadderRunResult`, `CacheKey`, `CacheScope`). |
| Domain (Classifier) | `py/tau/domain/classification.py` | `classification_domain` | Pure temperature scaling, abstention soundness (`abstained <=> max_prob < min_confidence`, `abstained => predicted == abstain_label`), fallback routing (`fallback_delegated <=> max_prob < route_threshold`), and precision/recall calibration scoring. Zero I/O. |
| Domain (Ladder) | `py/tau/domain/ladder.py` | `ladder_domain` | Pure deterministic-first rung ordering, calibration-gated blocking vs advisory mode, Q3a abstention handling (advisory warning + cold-review escalation without blocking), Q4 unavailable-backend handling (never claims passed), and exact head-SHA freshness validation. Zero I/O. |
| Adapter (Classifier) | `py/tau/adapters/classifier/onejev.py` | `onejev_adapter` | HTTP client adapter for local OneJev (`llama.cpp`) inference implementing `ClassifierPort`; surfaces unreachable/offline backend explicitly without silent pass. |
| Adapter (Cache) | `py/tau/adapters/cache/content_hash_fs.py` | `content_hash_cache` | Filesystem content-hash cache implementing `ContentHashCachePort`, keyed by `(content_hash, rule_hash, cache_scope)` with strict directory/key partitioning across `public`, `private:<ring>`, and `principal`. |
| App | `py/tau/app/classification/`, `py/tau/app/ladder/`, `py/tau/app/pr/__init__.py` | `ladder_app` | Transport-agnostic actions (`classify.eval`, `classify.run`, `gate.ladder.run`, `gate.ladder.status`) and `tau pr ready` head-SHA ladder gate wiring. |
| Entrypoints | `py/tau/entrypoints/cli.py` | `ladder_cli` | Declarative CLI dispatch for `tau classify eval`, `tau classify run`, `tau gate ladder run`, and `tau gate ladder status`, rendering structured output and exit codes. |

## Core Invariants & Behavioral Rules

1. **Declarative Classifier Soundness (`#507`)**:
   - Temperature scaling and softmax normalization are pure functions in `classification_domain`.
   - `abstained <=> max_prob < min_confidence`, and `abstained => predicted == abstain_label`.
   - `fallback_delegated <=> max_prob < route_threshold`; confident predictions above `min_confidence` and `route_threshold` are accepted without abstention or fallback.
2. **Deterministic-First Ordering (`#554`)**:
   - Deterministic rungs always execute before any classifier rung.
   - If any deterministic rung fails, the ladder halts immediately and invokes zero classifier rungs.
3. **Calibration-Gated Blocking vs Advisory Mode**:
   - A classifier rung may block **only** when it is calibrated and meets both `precision >= precision_bar` (`>= 0.95`) and `recall >= recall_bar` (`>= 0.95`), is confident (not abstained), and flags a violation.
   - Any uncalibrated rung or rung below the precision/recall bar executes strictly in advisory mode and never blocks.
4. **Abstention on Blocking Rungs (Q3a)**:
   - When a calibrated blocking rung abstains (`max_prob < min_confidence`), it **never blocks**; instead it emits an advisory warning and escalates to cold review (`advisory_warning = true`, `escalated_cold_review = true`, `blocked = false`).
5. **Content-Hash Cache & Scope Partitioning**:
   - Cache keys are `(content_hash, rule_hash, cache_scope)` where `cache_scope` is one of `public`, `private:<ring>`, or `principal`.
   - A cache hit returns the stored evaluation without re-invoking the classifier backend.
   - Any change to the diff (`content_hash`) or rule definition (`rule_hash`) misses the cache and re-evaluates.
   - Cache partitions across `cache_scope` values never cross-contaminate.
6. **Unavailable Backend Honesty (Q4)**:
   - When the local classifier backend (OneJev) is unavailable, deterministic rungs remain fail-closed.
   - Classifier rungs report `unavailable` (or `skipped` with explicit reason) and the ladder **never** claims `passed` / `ladder_green`.
7. **Pre-Review Head-SHA Binding (`tau pr ready`)**:
   - `tau pr ready` refuses any stale ladder pass recorded for an older head SHA.
   - `tau pr ready` allows readiness only when the ladder is green for the exact current head SHA with zero unavailable required rungs.

## `#551` Maturity Manifest Plan

During Stage 4/5 implementation, `docs/maturity/classifier-ladder.cue` will register all 7 canonical components against `schemas/maturity.cue`:

- `classification_schemas` (`schemas/classification.cue`)
- `classification_domain` (`py/tau/domain/classification.py`)
- `ladder_domain` (`py/tau/domain/ladder.py`)
- `onejev_adapter` (`py/tau/adapters/classifier/onejev.py`)
- `content_hash_cache` (`py/tau/adapters/cache/content_hash_fs.py`)
- `ladder_app` (`py/tau/app/classification/`, `py/tau/app/ladder/`)
- `ladder_cli` (`py/tau/entrypoints/cli.py`)
