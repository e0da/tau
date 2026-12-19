---
id: spec-classification-telemetry
kind: spec
status: active
title: Classification Score Soundness and Telemetry Specification
applies_to: py
depends_on:
  - tep-2
  - tep-3
  - tep-4
  - model-0015-multimodal-parallel-ladder
evidence:
  - docs/specs/classification-telemetry.feature
---

# Spec: Classification Score Soundness and Telemetry

This specification defines the TypeSafe center-MAD `score_confidence` contract, unambiguous PR classification table display, TypeSafe-guided `pr_file_review.cue` rubrics with held-out evaluation, `cache_scope`-isolated JSONL classification telemetry, automatic GitHub outcome harvesting and joining, idempotent `promote-cases` promotion into CUE `eval_cases`, and TEP-3 glossary reconciliation (`e0da/tau#596`).

## Sourced Requirements

Every requirement cites a primary source and specifies the concrete user-visible behavior it implies.

| ID | Requirement | Primary Source | User-Visible Behavior |
| --- | --- | --- | --- |
| **REQ-1** | Compute `score_confidence` with TypeSafe/Flide center-MAD (`center = (k - 1) / 2`) matching `flide/formats/answers.py:21-45`, parse concise level names before `:` in `decide_score`, and render `Risk` unambiguously as `<label> (E=<expected>/<max>, c=<confidence>)`. | `OmniJev/Flide` `flide/formats/answers.py:21-45`; `e0da/tau#596` (`#595` live evidence showing `risk` abstaining 16/17 with `0.63..1.67` printed in place of `0..1` confidence). | `score_confidence` is symmetric around `(k - 1) / 2`, matches `flide` to `1e-9` across `k=1..5`, extracts concise `low\|moderate\|high\|critical` labels, and displays `E=<expected>/<max>, c=<conf>` in `tau classify pr` tables. |
| **REQ-2** | Enrich `config/classifiers/pr_file_review.cue` with concrete observable `score_levels` rubrics, disjoint `change_kind` descriptions (`docs` vs `config`) plus `"other"`, structured `state` JSON (`file_path`, `additions`, `deletions`, `diff`), and expanded dev + `[held-out]` `eval_cases` without tuning thresholds to `#582`. | `typesafe.ai` System One prompt/rubric/state/calibration guidance; `docs.flide.org/serving/systemone/`; `e0da/tau#596`. | `tau classify pr` sends structured `state` JSON per file patch, evaluates `pr_file_review` rubrics with explicit `"other"` fallback, and reports per-question dev vs `[held-out]` precision, recall, accuracy, abstention, ECE, and Brier score against live `OneJev1.6-9B`. |
| **REQ-3** | Automatically record every classification in `cache_scope`-isolated append-only JSONL telemetry (`public`, `private:<ring>`, `principal`) with content hash, task, question, model, raw distribution, confidence, route, and timestamp. | `e0da/tau#596` (maintainer direction 2026-12-19: "accumulate telemetry so we can use it as data, input to a process to help improve it"); `model-0014-classifier-ladder` cache-scope isolation. | Every classification appends one typed JSONL record under `<state_dir>/tau/telemetry/{public,private/<ring>,principal}/`; private-ring and principal records never land in the `public` store. |
| **REQ-4** | Harvest automatic GitHub outcomes (review verdict, touched files, merged test presence) and join them to matching `(pr_head, file_path, task_name)` or `(content_hash, task_name)` records strictly within the same `cache_scope`, alongside a manual correction CLI. | `e0da/tau#596` ("Join each one later to what actually happened: the reviewer's verdict, the files a review touched, whether the PR needed tests"). | Automatic outcome harvesting joins matching telemetry records within the same `cache_scope` without cross-scope leakage, and maintainers can append manual ground-truth corrections that supersede prior outcomes. |
| **REQ-5** | Provide idempotent `promote-cases` to turn confirmed outcome-joined telemetry records into CUE `eval_cases` with provenance and zero duplicate case IDs. | `e0da/tau#596` ("turns confirmed outcomes into new labelled `eval_cases`"). | Running `promote-cases` repeatedly over the same confirmed records emits each case ID at most once with source provenance metadata in CUE `eval_cases`. |
| **REQ-6** | Extend existing Quint model `0015-multimodal-parallel-ladder` with `inv_score_center_mad_soundness`, `inv_telemetry_scope_isolation`, and `inv_outcome_join_and_promotion` (with Apalache `NoError` and load-bearing seeded defects) and reconcile classifier/telemetry vocabulary in `schemas/vocabulary.cue` and `GLOSSARY.md`. | `e0da/tau#596` ("reconciles with the glossary and model 0015"); `docs/guides/model-to-ship.md`; `tep-3`. | `quint verify --max-steps=5 --invariant=inv_all` exits `NoError`, every seeded defect violates its target invariant, and `schemas/vocabulary.cue` / `GLOSSARY.md` define all classifier and telemetry terms without colliding with bus `state` or `label`. |

## Precedent

