---
id: workflow-releases-and-deprecation
kind: workflow
status: active
title: Releases, Homebrew Distribution, Rollback, and Deprecation Lifecycle
applies_to: repo
depends_on:
  - adr-0001
  - adr-0003
  - workflow-git-and-github
---

# Releases, Homebrew Distribution & Deprecation

## Tagging & Automated Releases

1. Plan the release locally: `mise run release:plan <cli> --path py/tau`.
2. Create an annotated, SSH-signed semantic tag: `git tag -s <cli>/vX.Y.Z -m "<cli> vX.Y.Z"` and push it (`git push origin <cli>/vX.Y.Z`).
3. GitHub Tag Rulesets enforce immutability on `v*` and `*/v*`.
4. `.github/workflows/release.yml` runs `mise run check`, builds the artifact, Homebrew formula, and release notes via `mise run release:build "$TAG"`, emits **GitHub Artifact Attestations** (`actions/attest-build-provenance`), and publishes the GitHub Release.
5. **Homebrew distribution:** Public artifacts publish formulas and composable bundles to `e0da/homebrew-tap` (pinned by tarball SHA-256); private `e0da/theta` artifacts publish to `e0da/homebrew-theta`.
6. **Safe rollback:** Never delete or rewrite a published tag. Roll back by cutting a forward revert release (`<pkg>/vX.Y.(Z+1)`) or pinning the previous formula revision.

## Deprecation Lifecycle

- **Closed internal APIs:** Refactor all callers directly in one PR stack; do not version internal helpers.
- **Public APIs or multi-PR internal migrations:**
  1. Mark the old symbol with the language's native deprecation marker (`@warnings.deprecated` in Python, `@deprecated` in Elixir, `#[deprecated]` in Rust).
  2. Add a concise **AI-consumable migration note** (old signature → new signature, behavioral differences, and example before/after) rather than building custom AST codemods by default.
  3. Audit remaining call sites with `ast-grep` / `grep`; delete the deprecated path once callers hit zero (or the public window closes).
