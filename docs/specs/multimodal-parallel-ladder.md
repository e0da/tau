---
id: spec-multimodal-parallel-ladder
kind: spec
status: active
title: Multimodal Parallel Classifier Ladder and Stage-Substance Gate Specification
applies_to: py
depends_on:
  - tep-2
  - tep-4
  - model-0015-multimodal-parallel-ladder
evidence:
  - docs/specs/multimodal-parallel-ladder.feature
  - docs/specs/stage-substance-gate.feature
---

# Spec: Multimodal Parallel Classifier Ladder and Stage-Substance Gate

`tau classify`, `tau gate ladder`, `tau pr ready`, and `tau spine check` provide a native OneJev `POST /v1/systemone` multimodal classification runtime (`e0da/tau#583`), a bounded parallel per-file PR classification workflow (`mise run classify:demo <pr>`), a generic TEP-8 `inference_server` role (`qev serve --gguf`), a deterministic UI visual-evidence gate (`e0da/tau#577`), an advisory multimodal vision rung (`screenshot_caption`), and a mechanical Stage 1/Stage 3 substance gate (`e0da/tau#584`).

## Sourced Requirements

Every requirement cites a primary source and specifies the concrete user-visible behavior it implies.

| ID | Requirement | Primary Source | User-Visible Behavior |
| --- | --- | --- | --- |
| **REQ-1** | Speak OneJev's native TypeSafe System One API (`POST /v1/systemone`) with `state`, optional `media` (`<image:N>`), and `questions`. | `OmniJev/OneJev` README & `qev/schema.py`; `OmniJev/Flide` `flide/formats/schema.py`; `#507` acceptance criterion ("`tau` CLI actions run end-to-end against local `OneJev`"). | `tau classify` and `tau gate ladder` POST valid `/v1/systemone` JSON payloads to a running `qev serve` or `flide serve` server and parse calibrated responses with zero invented endpoints. |
| **REQ-2** | Support all three native OneJev question primitives (`noul`, `choice`, `score`) in `schemas/classification.cue`, domain contracts, and adapter. | `OmniJev/OneJev` `qev/prompt.py` & `qev/answers.py`; `OmniJev/Flide` `flide/formats/answers.py` (TypeSafe `noul`, `choice`, `score` confidence formulas). | Authors declare `kind: "noul" \| "choice" \| "score"` in CUE task specs; `tau classify` returns `p_yes` for `noul`, per-option probabilities + uniform-rescaled confidence for `choice`, and expected level + MAD confidence for `score`. |
| **REQ-3** | Evaluate multiple questions over one shared `state` (and `media`) in a single `/v1/systemone` request, preserving declared question order. | `OmniJev/OneJev` `qev/llamacpp.py` (`_prefill` + pinned `id_slot` batched branches); `OmniJev/Flide` exact state forking; maintainer 2026-12-19 direction on OneJev leverage. | `tau gate ladder` bundles all classifier questions for an artifact into one `/v1/systemone` request (one shared state prefill), returning per-question verdicts in exact declared config order. |
| **REQ-4** | Verify served model identity via `GET /v1/models` before classifying; fail closed when unreachable or mismatched. | `OmniJev/Flide` & `qev/server.py` `GET /v1/models` contract; `#554` fail-closed gate principle. | When `expected_model` is pinned and `GET /v1/models` is unreachable or serves a different model, the rung reports `unavailable` / `wrong_model` and never claims passed or silently classifies on another model. |
| **REQ-5** | Run multi-item batch evaluation with bounded concurrency (`max_concurrency >= 1`) while preserving deterministic input order. | Maintainer 2026-12-19 direction ("parallel rungs"); `#554` deterministic gate output invariant. | Evaluating N fixtures or files executes at most `max_concurrency` requests in flight and emits results in exact input order regardless of completion order. |
| **REQ-6** | Provide a generic TEP-8 host role `hosts/roles/inference_server/` serving `qev serve --gguf` parameterized purely by overlay data. | TEP-8 (`docs/specs/hosts-as-desired-state.md`, `hosts/roles/` conventions, `retries: 0`); `OmniJev/OneJev` `qev serve --gguf` (text + image support on Apple Silicon where `Flide` MLX is currently text-only). | An overlay applies `inference_server` with host/port/GGUF repo/quant/ctx/slots to stand up `POST /v1/systemone` (`text` + `image`) with `mise run inference:serve` and a `/v1/models` health check; `tau` stays 100% host-name-free. |
| **REQ-7** | Ship an advisory multimodal vision task `config/classifiers/screenshot_caption.cue` (`noul`) with real labelled screenshot fixtures wired into `config/ladder/default.cue`. | `#577` visual-evidence miss; `#581` non-test `production_instances` rule; `#554` >=0.95 precision & recall promotion floor. | `screenshot_caption` evaluates real PNG screenshots from `docs/assets/dashboard-demo/` paired with matching and mismatched captions; stays strictly advisory (`blocking: false`) until measured precision >= 0.95 and recall >= 0.95. |
| **REQ-8** | Enforce inline visual evidence in `tau pr ready` for PRs touching UI files (`#577`). | `#577` (`miss(pr): UI PRs can pass tau pr ready without inline visual evidence in PR body`); `#411` evidence standard. | `tau pr ready` refuses any PR touching UI paths (LiveView templates/views, web components, HTML/CSS surfaces) whose body lacks inline image/video evidence (`![...](...)`, `<img`, `<video`). |
| **REQ-9** | Measure and record real precision, recall, calibration (ECE/Brier), and latency live against `qev serve` across OneJev 1.6 model sizes (4B, 9B, 27B) on real fixtures. | `#507` live local OneJev acceptance box; `#584` real-system proof requirement; walking-skeleton policy (benchmark one multimodal tier first before deciding any escalation tier). | Running the `@live` suite against `TAU_LIVE_SYSTEMONE_URL` prints measured precision, recall, ECE/Brier, and per-request latency for `scope_hedging` (16 cases) and `screenshot_caption` (real PNG fixtures). |
| **REQ-10** | Enforce stage substance mechanically (`#584`): Grill/Spec requirements must cite sources, every requirement must map to a Gherkin scenario, >=1 scenario must exercise the real system (no fake-only features), and `## Precedent` must be populated. | `#584` (`Model-to-ship stages checked form, not substance`); maintainer quote 2026-12-19 ("this should be spec and requirement and behavior driven, so the failure indicates some kind of process failure or misunderstanding"). | `tau spine check` fails RED on stack `#574`'s original artifacts (unsourced requirements + fake-only scenarios) and passes GREEN on `#583`'s amended artifacts; stage checkers record two written answers ("none" unsourced, "named" real-system scenario). |
| **REQ-11** | Split a real PR or unified diff per file patch, ask a multi-question `/v1/systemone` bundle per file in parallel (`change_kind`, `needs_test`, `risk`), leverage the answers to route abstained/low-confidence/high-risk files to human review, and ship `mise run classify:demo <pr>`. | Maintainer 2026-12-19 quote ("show patches/files/some prepared context and get classification and leverage it. and bonus if we can do it in parallel"). | `tau classify pr <pr>` (and `mise run classify:demo <pr>`) runs bounded parallel multi-question `/v1/systemone` bundles across every changed file patch, prints a per-file classification and routing table, and flags abstained, low-confidence, or high-risk files for human review. |

