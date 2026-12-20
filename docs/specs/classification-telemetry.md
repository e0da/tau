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

This specification defines the OneJev/Flide center-MAD `score_confidence` contract, unambiguous PR classification table display, provisional `pr_file_review.cue` rubrics with held-out evaluation (tagged by evidence tier pending `#598`), `cache_scope`-isolated JSONL classification telemetry, automatic GitHub outcome harvesting and joining, idempotent `promote-cases` promotion into CUE `eval_cases`, and TEP-3 glossary reconciliation (`e0da/tau#596`).

## Sourced Requirements

Every requirement cites a primary source and specifies the concrete user-visible behavior it implies.

| ID | Requirement | Primary Source | User-Visible Behavior |
| --- | --- | --- | --- |
| **REQ-1** | Compute `score_confidence` with TypeSafe/Flide center-MAD (`center = (k - 1) / 2`) matching `flide/formats/answers.py:21-45`, parse concise level names before `:` in `decide_score`, and render `Risk` unambiguously as `<label> (E=<expected>/<max>, c=<confidence>)`. | `OmniJev/Flide` `flide/formats/answers.py:21-45`; `e0da/tau#596` (`#595` live evidence showing `risk` abstaining 16/17 with `0.63..1.67` printed in place of `0..1` confidence). | `score_confidence` is symmetric around `(k - 1) / 2`, matches `flide` to `1e-9` across `k=1..5`, extracts concise `low\|moderate\|high\|critical` labels, and displays `E=<expected>/<max>, c=<conf>` in `tau classify pr` tables. |
| **REQ-2** | Enrich `config/classifiers/pr_file_review.cue` with `[Provisional — awaiting System One class research (#598)]` concrete `score_levels` rubrics, disjoint `change_kind` descriptions (`feature`, `bugfix`, `refactor`, `test`, `docs`, `config`), structured `state` JSON (`file_path`, `additions`, `deletions`, `diff`), and expanded dev + `[held-out]` `eval_cases` while keeping `min_confidence: 0.60` untouched per `#596` Stage 1 amendment while `n < 20`. | `[OneJev-native]` `OmniJev/OneJev` (`qev/prompt.py`, `qev/llamacpp.py`) & `OmniJev/Flide` (`flide/formats/answers.py:21-45`); `[Jev-API-compat — hypothesis on OneJev]` `typesafe.ai` System One docs; `[Provisional — awaiting System One class research (#598)]` `e0da/tau#596` & `#598`. | `tau classify pr` sends structured `state` JSON per file patch, evaluates `pr_file_review` rubrics with explicit evidence-tier provenance, and reports per-question dev vs `[held-out]` selective precision, overall accuracy, raw accuracy, abstention rate, and true-probability ECE and Brier score against live `OneJev1.6-9B`. |
| **REQ-3** | Automatically record every classification in `cache_scope`-isolated append-only JSONL telemetry (`public`, `private:<ring>`, `principal`) with content hash, task, question, model, raw distribution, confidence, route, and timestamp. | `e0da/tau#596` (maintainer direction 2026-12-19: "accumulate telemetry so we can use it as data, input to a process to help improve it"); `model-0014-classifier-ladder` cache-scope isolation. | Every classification appends one typed JSONL record under `<state_dir>/tau/telemetry/{public,private/<ring>,principal}/`; private-ring and principal records never land in the `public` store. |
| **REQ-4** | Harvest automatic GitHub outcomes (review verdict, touched files, merged test presence) and join them to matching `(pr_head, file_path, task_name)` or `(content_hash, task_name)` records strictly within the same `cache_scope`, alongside a manual correction CLI. | `e0da/tau#596` ("Join each one later to what actually happened: the reviewer's verdict, the files a review touched, whether the PR needed tests"). | Automatic outcome harvesting joins matching telemetry records within the same `cache_scope` without cross-scope leakage, and maintainers can append manual ground-truth corrections that supersede prior outcomes. |
| **REQ-5** | Provide idempotent `promote-cases` to turn confirmed outcome-joined telemetry records into CUE `eval_cases` with provenance and zero duplicate case IDs. | `e0da/tau#596` ("turns confirmed outcomes into new labelled `eval_cases`"). | Running `promote-cases` repeatedly over the same confirmed records emits each case ID at most once with source provenance metadata in CUE `eval_cases`. |
| **REQ-6** | Extend existing Quint model `0015-multimodal-parallel-ladder` with `inv_score_center_mad_soundness`, `inv_telemetry_scope_isolation`, and `inv_outcome_join_and_promotion` (with Apalache `NoError` and load-bearing seeded defects) and reconcile classifier/telemetry vocabulary in `schemas/vocabulary.cue` and `GLOSSARY.md`. | `e0da/tau#596` ("reconciles with the glossary and model 0015"); `docs/guides/model-to-ship.md`; `tep-3`. | `quint verify --max-steps=5 --invariant=inv_all` exits `NoError`, every seeded defect violates its target invariant, and `schemas/vocabulary.cue` / `GLOSSARY.md` define all classifier and telemetry terms without colliding with bus `state` or `label`. |

