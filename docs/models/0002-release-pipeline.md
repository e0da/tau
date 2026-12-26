---
id: model-0002-release-pipeline
kind: model
status: active
title: Formal Model of Flat-Monorepo Release Pipeline and Tag Invariants
applies_to: repo
depends_on:
  - adr-0003
  - guide-model-to-ship
  - guide-releases-and-deprecation
evidence:
  - py/tests/test_release_model.py
  - py/tests/test_release.py
  - py/tests/test_overlay_pin.py
---

# Formal Model: Release Pipeline & Tag Invariants

Executable Quint evidence lives in `models/release_pipeline/release_pipeline.qnt` and runs through `mise run model:check`.

## State Space

- Let $V = \mathbb{N}^3$ be the totally ordered set of SemVer triples $(M, m, p)$ with lexicographic order $<$.
- Let $B \in \{\text{patch}, \text{minor}, \text{major}\}$ be the bump kind derived from conventional commits since the previous tag.
- Let $S$ be the finite set of exposed CLI script names in `py/pyproject.toml` (`[project.scripts]`).
- A release tag is a pair $(c, v) \in S \times V$ formatted as `<c>/v<M>.<m>.<p>`.

## Invariants

1. **Strict SemVer Monotonicity:** For every $v \in V$ and every bump $b \in B$, $\text{next}(v, b) > v$ and $\text{next}(v, \text{major}) > \text{next}(v, \text{minor}) > \text{next}(v, \text{patch}) > v$.
2. **Forward-Only Rollback:** Rolling back a bad release $v_{\text{bad}}$ produces $v_{\text{rb}} = \text{next}(v_{\text{bad}}, \text{patch}) > v_{\text{bad}}$, preserving tag immutability.
3. **Closed CLI Target Set:** Every release tag targets $c \in S$; unknown targets are rejected before building artifacts.
4. **Artifact–Formula Digest Consistency:** A release produces a single sdist with SHA-256 $h_{\text{sdist}}$ and a formula recording $h_{\text{formula}}$; the pipeline guarantees $h_{\text{formula}} = h_{\text{sdist}}$ and formula `test do` invokes `#{bin}/<c> --version`.
5. **Single-Pin Consistency:** Every `e0da/tau` reference across an overlay's `.github/workflows/*.{yml,yaml}` and `pyproject.toml` resolves to a single consistent pin: a full 40-character lowercase hexadecimal commit SHA in workflows (with an optional `# <tag>` comment) and either that exact `<tag>` or `<sha>` in `pyproject.toml`. Verified by property-based and negative tests in `py/tests/test_overlay_pin.py`.
6. **Zero-Agent-Key Verified Publishing:** Cutting a release happens when a maintainer publishes the Rolling Draft Release (`.github/workflows/release-draft.yml` -> GitHub Release publish UI, zero agent SSH signing keys). Publishing triggers `.github/workflows/release.yml` (`release: types: [published]`), which enforces strict SemVer monotonicity ($\text{next} > \text{current}$ and non-duplicate tag on a known target $c \in S$) via `tau.app.release.check`, runs `mise run check`, emits build provenance attestations, and gates stable Homebrew tap publishing behind maintainer-approved `environment: homebrew-publish` using the scoped Release App token. Verified by property-based and negative tests in `py/tests/test_release.py` and workflow regression tests in `py/tests/test_release_workflow.py`.