## Precedent

| Source / Precedent | What Was Checked | Key Fact Learned & Design Impact |
| --- | --- | --- |
| **Upstream `OmniJev/OneJev`** (`qev/prompt.py`, `qev/llamacpp.py`, `qev/answers.py`, `qev/calibrate.py`, `qev/cli.py`) | Direct source inspection | Native API is `POST /v1/systemone` (`noul`, `choice`, `score`, `media` `<image:N>`). `qev serve --gguf` wraps `llama-server` with exact `qev-labels-v2` prompts, tokenizer verification, shared-state prefix prefill pinned to `id_slot`, batched `/completion`, `logit_bias` fallback, debiasing, and `calibration.json` temperature scaling. Supports **text + images** on Apple Silicon Metal. |
| **Upstream `OmniJev/Flide`** (`flide/apple/engine.py`, `flide/formats/schema.py`, `plugins/flide_onejev/`) | Direct source inspection | Flide v0.2.5 implements exact state forking over `/v1/systemone` and has an Apple Silicon MLX backend (`qwen35`, `lfm2`, `lfm3`), **but `flide/apple/engine.py` `_text_only` currently refuses images/video on macOS with HTTP 422**. Therefore `qev serve --gguf` is the right Mac server for multimodal text+image today, while speaking `/v1/systemone` keeps `tau` 100% compatible with `flide serve` on GPU hosts or once MLX vision lands. |
| **Upstream Hugging Face Model Cards** (`OneJev1.6-0.8B/4B/9B/27B`, `OneJev1.7g-31B-GGUF`) | Direct card + `decision_config.json` inspection | Decision Index 0.3 scores: `1.6-0.8B` (48.82), `1.6-4B` (62.01), `1.6-9B` (65.31), `1.6-27B` (69.49 — all multimodal); `1.7g-31B` (71.82 native / 71.50 Q4_K_M — Gemma 4, text-only, `flide-template-v1`). Benchmark `1.6-4B` vs `9B` vs `27B` live on our fixtures first. |
| **Owner-wide code search (`gh search code --owner e0da`)** | Searched `onejev`, `llama-server`, `flide` across all owner repositories | Found an earlier private classification spike using raw `llama-server` `/v1/chat/completions` with an ad-hoc `[A]`/`[B]` prompt and `top_logprobs: 20`. Compared byte-for-byte against `qev/prompt.py`: the ad-hoc prompt omitted `SYSTEM_PROMPT`, used `[A]` instead of `A. name: desc`, lacked `noul`/`score`, lacked shared-state multi-question batching, and lacked `logit_bias` fallback. Replaced cleanly by native `/v1/systemone` via `qev serve`. |
| **Overlay source library** | Checked model-card source record (`OneJev1.6-0.8B`) and verification probe story | Confirmed original design intent was always TypeSafe `/v1/systemone` (`noul`, `choice`, `score`) measuring real agreement and latency against frozen ground-truth fixtures. |
| **Live inference host probe** | Probed running `llama-server` `/props` and processes on the inference host | The inference host currently runs v1 `OneJev-4B` (`Q4_K_M`, 4 slots, `-c 8192` -> 2k/slot) via raw `llama-server`; 128 GB unified memory easily fits `OneJev1.6-4B`/`9B`/`27B` `Q8_0` under `qev serve`. |
| **Existing `e0da/tau` codebase** | `schemas/classification.cue`, `config/classifiers/scope_hedging.cue`, `py/tau/domain/{spine_gate,pr_gate,maturity}.py`, `hosts/roles/`, `docs/assets/dashboard-demo/*.png` | `#582` already ships CUE schema-validated task/ladder loading and `#581` non-test `production_instances` enforcement; `docs/assets/dashboard-demo/` already holds 7 real Playwright ARIA screenshots usable as real vision fixtures. |