## Precedent

Every rubric, serving, and calibration claim below is tagged by its exact evidence tier (`#598` provenance discipline):

- **`[OneJev-native]`** — verified directly in `OmniJev/OneJev` code/training sample & `OmniJev/Flide`.
- **`[Jev-API-compat — hypothesis on OneJev]`** — documented for `typesafe.ai` System One (proprietary sibling API); treated as an empirical hypothesis on OneJev, never as a OneJev-native fact.
- **`[Provisional — awaiting System One class research (#598)]`** — current `tau` choices held pending `#598` class research and accumulated telemetry (`n >= 20`).

| Source / Precedent | Evidence Tier & What Was Checked | Key Fact Learned & Design Impact |
| --- | --- | --- |
| **Upstream `OmniJev/OneJev`** (`qev/prompt.py`, `qev/llamacpp.py`, `OneJev-Data` training sample) | `[OneJev-native]` Direct source & training sample inspection | `qev/prompt.py` renders ALL `score` levels together in ONE prompt as `A. level 0: ...`..`D. level 3: ...` and picks one answer letter. All 20 `score` questions in `OneJev-Data`'s training sample use full-sentence situation descriptions per level. `qev/llamacpp.py` holds `self._lock` per HTTP request (`qev serve --gguf`), so concurrency inside one process comes from multiple questions per request across `llama-server` slots, not concurrent single-question requests. `qev` exposes `?debug=1` (`allowed_mass` on answer letters) and `?debias=N` (averaging across cyclic-shifted option orders). No OneJev 1.6 checkpoint ships `calibration.json` or published ECE. |
| **Upstream `OmniJev/Flide`** (`flide/formats/answers.py:21-45`) | `[OneJev-native]` Direct source inspection | `confidence` is **concentration** (`choice`: uniform-rescaled peak; `score`: center-MAD around `center = (k - 1) / 2`), **NOT** `P(correct)`. Using `mode` instead of `center` in `uniform_mad` breaks symmetry and inflates confidence on extreme levels. OneJev never abstains — abstention is `tau`'s threshold layer. |
| **Upstream Flide Serving Docs** (`docs.flide.org/serving/systemone/`) | `[OneJev-native]` Direct documentation inspection | `state` accepts structured JSON objects (not only raw strings), and batching multiple questions over one shared `state` amortizes prefix prefill. Passing `{"file_path", "additions", "deletions", "diff"}` gives the model explicit file metadata alongside the unified diff. |
| **Upstream TypeSafe System One Docs** (`typesafe.ai`) | `[Jev-API-compat — hypothesis on OneJev]` Proprietary sibling API documentation | Two explicit contradictions with OneJev's code: (1) TypeSafe Jev describes scoring levels separately, whereas OneJev renders all levels in one prompt (`qev/prompt.py`); (2) TypeSafe Jev threshold heuristics (`0.7`/`0.3`, `0.67`, `0.93`) are hypotheses to test empirically on OneJev, never accepted as OneJev-native facts. |
| **`config/classifiers/pr_file_review.cue` & `#598` open questions** | `[Provisional — awaiting System One class research (#598)]` Current `tau` config | `config/classifiers/pr_file_review.cue`'s current rubric text and `min_confidence: 0.60` (kept untouched per `#596` Stage 1 amendment while `n < 20`) are provisional pending System One class research (`#598`) and accumulated telemetry. No published guidance exists for presenting git diffs/paths, model size, quantization, or few-shot examples on OneJev. |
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
| `decision graph` | Directed graph of small reliable `decision node`s connected by `decision edge`s to terminal decisions or human review. | Distinct from `rung` (a model tier on the ladder) and `route` (the terminal disposition). |
| `decision node` | One unit of decision work: a single System One question (`question_id`), deterministic check, or heuristic. | Distinct from `rung` (ladder stage). |
| `decision edge` | Transition out of a `decision node` chosen by answer and confidence toward the next node, a terminal decision, or human review. | Distinct from `route` (final verdict disposition). |

