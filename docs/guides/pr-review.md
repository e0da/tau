---
id: guide-pr-review
kind: guide
status: active
title: AI-Driven Pull Request Review Standard
applies_to: repo
depends_on:
  - guide-git-and-github
  - standard-defensive-code
  - standard-testing-and-ci
---

# AI-Driven PR Review Standard

> Terms updated by TEP-3 (#209): human owner → maintainer.

Deterministic gates catch mechanical errors; AI review catches intent drift, boundary erosion, and logic bugs.

## Route the review

Run `tau pr check <pr> --repo <owner/repo> --attack-lenses --json` on the live draft before assigning reviewers and again when the head changes. Pin the brief to the GitHub head SHA and include the routed tier, required lenses, PR body, and driving spec. The [review routing standard](../standards/adversarial-review-and-stack.md#1-four-stage-heterogeneous-review-decision-graph) defines the tier and trust-boundary rules. Tier 1 uses Axes 1 and 2. Tier 2 also requires Axis 3 and the routed specialists. File the [required falsification evidence](../standards/adversarial-review-and-stack.md#3-mandatory-falsification-evidence-rule) with the verdict.

Before assigning review, check the live body against the [PR template](../../.github/PULL_REQUEST_TEMPLATE.md). Fill Summary, the repository boundary and applicable Red/Green evidence in Verification, Defenses with locations and requirements (or `none added`), and Principles Cited. Reviewers judge the evidence and its fit to the change. CI and review can proceed in parallel once their inputs are available.

## Core Rules

1. **Independent Reviewer Context:** Never rely on the authoring agent session as the sole reviewer (avoids *agreeableness bias*). Run review in a fresh, independent context (or different model) inspecting the **live PR body**, **all PR comments**, **any diff changes since the last review**, and the driving ADR/spec cold. Submit the review from the shared reviewer App, never from the PR author's account, pinned to the exact head SHA (`commit_id`), with the reviewer named on the body's first line (`Reviewer: <model>`) and a fresh `tau.verdict_record.v1` block (`pr_body_sha256` matching the live PR body):
   - **`three_principal` mode (Model 0023):** Publish an approving review via `tau pr review create --event APPROVE --check-run`, which posts **both** an exact-head native `COMMENT` PR timeline review and the pinned `tau / review` Check Run (`conclusion=success`) carrying the same validated review body and `tau.verdict_record.v1`. Native GitHub `APPROVED` is strictly reserved for the maintainer (`inv_human_sovereignty`). Check-run-only `tau / review` with no matching visible native `COMMENT` review is rejected by `tau pr ready` and `pr-ready-guard`. Blocking verdicts use `--event REQUEST_CHANGES --check-run`.
   - **`review_quorum` mode (Model 0026):** Publish an approving review via `tau pr review create --event APPROVE` (native GitHub `APPROVE` PR review as `group.tier_1` carrying `tau.verdict_record.v1`), while `tau / policy` and `required_approving_review_count >= 2` enforce human merge sovereignty. Blocking verdicts use `--event REQUEST_CHANGES`.
2. **Deterministic Gates First:** Do not spend review attention on formatting, imports, types, or secrets. Those belong in `lefthook` and CI. CI owns check results (TEP-1 REQ-1): the reviewer treats green required checks as established and never reruns the suite, lint, types or `mise run check`. A red check is reported, not re-diagnosed. The reviewer runs a command only to probe one specific claim no check covers, such as whether a new test fails without the fix, and names that claim in the review. A review brief asks for judgment on the diff (design, correctness, naming, test quality, fit with the TEPs), never for check runs.
3. **Harvest Every Note:** A non-blocking note is filed as an issue labelled `nit`, linked to its PR, and never left only in a review or a chat.
4. **Three-Axis Review & Structured Verdict Record (#535, #668):**
   - **Axis 1 — Spec & Intent Alignment:** Does the diff deliver the stated outcome without unsolicited scope expansion? Are the stack's branches properly scoped (≤200–300 lines of logic, refactoring separated from features)?
   - **Requirement Provenance (No WIP-as-Truth):** Any behavior-aligning change resolving a discrepancy between two layers (for example, a database constraint vs. application validation, or a schema vs. a handler) must cite an authoritative requirement or recorded decision (ADR, TEP, or spec). If the only cited source is a project-internal WIP artifact, an unapproved engineering default, or an open product question, issue `REQUEST_CHANGES` as a **Blocker**, record the divergence under the open decision, and hold behavioral alignment until decided rather than aligning one WIP artifact to another.
   - **Axis 2 — Standards & Deep Correctness:** Verify hexagonal boundaries, audit the PR's **Defenses** section (cut any unrequested catch, guard, default, optional, or fallback), check deep-module cohesion, verify Red→Green evidence, and check the public-repo boundary (`tau` must never contain any overlay's names, internals or secrets; an overlay may supply its own deny-list, since tau can't know those names; the hook is planned, ADR-0001 rule 3).
   - **Axis 3 — Adversarial Red-Team Attack Lenses (#668):** Run `tau pr check <pr> --attack-lenses` to determine required lenses and tier. Every required lens must carry concrete falsification evidence validated by `tau.domain.attack_lenses.validate_falsification_evidence` inside a head-bound `tau.verdict_record.v1` block (`schemas/verdict_record.cue`, #535) before posting a green `tau / review` check run or passing Ready/merge.
   - **Pre-`APPROVE` Completeness Checklist:** Before issuing `APPROVE`, explicitly verify:
     1. **PR template completeness:** The live PR body opens with `As a **...**, I can **...**, so that **...**.` (sentence-case boilerplate, bold slot contents, no ALL CAPS, no `"I want"`) and includes substantive `## Summary`, `## Verification`, `## Defenses`, and `## Principles Cited` sections matching `.github/PULL_REQUEST_TEMPLATE.md`.
     2. **`model-to-ship.md` procedure evidence:** Non-trivial changes cite their driving model/invariants (or property tests), BDD spec (`Given/When/Then`), observed Red→Green test evidence, and cited engineering principles per `docs/guides/model-to-ship.md`. If any of these are missing or fabricated, issue `REQUEST_CHANGES` as a **Blocker**.
5. **High-Precision Findings Only:**
   - Every finding cites `path:line`, names the concrete failure mode or violated invariant, and is ranked strictly as **Blocker** (must fix before merge) or **Note** (filed as a `nit` issue, rule 3).
   - Drop style nitpicks and speculative refactors—low-precision noise degrades trust.
6. **Human-on-the-Loop Escalation:** Escalate architectural trade-offs, irreversible changes, and unresolved blockers to the maintainer.
7. **Corrective Actions for Misses:** When a review catches a recurring mechanical bug class, convert it into a lint, boundary, or `ast-grep` rule in a follow-up branch.

## Causal Code Path Before Flake Fix

Before writing the first flake fix (or reviewing a flake-fix PR), the author must read the code and name the exact **causal code path** — the specific file, function or symbol, and state-machine interleaving — and explain why it races to produce the bad state.

- **No speculative first fixes:** Never guess with retries, arbitrary sleeps, or repeat-run counts as proof. Probabilistic passes do not prove a race is fixed.
- **Deterministic Red→Green proof:** Pair the named causal code path with a deterministic forced-interleaving reproduction (Red without the fix, Green with the fix) and run it once, matching `FLAKE_FIX_PROOF_TEMPLATE` in `py/tau/domain/pr_gate.py`:
  1. Classify the race.
  2. Name the causal code path (file, function/symbol, and interleaving).
  3. Force the interleaving with a deterministic Red→Green test.
  4. Run once.
- **Review gate:** If a flake-fix PR omits the named causal code path or substitutes retries, sleeps, or repeat-run counts for a deterministic forced-interleaving repro, issue `REQUEST_CHANGES` as a **Blocker**.

## Model-First & Central-State Persistence

Stateful or persisted features must be designed and stored through Tau's shared architecture before code is written:

- **Model and reconcile vocabulary first (#411, #529):** Before building a stateful or persisted feature, define its schema and invariants in `schemas/` or Quint and reconcile its terms with `GLOSSARY.md` and `schemas/vocabulary.cue`.
- **Use central persistence adapters (#532, #676):** Route persisted state through Tau's central store, bus-KV, or issue-backed persistence adapters. Never introduce ad-hoc repo-local `.tau/*.json` or `.tau/*.jsonl` state files, and keep `py/tau/domain/**` 100% zero-I/O without direct filesystem writes in unallowlisted `py/tau/app/**` modules.
- **Review gate:** If a PR adds persisted state without a model/schema and vocabulary reconciliation, introduces repo-local `.tau/*.json` or `.tau/*.jsonl` state files, or adds unallowlisted direct filesystem writes, issue `REQUEST_CHANGES` as a **Blocker**.

## Posting Verdicts as the Review App

Reviewers submit verdicts through `tau pr review create`, which authenticates exclusively with a control-plane broker-minted review App installation token and never falls back to personal `gh` credentials:

- **Configuration (`broker.url` + `broker.review_bearer_token`):** Configure `broker.url` (`TAU_BROKER_URL`) and `broker.review_bearer_token` (`TAU_BROKER_REVIEW_BEARER_TOKEN`) in the host or overlay `tau` config. `broker.review_bearer_token` is required for review tokens and never falls back to `broker.bearer_token` or journal credentials.
- **Fail-closed behavior:** If `broker.url` is unset, `tau pr review create` prints an error to stderr and exits with code `6` (`AUTH_REQUIRED_EXIT`). If `broker.review_bearer_token` is missing or the broker denies/fails the request, `gh_app.review_token()` raises `BrokerHttpError` and `tau pr review create` prints `ERROR: ...` to stderr and exits with code `1`.
- **Reviewer attribution:** Approving review bodies start with a plain `Reviewer: <model>` line naming the same reviewer as the structured verdict. Tau validates this before posting the review or check.
- **Pinned submission examples:**
  - In `three_principal` mode (publishes both the exact-head native `COMMENT` PR timeline review and the `tau / review` Check Run with the same `tau.verdict_record.v1` body; native `APPROVED` stays reserved for the maintainer):
    ```sh
    tau pr review create \
      --repo e0da/tau \
      --pr 420 \
      --commit-id <40-char-head-sha> \
      --event APPROVE \
      --check-run \
      --body-file /path/to/review-with-verdict-record.md
    ```
  - In `review_quorum` mode (publishes an exact-head native `APPROVE` PR review as `group.tier_1`):
    ```sh
    tau pr review create \
      --repo e0da/tau \
      --pr 420 \
      --commit-id <40-char-head-sha> \
      --event APPROVE \
      --body-file /path/to/review-with-verdict-record.md
    ```
