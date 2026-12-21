---
id: guide-releases-and-deprecation
kind: guide
status: active
title: Releases, Homebrew Distribution, Rollback, and Deprecation Lifecycle
applies_to: repo
depends_on:
  - adr-0001
  - adr-0003
  - guide-git-and-github
---

# Releases, Homebrew Distribution & Deprecation

## Tagging & Automated Releases

### Rolling Draft Release -> Optional `-rc.N` Pre-release -> Stable Promotion

1. **Rolling Draft (`.github/workflows/release-draft.yml`):** Every push to `main` computes the next stable SemVer tag via `tau release plan --path py/tau --json -- tau`, generates categorized hyperlinked PR notes via GitHub's native `generate-notes` API (configured in `.github/release.yml`), and upserts a single Draft Release (`draft: true`) without creating a git tag.
2. **Optional `-rc.N` Pre-release Soak:** To soak a candidate before promoting to Homebrew, edit the Draft Release tag to `<pkg>/vX.Y.Z-rc.1` (incrementing `N >= 1` for subsequent candidates), check **Set as a pre-release**, and click **Publish release**.
3. **Stable Promotion:** When ready for stable distribution (either directly from the Draft Release or after soaking `-rc.N`, where `tau release plan` automatically promotes `vX.Y.Z-rc.N` to `vX.Y.Z`), leave the tag as `<pkg>/vX.Y.Z` with **Set as a pre-release** unchecked and click **Publish release**.
4. **Publish & Attest (`.github/workflows/release.yml`):** Publishing any release triggers `release: types: [published]`, which validates the tag format (`<pkg>/vX.Y.Z` or `<pkg>/vX.Y.Z-rc.N`) and strict SemVer 2.0 monotonicity, runs `mise run check`, builds artifacts and the Homebrew formula via `mise run release:build "$TAG"`, emits **GitHub Artifact Attestations** (`actions/attest-build-provenance`), and uploads `dist/*` onto the published release.
5. **Stable-Only Homebrew Publish:** The `publish-homebrew` job (`environment: homebrew-publish`) runs **only on stable releases** (`!prerelease && !contains(tag_name, '-rc.')`), publishing the formula to `e0da/homebrew-tap` via the scoped Release App token.

### 1-Click GitHub-Verified Release Tagger (`Cut Release`)

1. Run the **Cut Release** workflow (`.github/workflows/release-cut.yml`) via `workflow_dispatch` on `main` (optionally with `dry_run=true` first to preview the release plan and notes in the job summary).
2. Approve the `release` environment deployment gate.
3. The workflow validates the target package against `py/pyproject.toml`, verifies strict SemVer monotonicity (`next > current`, non-duplicate), runs `mise run check`, mints a scoped Release App token (`RELEASE_APP_ID` / `RELEASE_APP_PRIVATE_KEY` with `contents: write` on this repo only), and creates a **GitHub-verified annotated tag** via the GitHub Git Database API (zero agent SSH signing keys).

### Local Planning & Manual Fallback

1. Plan a release locally: `mise run release:plan <cli> --path py/tau` (or `tau release plan <cli> --path py/tau --json` for structured JSON output).
2. GitHub Tag Rulesets enforce immutability on `v*` and `*/v*`.
3. **Homebrew distribution:** Public artifacts publish formulas and composable bundles to `e0da/homebrew-tap` (pinned by tarball SHA-256). An overlay publishes to its own tap.
4. **Safe rollback:** Never delete or rewrite a published tag. Roll back by cutting a forward revert release (`<pkg>/vX.Y.(Z+1)`) or pinning the previous formula revision.

## Overlay Pin Synchronization

Every overlay pins `e0da/tau` across `.github/workflows/*.{yml,yaml}` (40-character lowercase hex SHA with optional `# <tag>` comment) and `pyproject.toml`:

- **Check pin consistency:** `tau overlay pin check` (runs automatically as a stage in `tau ci run` for overlays).
- **Atomically sync pins:** `tau overlay pin sync --tag <pkg>/vX.Y.Z` (resolves the tag's commit SHA via `git ls-remote`, dereferencing annotated tags, rewrites workflows and `pyproject.toml` together, and re-verifies consistency; pass `--dry-run` to preview or `--sha <40-hex>` to pin an explicit commit).

## Deprecation Lifecycle

- **Closed internal APIs:** Refactor all callers directly in one PR stack; do not version internal helpers.
- **Public APIs or multi-PR internal migrations:**
  1. Mark the old symbol with the language's native deprecation marker (`@warnings.deprecated` in Python, `@deprecated` in Elixir, `#[deprecated]` in Rust).
  2. Add a concise **AI-consumable migration note** (old signature → new signature, behavioral differences, and example before/after) rather than building custom AST codemods by default.
  3. Audit remaining call sites with `ast-grep` / `grep`; delete the deprecated path once callers hit zero (or the public window closes).