## Decision Graph & Single-Question Reliability

- **One question is the unit of reliability:** The unit of work, telemetry, calibration, and configuration search is **one question** (`question_id`). Each question is made reliable on its own — with its own `eval_cases`, calibration, `min_confidence` threshold, and reliability bar — before scaling.
- **Decompose complex decisions into a decision graph:** Complex decisions decompose into a **decision graph** of small, reliable **decision nodes** (each a single System One question, deterministic check, or heuristic) connected by **decision edges** (chosen by answer and confidence) to terminal decisions or human review. Today's ladder (a line) and per-file question bundle (one call) are the two simplest cases; shared-state prefill makes repeat calls at later nodes cheap.
- **Local-first configuration search:** Configuration search tunes small parts — each question's wording, options, and threshold first, then graph structure — scoring each node on its own.
- **Next-peel target:** Decompose composite `risk` (which abstains ~40% on held-out data) into atomic yes/no (`noul`) questions plus a deterministic combiner, and benchmark head-to-head against the single `risk` question on the same held-out cases.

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

## Rework Outcome Harvester (RA-SZZ, Pre-Fix SHA Binding, Right-Censoring)

To harvest non-proxy file-level `risk` outcomes from GitHub PR history without human annotation (`e0da/tau#601`), `derive_rework_outcomes` implements three positive rework signals plus right-censored clean negatives, formally specified in `model-0019-rework-outcome-harvesting` (`e0da/tau#615` carries the Quint model):

1. **`post_review_blocker_fix` (intra-PR rework, pre-fix SHA binding):** When a PR receives a `REQUEST_CHANGES` review at commit `reviewed_sha` (`review.commit.oid`) and a subsequent substantive commit modifies a file, the positive `high` outcome is bound to **`reviewed_sha`** (the pre-fix commit SHA) — never the post-fix head or squashed merge SHA.
2. **`post_merge_fix_or_revert` (post-merge rework, RA-SZZ filtered):** When a subsequent substantive `fix:` PR or revert touches the same file within `maturity_days = 14` of an earlier merged PR, the earlier merged PR's SHA is labeled `high`.
3. **`linked_miss_issue`:** When a `miss`-labelled issue created after a PR's merge (`createdAt > mergedAt`) links to that PR, the substantive code files touched by that PR are labeled `high` against the PR's SHA.
4. **Deterministic signal precedence (`inv_precedence_deterministic`):** Each `(pr_head_sha, file_path)` emits at most one outcome, ranked `linked_miss_issue` (4) > `post_review_blocker_fix` (3) > `post_merge_fix_or_revert` (2) > `github_review` clean matured (1).
5. **RA-SZZ cosmetic-churn filtering (Herbold et al. / Xia et al.):** `is_cosmetic_churn(path, diff_hunk, commit_message)` filters out non-substantive rework before emitting positive outcomes:
   - Docs-only / markdown / static metadata paths (`.md`, `.rst`, `.txt`, etc.)
   - Lint-only, formatting-only, typo, or PR-body fix commits (e.g., `fix(lint):`, `ruff`, `format`, `typo`, `PR body`)
   - Whitespace-only or comment-only diff hunks (where added/removed lines differ only in whitespace or comment lines)
6. **Right-censoring (`maturity_days = 14`):** Clean merged PRs younger than `maturity_days` relative to `now` are treated as `"unmatured"` and skipped — never falsely emitted as confirmed clean `low` negatives until `age_days >= maturity_days`.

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