## Requirement -> Gherkin Scenario Map

| Requirement | Gherkin Scenario(s) | Real vs. Harness |
| --- | --- | --- |
| REQ-1, REQ-2 | `Evaluate noul, choice, and score questions over /v1/systemone` | Contract harness + `@live` |
| REQ-1, REQ-3, REQ-9 | `@live Classify real PR scope-hedging fixtures in a multi-question /v1/systemone bundle against live qev serve` | Real live server (`TAU_LIVE_SYSTEMONE_URL`) |
| REQ-1, REQ-7, REQ-9 | `@live Evaluate real dashboard PNG screenshot and caption via multimodal /v1/systemone` | Real live server + real PNG files |
| REQ-4 | `Refuse classification when GET /v1/models is unreachable or serves a different model than expected_model` | Local HTTP test server + contract harness |
| REQ-5 | `Batch evaluation bounds in-flight requests to max_concurrency and preserves input order` | Deterministic concurrent test server |
| REQ-6 | `TEP-8 inference_server role renders qev serve command and verifies /v1/models without overlay names` | Role schema + dry-run / host plan check |
| REQ-7 | `Advisory screenshot_caption rung remains non-blocking below 0.95 precision/recall and promotes only when both bars pass` | Domain + real CUE fixture loader |
| REQ-8 | `tau pr ready rejects UI PR without inline visual evidence and accepts UI PR with inline screenshot or video` | `pr_gate` BDD suite |
| REQ-10 | `tau spine check fails RED on stack #574 unsourced/fake-only artifacts and passes GREEN on #583 artifacts` | Real repo artifact replay (RED-GREEN) |
| REQ-3, REQ-5, REQ-11 | `@live Classify each file patch of a real merged tau PR in parallel and route low-confidence files to review` | Real live server + real merged PR (`#582`) |

## Architecture & Decisions

1. **Native `POST /v1/systemone` Contract (`REQ-1`, `REQ-2`, `REQ-3`):**
   - `py/tau/adapters/classifier/onejev.py` speaks OneJev's native `POST /v1/systemone` endpoint with `state`, optional `media` (`<image:N>`), and `questions` (`noul`, `choice`, `score`).
   - Multi-question bundles share a single state prefill and return verdicts in exact declared question order.
2. **Model-Identity Fail-Closed Check (`REQ-4`):**
   - When `expected_model` is configured, the adapter queries `GET /v1/models` before classifying and returns `unavailable` (unreachable) or `wrong_model` (mismatch) without ever reporting `passed`.
3. **Bounded Parallel Per-File PR Classification (`REQ-5`, `REQ-11`):**
   - `tau classify pr <pr>` and `mise run classify:demo <pr>` split a PR diff into per-file patches, execute multi-question `/v1/systemone` bundles (`change_kind`, `needs_test`, `risk`) with `in_flight <= max_concurrency`, emit results in exact input file order, and route abstained, low-confidence, or high-risk files to human review.
4. **Generic TEP-8 `inference_server` Role (`REQ-6`):**
   - `hosts/roles/inference_server/` provisions `qev serve --gguf` parameterized exclusively by overlay data (host, port, model repo, quant, context window, parallel slots), keeping `tau` free of host or overlay names.
5. **UI Visual-Evidence Gate & Advisory Vision Rung (`REQ-7`, `REQ-8`, `REQ-9`):**
   - `py/tau/domain/pr_gate.py` enforces inline image/video evidence in PR bodies for PRs touching UI paths (`#577`).
   - `config/classifiers/screenshot_caption.cue` evaluates real PNG screenshots from `docs/assets/dashboard-demo/` and stays strictly advisory (`blocking: false`) unless calibrated with both measured precision `>= 0.95` and recall `>= 0.95`.
6. **Mechanical Stage-Substance Gate (`REQ-10`, `#584`):**
   - `py/tau/domain/spine_gate.py` (`evaluate_stage_substance`, `format_stage_substance_report`) and `tau spine check --spec <path> --feature <path> [--json]` verify sourced requirements, populated `## Precedent`, 100% requirement-to-scenario mapping, and `>= 1` real-system (`@live` / `@real-system`) scenario.