| Source / Precedent | What Was Checked | Key Fact Learned & Design Impact |
| --- | --- | --- |
| **Upstream `OmniJev/OneJev`** (`qev/prompt.py`, `qev/answers.py`, `qev/calibrate.py`) | Direct source inspection | Native `/v1/systemone` supports `noul`, `choice`, and `score` primitives over a shared `state`. Neither `OmniJev/OneJev` nor `typesafe.ai` publishes git-diff truncation guidance, so `tau` keeps full per-file patches intact and does not invent ad-hoc truncation heuristics. |
| **Upstream `OmniJev/Flide`** (`flide/formats/answers.py:21-45`) | Direct source inspection | `score` confidence is `1 - sum(p_i * \|i - mode\|) / uniform_mad` where `center = (k - 1) / 2` and `uniform_mad = sum(\|i - center\| for i in range(k)) / k`. Using `mode` instead of `center` in `uniform_mad` breaks symmetry and inflates confidence on extreme levels. |
| **Upstream Flide Serving Docs** (`docs.flide.org/serving/systemone/`) | Direct documentation inspection | `state` accepts structured JSON objects (not only raw strings), and batching multiple questions over one shared `state` amortizes prefix prefill. Passing `{"file_path", "additions", "deletions", "diff"}` gives the model explicit file metadata alongside the unified diff. |
| **Upstream TypeSafe System One Guidance** (`typesafe.ai`) | Direct guidance inspection | Keep each question single-purpose; give `score` levels concrete observable rubrics; give `choice` options disjoint descriptions plus an explicit `"other"` fallback; do not recalibrate `min_confidence` thresholds until sample count per question is sufficient. |
| **Existing `e0da/tau` Codebase** (`py/tau/domain/classification.py`, `py/tau/domain/pr_classify.py`, `config/classifiers/pr_file_review.cue`, `docs/models/0015-multimodal-parallel-ladder.md`) | Direct source inspection | `score_confidence` previously centered `uniform_mad` at `mode`, `format_pr_review_table` printed `expected_score` (`0..3`) in parentheses next to `risk_label` without `E=`/`c=`, and `pr_file_review.cue` used bare level names (`low`, `moderate`, `high`, `critical`) without rubrics. |

## Glossary & Collision Resolution

| Term | Canonical Meaning in `tau` | Collision Resolved |
| --- | --- | --- |
| `noul`, `choice`, `score` | Native TypeSafe System One question primitives (`schemas/vocabulary.cue`). | Standardized across CUE configs, domain functions, and specs. |
| `abstain` | Closed-set classification verdict emitted when `confidence < min_confidence`. | Distinct from `unavailable` / `wrong_model` transport failures. |
| `calibration` | Measured precision, recall, ECE, and Brier alignment over `eval_cases`. | Distinct from uncalibrated default thresholds. |
| `classification verdict` | Judged output of a classification question (`predicted_label`, `confidence`, `probabilities`). | Qualified per TEP-3 `verdict` primitive (distinct from GitHub `review verdict`). |
| `outcome` | Ground-truth record joined to a classification telemetry record within the same `cache_scope`. | Registered as a `record`-headed term. |
| `question bundle` | Multi-question `/v1/systemone` request evaluated over one shared classification input. | Distinct from `chatgpt` bundle. |
| `classification input` | Structured payload evaluated by a classifier (wire key `state` in `/v1/systemone`). | Keeps `state` reserved for `bus` tracked state (TEP-3). |
| `class label` | Named option in a `choice` or `score` classification task. | Keeps `label` distinct from `bus` labels and GitHub `issue_label`. |

## Telemetry Storage Layout (`cache_scope`-Isolated)

Every classification telemetry record is appended as one JSONL line under the caller's exact `cache_scope` partition:

```text
<state_dir>/tau/telemetry/
  public/
    classifications.jsonl
    outcomes.jsonl
  private/<ring>/
    classifications.jsonl
    outcomes.jsonl
  principal/
    classifications.jsonl
    outcomes.jsonl
```

Private-ring (`private:<ring>`) and `principal` records are never written to or joined against `public/`.

## Requirement -> Gherkin Scenario Map

| Requirement | Gherkin Scenario(s) | Real vs. Harness |
| --- | --- | --- |
| REQ-1 | `Compute symmetric center-MAD score_confidence and render unambiguous E=level/max, c=conf PR table` | Domain unit + PR table formatter |
| REQ-1, REQ-2 | `@live Evaluate pr_file_review held-out eval_cases against live OneJev1.6-9B and report per-question precision, recall, and abstention rate` | Real live server (`TAU_LIVE_SYSTEMONE_URL`) |
| REQ-2 | `@live Classify PR #582 file patches as an illustration against live OneJev1.6-9B with clear expected-level and confidence formatting` | Real live server + real merged PR (`#582`) |
| REQ-3 | `Record classification telemetry in cache_scope-isolated JSONL stores without private-to-public leakage` | Scope-isolation model & store contract |
| REQ-4 | `Join automatic GitHub outcomes strictly within the same cache_scope and allow manual correction overrides` | Outcome-join model & contract |
| REQ-5 | `Promote confirmed outcome-joined records idempotently into CUE eval_cases with provenance` | Idempotent promotion model & contract |
| REQ-6 | `Verify Quint model 0015 invariants with Apalache and reconcile TEP-3 vocabulary in GLOSSARY.md` | Real Apalache + Quint + CUE glossary check |
