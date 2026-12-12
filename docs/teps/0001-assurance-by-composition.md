---
id: tep-0001
kind: tep
status: draft
title: Assurance by Composition
applies_to: repo
depends_on:
  - tep-0000
  - adr-0003
  - model-0005-causal-graph
  - standard-testing-and-ci
  - guide-model-to-ship
occurrences:
  - date: 2026-12-06
    ref: docs/retros/0001-bootstrap-retro.md
    note: High domain coverage while the gh, git-release and CLI adapters had no tests; no owner for adapter guarantees.
  - date: 2026-12-06
    ref: docs/retros/0005-flat-py-tau-and-release-build-retro.md
    note: Vacuous Z3 proofs passed until review; models had no non-vacuity owner.
  - date: 2026-12-09
    ref: an overlay's content-keyed commit and push gate (measured downstream)
    note: "Keying every check (lint, typecheck, lock and each test module) by the hashes of its input closure made a push after a hooked commit run nothing, and a one-package change run 20 of 50 checks. A full mutation run on a loaded 16-core machine was dominated by system time and waiting, not test CPU: 669 s wall for 61 s of CPU in one suite run, and system time above user time in mutation runs."
  - date: 2026-12-10
    ref: https://github.com/e0da/tau/pull/136
    note: The gh fake returned its own view_pr dict and the real adapter cast gh JSON, so a base-SHA bug passed every test.
  - date: 2026-12-10
    ref: tep-0001 branch, local commit 1af5516 (docs only)
    note: The pre-commit hook ran the whole check for a docs-only commit; its test stage took 444 s, over the 300 s T1 limit. Measured before the temp-root fix, while the shared root was still being cleared; a pre-fix data point, not a baseline.
  - date: 2026-12-10
    ref: tep-0002 branch, local docs-only commit (lefthook summary)
    note: A docs-only commit's pre-commit repo-check took 480 s; gitleaks took 0.65 s. Also before the temp-root fix; a pre-fix data point, not a baseline.
check: py/tests/test_architecture.py::test_every_fake_has_a_contract_suite
glossary:
  - term: Guarantee
    definition: A property an artifact must have, catalogued with an id (G-, C-, OV-) in TEP-0001.
  - term: Owner
    definition: The rung and tier that establish a guarantee. Every other rung and tier assumes it.
  - term: Rung
    definition: "A step of the evidence ladder: schema and type, lint, model, test, mutation, integration, judged."
  - term: Tier
    definition: "When evidence runs: T1 commit, T2 change, T3 merge, T4 nightly, T5 release, each with a time budget."
  - term: Budget parameter
    definition: A named, tunable time limit with a starting value, in schemas/assurance.cue. A TEP-0002 default bounded by its starting value, so overlays may only tighten it.
  - term: Deferral
    definition: Work a change selects that won't fit its tier's budget, recorded as deferred to a named later tier.
  - term: Telemetry store
    definition: Immutable JSONL files of run records and verdict records, partitioned by kind, date and host, synced by copy to a store the owner controls, and queried with one DuckDB glob.
  - term: Run record
    definition: "One line per gate run: tree, stages, wall time per stage, load, budget values in force, each check with its cache key and whether it ran, reused a cached result or was deferred, result and deferred work."
  - term: Closure
    definition: "Every input that can change a check's verdict, each hashed: the union of the static half, known before the check runs (its tool and runtime pins, its config files, the platform, the files its imports reach, the files and globs its code names), and the dynamic half, recorded the last time it ran (the files a test or mutant read or executed), together with the external inputs it declares."
  - term: Cache key
    definition: The hash of a check's name, target and closure. A cached verdict is reused while its cache key is unchanged, for every check, not only tests and mutants.
  - term: Conformance suite
    definition: One suite run against a port's fake and its real adapter.
  - term: Contract gap
    definition: A behavior the app tests rely on that the conformance suite doesn't pin down, found by mutating the fake.
  - term: Refinement link
    definition: The property test a model invariant names, which checks the code against the model.
  - term: Verdict record
    definition: A judged or audited result outside a pull request, recorded as a causal-graph node resting on the hashes it judged.
  - term: Audit
    definition: T4's comparison of full results with what earlier tiers recorded, reused or skipped.
  - term: Unsafe selection
    definition: A result T4 finds that contradicts a verdict an earlier tier reused or skipped.
  - term: Conformance
    definition: "The guarantee class C1 to C5: canonical schemas, generated bindings, layering and convergent design."
makes_stale:
  - standard-testing-and-ci
  - adr-0003
  - guide-model-to-ship
  - guide-pr-review
  - standard-formats
---

# TEP-0001: Assurance by Composition

