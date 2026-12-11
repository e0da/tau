---
id: standard-testing-and-ci
kind: standard
status: active
title: Testing, Static Analysis, Linter Litmus Test, and Cross-Runtime Parity
applies_to: repo
depends_on:
  - adr-0003
---

# Testing, Static Analysis & CI Standard

> Terms updated by TEP-0003 (#209): capability matrix → support matrix.

## Causal Testing, BDD & Seam Selection

- **Model-first & Executable BDD:** Every `kind: model` doc in `docs/models/` must declare an executable `test_*_model.py` proof in `evidence` (verified by `mise run model:check`). Every Z3 model test must pair its `UNSAT` invariant proof with a seeded-bug `SAT` counterexample so proofs cannot degrade into vacuous `P ∧ ¬P` tautologies. Every `kind: spec` doc in `docs/specs/` must link to a `model-*` doc in `depends_on` and declare an executable `.feature` Gherkin file in `evidence` executed by `pytest-bdd` in `mise run test` (prose-only BDD is forbidden).
- **Red → Green** is mandatory for new behavior and bug fixes (observe failure first, record it in the PR's Verification section).
- **Green → Red → Green** is mandatory when pinning legacy/untested code.
- **Test at deep module seams:**
  - `domain/`: behavioral, property-based (`hypothesis`/`proptest`/`stream_data`), and differential tests (fast/GPU impl vs. pure reference oracle). No internal mocking.
  - `adapters/`: shared conformance suites run against both real IO and in-memory fakes where practical.
  - `entrypoints/`: thin end-to-end smoke and snapshot tests.
- **Mutation testing:** Scoped to `domain/` only—diff-scoped on PRs, full sweeps nightly. Target ≥90% `domain/` branch coverage; mark equivalent mutants explicitly rather than chasing dogmatic 100%.

## Four Verification Tiers

1. **Agent post-edit hooks & Local (`<15s`):** format, lint, strict types, import boundaries, `gitleaks`, affected unit + bounded property tests.
   Every pre-commit command runs through `tau repo git-hook run <name> -- <command>` (`repo.git_hook.run`), which streams its output and, when it fails, keeps a copy with the exit status, worktree, branch, head and `uptime` in `$(git rev-parse --git-common-dir)/hook-logs/`. A failure is diagnosable even when the caller discarded the hook's output; `test_git_hook.py` requires every pre-commit command to use it.
2. **PR Gate (`1–3 min`, affected-only via CI DAG):** Tier 1 + affected contract/integration tests + doc/YAML/shell lints + diff-scoped `domain/` mutation check.
3. **Merge to `main`:** cross-package integration + supply-chain audit (`osv-scanner`, `cargo-deny`, `pip-audit`).
4. **Nightly / Pre-release:** full `domain/` mutation sweep, deep property/fuzzing, formal model checks (`Quint`/`Z3`), copy-paste (`jscpd`), dead-code & deprecation audits, free GitHub `CodeQL` on public `tau`.

## Linter Litmus Test

Enforce a rule statically **only** when all four hold:
1. **Mechanically decidable** (objective yes/no).
2. **Low false-positive rate** (`<5%` suppressions).
3. **Real cost on violation** (boundary break, bug class, secret leak, or recurring AI failure).
4. **Fast enough** for its CI tier.

Judgment calls (*"is this module deep enough?"*, *"is this optional earned?"*) belong in specs, PR descriptions, and two-axis review.

## Cross-Runtime Parity Loop

1. **Support Matrix:** Track repo-wide invariants across `py`, `ex`, `rs`, `js` (`enforced` | `deferred` | `n/a`).
2. **Conformance Fixtures (`schemas/conformance/`):** Language-agnostic golden fixtures shared across all runtime implementations.
3. **Scope-Tagged Corrective Actions for Misses:** Tag every miss `package` | `runtime` | `cross-runtime`; promote cross-runtime rules to `ast-grep`.
4. **JIT Runtime Activation:** Wire deferred repo-wide invariants the moment the first package in a new runtime is created.

## Secret-Scanning Test Fixtures

- `gitleaks` ignores some low-entropy strings and well-known documentation examples (e.g. `AKIAIOSFODNN7EXAMPLE`), so any new secret-scanning test fixture must be **confirmed as flagged** (non-zero exit from `gitleaks dir`) before relying on it.
- Construct synthetic secrets at runtime with `"".join(...)` rather than a literal or `+` concatenation so neither the test source nor Python's `.pyc` constant-folder trips `mise run secrets` (e.g. `fake_aws_key = "".join(["AKIA", "Q3J7K5M2", "P4R6T7V2"])` in `py/tests/test_secrets_gate.py`).