> Terms updated by TEP-0003 (#209): tier run → gate run, `tau ci stats` → `tau ci telemetry list`.

> Terms updated by TEP-0004: contract suite → conformance suite.

## Summary

Every guarantee tau makes has one **owner**: the cheapest rung of evidence, at the earliest tier, that can establish it. Every other rung and tier **assumes** that guarantee instead of testing it again. Composition carries guarantees upward across ports and across the overlay boundary. A nightly **audit** checks the assumptions, and anything a later tier catches that an earlier one owned is a **miss**, fixed where it first went wrong.

The per-commit tier starts with a budget of under 1 minute, and never more than 5, measured on the machine as it is really used: busy with parallel agents. Every budget is a named parameter that can be tuned.

This TEP defines the evidence ladder, the tiers and their budgets, the guarantee catalog and its owners, the contract-suite rule, the refinement rule for models, the conformance class, the assurance rules at the overlay boundary, the audit loop, and the records that make verdicts checkable. The rules of structural conformance belong to TEP-0004, planned and not yet filed. The overlay mechanism is TEP-0002.

## Motivation

Three measured problems, all in tau:

1. **Fakes drift from the real adapters, and nothing notices.** The `gh` fake used by the PR-gate tests builds its own `view_pr` payload as `dict[str, object]`. The real adapter casts `gh` JSON to `PRPayload`. Neither side is held to the payload's fields, so a bug in the base SHA passed every test (fixed in #136). The testing standard already asks for "shared conformance suites run against both real IO and in-memory fakes where practical"; "where practical" let it slide.
2. **Slow gates were blamed on the wrong thing.** A full parallel run of tau's 221 tests took 714 s of wall time on a developer machine, while the tests' own setup, call and teardown summed to about 14 s, and the slowest single test took 1.9 s. A profile showed most of the time in pytest's temp-directory numbering, which scans a shared per-user root (`pytest-of-<user>`). That root had grown to about 93,000 directories. With a private `--basetemp`, the same suite ran in **6.8 s**. Tests that wait on NATS, and the size of the suite, were both suspected first; measurement cleared both.

Measured on 2026-12-10 at `main` bdcbdb9, on a 16-core machine at load 12 to 26. To re-run, from `py/`:

```sh
# Wall time of the whole suite, shared temp root, then a private one
time uv run pytest -q -n auto -p no:cacheprovider
time uv run pytest -q -n auto -p no:cacheprovider --basetemp="$(mktemp -d)"
# Per-test phases (setup, call, teardown), to sum against the wall time
uv run pytest -q -n auto -p no:cacheprovider --durations=0
# Where a small run's time goes
uv run python -m cProfile -s cumtime -m pytest -q -p no:cacheprovider tests/test_domain.py
# Static checks, from the repo root; each one ran in 0.6 to 6.3 s
for t in lint typecheck boundaries docs:check lock:check; do time mise run -q "$t"; done
# CI wall time over the last 60 green runs: median 140 s, p90 198 s
gh run list -R e0da/tau --workflow ci.yml --limit 60 --json conclusion,startedAt,updatedAt \
  --jq '[.[]|select(.conclusion=="success")|((.updatedAt|fromdate)-(.startedAt|fromdate))]|sort'
```
3. **Every tier re-runs everything.** The pre-commit hook runs the whole `mise run check`, every model included. CI runs it again. Mutation testing was planned for `domain/` only, and its first whole-suite baseline didn't finish within 5 minutes.

The lesson of problem 2 sets the order of this TEP's rollout: **measure, fix the environment, then decide what to select.** Selection machinery is built only when the measurements show the budget can't be met without it.

## Requirements

- **REQ-1** Every guarantee has one owner, the cheapest rung and tier that can establish it. The others assume it. Composition, together with a nightly audit, keeps the assumption defensible.
- **REQ-2** The per-commit tier takes under 1 minute, and never more than 5.
- **REQ-3** The budget is measured on the machine as it really runs, busy with parallel agents. Each run records the machine's load.
- **REQ-4** It covers every kind of artifact, and the base together with any overlays, not only mutation testing.
- **REQ-5** Tool versions are pinned exactly, so a tool upgrade is a visible commit.
- **REQ-6** Agent evals never run on push. They run on demand and nightly.
- **REQ-7** A slow build is a miss, regressed red-green like any other.
- **REQ-8** Architecture and design converge and are enforced, and schemas (CUE) are used where they belong.
- **REQ-9** A miss found by a later tier, and a non-blocking review note, are filed in one harvestable format (#61) and triaged in batches off the critical path.
- **REQ-10** No coverage-percentage gate. Test adequacy is "every mutant of a changed function is killed"; coverage stays only as the tool that tracks which files each test touches.
- **REQ-11** T2 takes at most 5 minutes at the 90th percentile; T4 at most 60 minutes.
- **REQ-12** Every time limit is a parameter, chosen and tunable; REQ-2 and REQ-11 give starting values, not fixed constants.
- **REQ-13** Every tier adapts its concurrency to the machine's load, not only records it, and parallel runs share no per-process state.

## The evidence ladder

Each guarantee is owned by the lowest rung that can establish it (**push down**). The rungs above it drop that guarantee.

| Rung | What it establishes | Cost |
| --- | --- | --- |
| 1. **Schema and type** | Proved for every value at the boundary it types | Seconds, whole repo |
| 2. **Lint and boundary rule** | Proved for every file, of the property it checks | Seconds, whole repo |
| 3. **Model** | Proved within a stated small scope, about the *design* | Seconds per model |
| 4. **Test** (property, example, scenario) | Checked on samples, about the *code* | Seconds; selectable |
| 5. **Mutation** | The adequacy of rung 4 | High; scoped by function |
| 6. **Integration** | Checked on samples, against the real dependency | High; network or process |
| 7. **Judged** (review, entailment, eval) | Judged by a person or a model, statistically | Highest; nondeterministic |

This extends tau's corrective-action ladder (type/schema → gate/lint → test → doc rule) with models and judged evidence, in cost order. A miss's fix goes to the lowest rung that would have caught it.

**Refinement rule.** A model proves the design, not the code. Every model invariant names the property test that checks the code against it. `docs:check` fails a model invariant that names none. Without that link, a model is documentation, not evidence.

## Tiers and budgets

| Tier | Where | Budget | Runs |
| --- | --- | --- | --- |
| **T1 commit** | pre-commit hook | `t1.median_s` over `window_days`, and `t1.hard_s` per run, busy machine | Rungs 1 and 2 across the whole repo, skipping each check that has a passing result-cache entry for its key (K3); rung 3 for changed models; rung 4 (the whole suite while it fits, selected once it doesn't, see below); rung 5 for changed functions; digest checks on verdict records |
| **T2 change** | CI on each PR head; in a repo with no CI, the pre-push hook | `t2.p90_s` (median today 140 s) | Everything T1 runs: CI is the trust boundary and never trusts local caches, but may reuse passing claims recorded by earlier CI runs in a CI-only shared cache (K3); a pre-push hook accepts T1's passing entries and runs only the checks without one. Then the full suite; the real halves of the conformance suites the change touches; anything T1 deferred; the verdict-record gate |
| **T3 merge** | GitHub's ruleset requires a current approving review, green checks and resolved threads, then `gh stack merge`; main's CI is the backstop | `t3.p90_s` | The full suite on the merged tree |
| **T4 nightly** | One machine | `t4.hard_s` | Full mutation; every real half; smoke end to end; flake reruns; the selection audit; agent evals |
| **T5 release** | `release.yml` | As today | Check, build, attestation, smoke |

Tier rules:

- **K1. Record only what ran.** A tier's run record lists what it established, and nothing more. Each check appears with its cache key and how it was established: run, reused from the result cache, or deferred.
- **K2. Defer, never skip silently.** Work a change selects that won't fit a tier's budget is recorded as *deferred to tier N*. Tier N refuses a tree whose deferred work has no record. Example: a pytest or Python pin bump invalidates every mutation result, so T1 defers full mutation to T4.
- **K3. Trust needs a rerun or a record.** A tier that accepts the tier below *without rerunning it* checks for a record of that work on the exact inputs, and runs the work itself if there is none. The record is either the tier's run record for the exact tree, or a passing result-cache entry whose closure hashes were computed from the exact content being committed or pushed. Where the content a check ran on and that content differ in one of its inputs, the tier refuses rather than reuse. The cache entry is finer than a tree-level record: it holds across `commit -a`, retries and worktrees, so a push after a hooked commit reruns none of the checks T1 already passed. CI never trusts local developer caches, but may trust passing claims recorded by earlier CI runs in a CI-only shared cache (writable only by CI runners). Hooks that are off look the same as hooks that pass, which is why the rule exists.
- **K4. Budget is a check.** Every run records wall time per stage, the 1-minute load average, the core count, and the budget values in force. A T1 run over `t1.hard_s`, or a median over `t1.median_s` across `window_days`, is a miss naming its slowest stage; likewise for the other tiers' parameters.

### Budgets are parameters

Every limit in this TEP is a named parameter with a starting value. Retuning one is an ordinary config change, reviewed like any commit, not an amendment to this TEP.

| Parameter | Starting value | Meaning |
| --- | --- | --- |
| `window_days` | 7 | The window for medians and percentiles |
| `min_runs` | 20 | Runs needed in the window before a median or percentile counts, and before a retune |
| `t1.median_s` | 60 | T1 median wall time |
| `t1.hard_s` | 300 | T1 limit for any single run |
| `t2.p90_s` | 300 | T2 90th-percentile wall time |
| `t3.p90_s` | 300 | T3 90th-percentile wall time |
| `t4.hard_s` | 3600 | T4 limit for the nightly run |
| `select.trigger_s` | 30 | Build test selection when the T1 test stage's median exceeds this |

- **One config, schema'd in CUE.** `schemas/assurance.cue` defines `#Budgets`, and its values sit in the same file. A budget is a TEP-0002 *default* whose bound is its starting value: `hard_s: *300 | (int & >0 & <=300)`, so an overlay can only tighten it. Checked with `cue export`: an overlay value of 120 unifies, and 400 fails ("out of bound <=300").
- **Evidence for a retune.** A retune commit cites a query over the run records for the window: the run count (at least `min_runs`), the median, p90 and maximum per stage, and the load distribution. Because each run record carries the budget values in force, a later audit judges each run against the budget of its day.
- **Tightening is the default direction.** Loosening a value is allowed, but the commit says which stage's measured cost justifies it, so a slow build isn't absorbed by raising the limit (REQ-7).

## When to select, and how

Selection is conditional. Build it only when a tier's measured stage doesn't fit its budget. Today tau's whole suite takes 6.8 s (with a private `--basetemp`), so **T1 runs the whole suite and selects nothing.** Skipping is not selection: a check whose key has a passing entry in the machine's result cache is skipped from the start, whether it is lint or one test module, because its key covers every input. That applies at T1 and at a pre-push T2; CI has no local cache, and T4 runs everything for the audit. Selection chooses individual tests by their dynamic closures, inside a check that runs. The trigger to build test selection: the T1 test stage's median over `window_days` exceeds `select.trigger_s` (starting at 30 s, half of `t1.median_s`).

Mutation is selected from the start, because its cost is mutants × tests: T1 mutates only the **changed functions**. Google reports changed-line mutation cutting the median mutants per change from 820 to 7, with 82% of the surfaced mutants that developers rated judged productive (Petrović et al., 2021).

**The cache key** covers every check: lint, typecheck, the lock check, each test module, each test and each mutant. It is the hash of the check's name, its target and its closure. It costs a hash, and it keeps a docs-only change from running the type checker.

- **The closure is the union of two halves.** The *static* half is known before the check runs: the pins of its tool and runtime (REQ-5), its config files, the platform, the gate's own code, the files its imports reach, and the files its code names. The *dynamic* half is what a test or mutant read or executed the last time it ran. The key covers both, so a file read through a computed path is caught by the dynamic half once it has been read. A check with no dynamic half (lint, typecheck, lock) is keyed by its static half alone.
- **The static half over-approximates.** A glob or directory in a check's inputs (the files a linter matches, `docs/**/*.md`) is hashed as its listing together with each file's content, so a new matching file changes the key. Where the derivation is unsure, it widens: a non-literal path widens to the directory it is built from, and to the whole repo when there is none. A dynamic import (`importlib`, `__import__`) widens to the package it names, and to the whole repo when the name is computed. A check whose static half can't be derived is never skipped. Environment variables a check reads are declared inputs, as for tests.
- A test's dynamic closure is the **set of files** it read or executed, plus the external inputs it declares, each one hashed. It works at file granularity, as Ekstazi does, which is safe for any code change under deterministic tests whose inputs are all tracked (Gligoric, 2015, §3.2.4).
- Record files without line tracing. Use `sys.monitoring` `PY_START` events, returning `DISABLE` after the first hit per code object, for Python files. Use an audit hook on `open` for data, config and golden files. Declared markers cover environment and external tools. The cost is one event per function the first time it runs.
- **External inputs are declared or always run.** A test that opens a socket or starts a subprocess declares the input (`@pytest.mark.uses("nats-server")`), mapped to its pin. A guard fails an undeclared one during the selected run. A test with an undeclared input is never skipped. Ekstazi is unsafe when tests access the network; declaring the input is how this design stays safe.
- **One key, four jobs.** A cached verdict is reused while every hash in its closure is unchanged. That one rule covers skipping unchanged checks, test selection, mutation reuse (a kill holds while the killing test's closure is unchanged) and pinned judged verdicts. A change whose selection is "everything" (a `conftest.py`, the pytest pin) is deferred by K2.
- **Soundness check.** A differential test: for generated edits to a toy program of functions, tests, fixtures, data files, config files and tool pins, including a new file matching a glob and a read through a computed path, every skipped, reused or selected verdict equals a from-scratch run's verdict, for static-only checks as well as tests, survivors included.
- **A flaky test is a safety bug.** Selection assumes deterministic tests. T4 reruns tests to find flakes, and a flaky test is a miss.

## The guarantee catalog

The owners. The rungs and tiers above an owner assume its guarantee and don't re-test it.

| Id | Guarantee | Owner rung, tier | Assumed by |
| --- | --- | --- | --- |
| G1 | Layering and import fences hold | 2, T1 | Review; every test |
| G2 | Types are sound; no `Any` and no `cast` across a port | 1, T1 | Conformance suites don't check shape |
| G3 | A domain invariant holds for the design | 3, T1 on a model change | G4 |
| G4 | The domain code meets the invariant (refinement) | 4, T1 | App tests: they don't re-enumerate domain edge cases |
| G5 | The tests would notice a fault in the changed code. An untested changed line leaves mutants no test kills, so this also owns "changed code is tested"; there is no coverage-percentage gate (REQ-10) | 5, T1 (changed functions); T4 (full) | Review: a seed counts only when the repo's suite kills it |
| G6 | A fake behaves like its real adapter, over the port's contract | 1 (shape), 4 (fake half), 6 (real half) | G7 |
| G7 | A use case is correct, given ports meet their contracts | 4, T1 | Scenarios test behavior, not every branch |
| G8 | The real adapter meets the contract | 6, T2 when the adapter, contract or pin changes; T4 | G9 |
| G9 | The composition root wires the real adapters | 6, T4 and T5 | Nothing above |
| G10 | Entrypoints stay declarative; help and output are stable | 2 and 4, T1 | Agents that parse output |
| G11 | Every Gherkin scenario is bound and runs | 2, T1 | G12 |
| G12 | A scenario passes | 4, T1 | Nothing above |
| G13 | A model isn't vacuous (UNSAT paired with a seeded SAT) | 3, T1 | G3 |
| G14 | Every model invariant names its property test | 2, T1 | G4 |
| G15 | Records' links resolve, ids are unique, frozen sources unchanged | 2, T1 | G16 |
| G16 | A record's statement says no more than its quotes | 7, judged once at record time, pinned by digest; T1 checks the digest | Everything citing the record |
| G17 | Docs: front matter, links, index, lint | 2, T1 | Readers |
| G18 | Every "enforced by" names a check that exists | 2, T1 | Readers of standards |
| G19 | The tools that ran are the pinned ones | 2, T1 | Everything |
| G20 | A pin bump's effect is checked | Whatever the bumped tool reaches, deferred by K2 | Everything |
| G21 | Skill and agent files are well formed | 2, T1 | G23 |
| G22 | A behavior a hook or tool can enforce is enforced there | 1 and 2 | Evals don't test it |
| G23 | Judgment behavior of agents | 7, T4 and on demand; never on push | Nothing above |
| G24 | An independent reviewer read this exact diff | 2, T2 (a GitHub review approving the head; GitHub dismisses it when the diff changes and keeps it across a rebase that doesn't; after rework, an agent reviewer re-reviews only changed regions while the maintainer reviews the full PR) | Merge |
| G25 | Review covers intent, scope and design | 7, T2 | Nothing above |
| G26 | Selection and reuse are safe | Differential test, T1; audit, T4 | Every reused verdict |
| G27 | Each tier stays within its budget | Run record, every tier | REQ-2 |

### The contract-suite rule (G6)

For every port in `contracts/` that has a fake:

1. **Shape is a type.** The port's payloads are closed types generated from the CUE schema (see conformance). The fake returns them. The real adapter **parses** external data into them at the trust boundary, never with a `cast`. A missing field is a type error at T1, at no extra cost.
2. **Behavior is one suite run against both sides.** The conformance suite is parameterized over `[fake, real]`. The fake half runs at T1 like any test. The real half runs at T2 when the adapter, the contract or the external tool's pin changes, and at T4, because the outside world changes without a commit.
3. **A fake without a conformance suite fails a rung-2 check.** "Where practical" is gone.
4. **The gap is measured.** Mutating the fake against both the conformance suite *C* and the app tests *T* gives the gap: a mutant *T* kills and *C* doesn't marks a behavior the app relies on that the contract doesn't pin down. Fakes are small, so this is cheap.

The composition argument: if *C* passes on the fake and on the real adapter, and *T* passes on the fake, then *T*'s behaviors hold on the real adapter, to the extent *T* relies only on what *C* constrains. Rule 4 measures that extent.

Corollary: scenarios that run against a real service at T1 move to the fake, and their real-service behaviors move into the port's conformance suite. Example: the bus scenarios, which today start a NATS hub and leaf.

### Architecture and design conformance (a guarantee class)

Conformance is the class of guarantees that the code and docs keep the architecture's shapes, boundaries and decisions. Its rules will be TEP-0004, planned and not yet filed; until then the existing rung-2 checks stand. This TEP fixes the owners:

| Id | Guarantee | Owner |
| --- | --- | --- |
| C1 | Every shape that crosses a boundary has one canonical CUE schema. A boundary is a process (bus, mail), the disk (run records, result-cache entries, verdict records, plan records, front matter), a language (`py` now, `ex` and `rs` later) or a repo (what tau publishes to overlays) | Rung 1. A formats check fails a boundary shape with no schema |
| C2 | Language types at a boundary are generated from the exported JSON Schema, not written by hand, so the fake, the real adapter and every runtime share one definition | Rung 1, plus a freshness check (rung 2): regenerating them produces no diff |
| C3 | Generated types keep the schema's strictness | Rung 4: each schema has conformance fixtures (`schemas/conformance/`) with valid documents and one refusal per constraint, run against every generated binding |
| C4 | Layering, fences, naming and patterns hold | Rung 2 (import-linter, ruff, ast-grep); rules to be gathered in TEP-0004 (planned) |
| C5 | Design converges: a doc that extends, overrides or supersedes another names that doc's id, and `docs:check` resolves it | Rung 2 |

A probe of C2 and C3, run for this TEP: a closed CUE definition (a pattern, an enum, an integer bound, a non-empty list, a non-empty string), exported with `cue export --out jsonschema`, generated into Pydantic v2 with `datamodel-codegen` (strict types, forbidden extras, frozen models). It refused all 9 invalid fixtures, and the models are immutable, with one condition. CUE's `!=""` exports as `not: {const: ""}`, which the generator silently drops. Written as `strings.MinRunes(1)`, it exports as `minLength: 1`, and the generated model enforces it. So C3's refusal fixtures are required, not optional: a constraint can vanish between the schema and the language without any error.

## The assurance rules at the overlay boundary

TEP-0002 owns the overlay mechanism: what an overlay may extend or override, and how. This TEP adds only the assurance rules on top. They are provisional until TEP-0002 settles the mechanism.

- **OV1** An overlay pins tau to a commit (by tag or SHA; TEP-0002 sets the pin format). It rests on tau's CI having been green at the pinned commit **for everything it does not override**, and never re-runs tau's own tests. The CI lookup reads the commit SHA from the overlay's lock file, never a tag name. Of TEP-0002's contribution kinds, a *guarantee* (fixed by the repo that declares it for every overlay above it) and a *registry* entry leave ownership with the declaring repo, because no overlay above it can change them. A *policy* override, or a replaced driver, moves that ownership to the overlay that made it.
- **OV2** An overlay that implements a tau port runs **tau's** conformance suite for that port against its adapter and any fake it writes. The suites ship inside tau's package, as an optional extra (TEP-0002's export surface), so test tools stay out of tau's runtime dependencies.
- **OV3** An overlay's override names the qualified id of the tau doc it overrides (C5), such as `tau:tep-0001`, in TEP-0002's form. Its `docs:check` resolves that id at the pinned commit, so an undeclared shadow fails.
- **OV4** Bumping the tau pin is a pin bump (G20). It selects what the change reaches, and runs the conformance suites whose contract changed. The bump's diff of the files TEP-0002 syncs from the pinned package, together with the contract-suite files, is the "contract changed" signal.
- **OV5** A miss whose root is in tau is filed against tau.

## The audit loop

- At T4, every result that contradicts a result an earlier tier recorded, reused or skipped is a **miss**, attributed to that result's owner. The kinds are an unsafe selection, a contract gap, a type gap, a flaky test, and a budget overrun.
- **Every T4 failure and surviving mutant names the tier and cache key that passed it.** The nightly run looks up the earlier run records for the same check, which carry its key and how it was established (K1): a reused result on that key is an unsafe selection; a check that no earlier tier ran was deferred (K2) or never selected; a mutant an earlier tier tested and saw killed is a flaky test or a changed closure. Filing survivors without that attribution doesn't count as the audit.
- Misses and non-blocking review notes are filed in #61's harvestable format and triaged in batches. A miss's fix lands at the owner it names, red-green: a failing test of the selector, the type, the contract or the fixture, then the fix.
- A reviewer's finding that a lower rung could have caught is a miss for that rung (G25). The fix pushes the rule down: a type, a lint, a test.

## Records

Three records, kept minimal:

1. **Run record.** One JSONL line per gate run, with tier, tree, stage, wall time per stage, load, cores, each check with its cache key and how it was established (K1), result and deferred work. It enforces K2 and K4, and K3 together with the result cache. Because it is synced, it is what the T4 audit reads to attribute a miss. Its CUE schema extends `schemas/ci-telemetry.cue`, and `tau ci telemetry list` reads it.
2. **Result cache.** Per check, test or mutant: the cache key, the closure hashes and the verdict. It's local to a machine and never synced. For K3 it is the record of the work it keys, and the differential test (G26) keeps it honest. Its schema is `#ResultEntry` in `schemas/assurance.cue`.
3. **Verdict record.** Kept only for judged and audited results outside pull requests: entailment verdicts, and misses a later tier found. A verdict record is a node in model-0005's causal graph. It `rests_on` the hashes of what it judged, so a changed input breaks it, and breakage propagates as that model proves.

Every one of them has a CUE schema (C1).

## The telemetry store

Run records and verdict records accumulate in a store of plain files, queried with DuckDB. There are no services.

- **Every producer appends locally.** Dev machines, CI runners and agents each write one immutable JSONL file per run, laid out in DuckDB's hive partitions: `<root>/<kind>/date=YYYY-MM-DD/host=<host>/<run-id>.jsonl`. The kinds are `run`, `verdict` and `ci`. Every line carries its `schema_version` and validates against its CUE schema: `schemas/ci-telemetry.cue`, and `schemas/assurance.cue` for `#RunRecord`, `#VerdictRecord` and `#Budgets`.
- **Sync is a copy.** Files are never edited, and their names are unique. Syncing to a store the owner controls is therefore a one-way, idempotent copy of new files, with no merging and no locks. Any machine can sync whenever it likes, and a machine that is offline catches up later.
- **One glob queries everything.** For example, `read_json('<root>/run/**/*.jsonl', hive_partitioning = true)` works from the DuckDB CLI, or from any runtime with DuckDB bindings, so the store is readable from every runtime tau has. The reads sit in an adapter; `tau ci telemetry list` becomes one query among others.
- **CI is pulled from, never pushed from.** CI holds no credential to the store.
  - Job and step timings, results and commits come from the CI host's API, at no cost, with nothing emitted for them.
  - CI emits only what that API lacks, such as test-level records and stage timings inside a step, as a small JSONL artifact in the store's layout, kept for 1 day.
  - A scheduled `tau telemetry pull`, run by the owner, fetches new runs from the API and their artifacts, normalizes both into the CUE-schema'd records, and appends them to the store. It is keyed by run id, so pulling twice is harmless.
  - A delay of minutes doesn't matter, because budgets are tuned over `window_days`.
  - A write-only object-storage bucket for CI stays a later option, with the same reads.
- **Object storage is a later option.** The same layout under an object-store prefix gives the same reads, through DuckDB's remote file support. Only the root changes. Likewise, tau's bus can later carry the copy between machines, with the same layout. If queries over JSONL become slow, Parquet rollups follow the formats standard; the JSONL files stay the source.
- **Retunes and audits are queries.** Saved queries kept in the repo compute, per tier and stage over `window_days`:
  - the run count, median, p90 and maximum, with load;
  - deferred work that has no later record (K2);
  - T4 contradictions (unsafe selections, contract gaps, flaky tests).

  A retune commit cites the output of the budget query.
- **The schema decides what is shared.** Schemas are closed (C1), so a record can't carry a field the schema doesn't name. A public base defines only fields that are safe to publish. An overlay may extend a schema with private fields, kept in its own store.
- **The store holds telemetry and verdict records only.** The result cache stays per machine: it is the record K3 reads only for that machine's own tiers, and its results can differ by platform. Its keys already include the platform, so sharing it across machines is a later option if the run records show it pays.
- **Pruning is deleting a date directory.** No retention policy is needed until the store's size says so.

## Model obligations (before building)

This is a CI pipeline, so model-to-ship's Level 2 applies. A model of selection, deferral and the audit, with a seeded bug for each invariant:

- **MI1 No unchecked merge.** Every result a change invalidates is re-established at T3 or earlier, or is in the declared T4-only set. Seeded bug: T1 drops over-budget work without deferring it.
- **MI2 Reuse is sound.** A reused verdict equals a from-scratch verdict on the same tree. Seeded bug: a closure that misses a fixture file.
- **MI3 Audit attribution.** Every T4 contradiction maps to exactly one earlier result. Seeded bug: a run record without its tree, or a reused check without its cache key.
- **MI4 Deferral terminates.** Deferral only moves to a later tier, so every deferred item has a tier that must run it.

## Rollout

Ordered by dependency. Each step is red-green, and each is measured against the run record from step 2.

1. **Fix the environment, then measure** (REQ-13). Give each test run its own `--basetemp`, unique per process, because parallel mutation workers would wipe a shared one. Size parallel workers to the cores the load leaves free, and never fewer than one. Remove the bloated shared root at a quiet moment. Profile again, at load.
2. **Run records** (K4) with load, `schemas/assurance.cue` with the starting budget values, the local telemetry layout and the budget query, and the T1 budget check. Syncing to the owner's store follows; it is a copy.
3. **Exact tool pins** (REQ-5), with `mise use`.
4. **The model** (MI1 to MI4).
5. **The result cache** (K3): every check keyed by its static closure, skipped on a passing entry at T1 and at a pre-push T2, with the differential test (G26) for static-only checks first.
6. **CUE for boundary shapes** (C1 to C3): port payloads first, then verdict records, run records, result-cache entries and front matter. Generated bindings and conformance fixtures.
7. **The contract-suite rule** (G6), `gh` and the bus first. The bus scenarios move to the fake.
8. **Function-scoped mutation with closure-key reuse** at T1, and the full run at T4.
9. **T4 nightly:** real halves, flake reruns, the audit, filing misses. Then drop the coverage-percentage gate (REQ-10), once function-scoped mutation (step 8) owns adequacy.
10. **The refinement check** (G14) and the "enforced by" check (G18).
11. **The overlay assurance rules** (OV1 to OV5), once TEP-0002 lands.
12. **Test selection**, only if K4's trigger fires.

## Minimalism test

- **Value.** It removes measured costs and an observed failure class: a suite at 714 s that runs in 6.8 s once the environment is fixed; a whole-repo `check` run at every commit and again in CI; and fakes that drifted from their adapters (#136).
- **No added steps.** Routine work gains no step. The commit hook runs the T1 tier in place of the whole `check`. Run records, the telemetry store and the audit run inside existing hooks, CI and a nightly job. Writing a conformance suite replaces writing ad hoc fake tests; it isn't an extra step.
- **Removable.** Each mechanism names what to delete if its check never catches anything:
  - the contract-suite check, if a year of T4 audits finds no contract gap;
  - the refinement check, if no model invariant ever loses its property test;
  - test selection, which is built only if K4's trigger fires;
  - any budget parameter, by retuning it;
  - the telemetry store's sync, if a quarter passes with no retune commit or audit citing a store query (run records stay local);
  - each catalog id (G, C, OV, MI) with the check that owns it. An id is a name for one owner check and costs nothing on its own: deleting the check deletes the id, and an id with no owner check is deleted at review.

## Stale files outside the governed docs

The governed docs this TEP makes stale are listed in `makes_stale`. These other files change with it too:

- `schemas/ci-telemetry.cue`: its `tier` enum (`pr | main | nightly | release`) maps onto T1 to T5. Its `!=""` constraints export to a JSON Schema keyword that generated bindings drop (see C3), so they become `strings.MinRunes(1)`, as `schemas/doc-frontmatter.cue` already does.
- `schemas/channels.cue`: its `owner: string & !=""` becomes `strings.MinRunes(1)` for the same reason.
- `mise.toml`: exact pins; `model:check` runs only on a model change; `--cov-fail-under=90` goes from the `test` task (REQ-10).
- `AGENTS.md`: "reserve full-suite or mutation checks for PR/final verification" gets replaced by the tiers.
- `lefthook.yml`: pre-commit runs T1, not the whole `check`.
- `GLOSSARY.md`: the `glossary` entries in this TEP's front matter.

What changes in each governed doc:

- `standard-testing-and-ci`: its "Four Verification Tiers" become this TEP's tiers; mutation "scoped to `domain/` only" becomes changed functions everywhere; "where practical" goes; the ≥90% `domain/` coverage floor goes (REQ-10).
- `adr-0003` §4: the 4-tier cadence, `domain/`-only mutation, and the CI telemetry line. Its "swappable sink adapter" becomes the telemetry store.
- `guide-model-to-ship`: stage 2 gains the refinement link; stage 4 loses the ≥90% coverage line.
- `guide-pr-review`: a review is a GitHub review, and findings a lower rung could catch are misses.
- `standard-formats`: CUE owns every boundary shape, and language types are generated.

## Decisions

- Coverage-percentage gates are dropped; coverage stays only as the closure tracker (REQ-10).
- The record of a judged or audited result outside a pull request is a **verdict record**; a pull request's review is a GitHub review.
- T2 at 5 minutes p90 and T4 at 60 minutes (REQ-11), as starting values of tunable parameters (REQ-12).
- CI telemetry reaches the store by pull; CI holds no store credential.
- The store holds telemetry and verdict records only; local result caches stay per machine, while CI may share a CI-only result cache across CI runs (never writable from local machines).
- After rework, automated (agent) reviewers re-review only the changed regions (`git range-diff` / changed files), while the human maintainer reviews the full PR. Unchanged `patch-id` restacks require no re-review.

## References

- G. Petrović, M. Ivanković, G. Fraser, R. Just. *Practical Mutation Testing at Scale: A view from Google.* IEEE TSE, 2021. arXiv:2102.11378.
- M. Gligoric. *Regression Test Selection: Theory and Practice.* PhD dissertation, University of Illinois at Urbana-Champaign, 2015. (Ekstazi; safety and its limits in §3.2.4.)
- Y. Wang, M. Pradel, Z. Liu. *Names Are All You Need: Effective and Safe Regression Test Selection for Python.* ISSTA 2026. arXiv:2605.25356. (Name-level selection; not adopted now, because file-level selection with declared inputs is simpler and its safety is better understood.)
