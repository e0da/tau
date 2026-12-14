---
id: adr-0002
kind: adr
status: accepted
title: Runtime Selection, Toolchain Stack, Native Deps, and Canonical Formats
applies_to: repo
---

# ADR-0002: Runtime Selection, Toolchain Stack, Native Deps, and Canonical Formats

> Terms updated by TEP-0003 (#209): substrate → runtime.

## Decision

### 1. Runtime Selection Ladder

Choose the implementation runtime in this priority order, documenting reasoning and alternatives considered whether following or deviating:

1. **Frontend (devX, CI, ops):** `mise`
2. **Default:** Python (`uv`, strict typing) unless not a good fit
3. **Servers & concurrent systems:** Elixir/OTP with colocated vanilla modular JS
4. **Control & performance:** Rust
5. **Hardware acceleration (GPU/ML):** Portable abstraction over Metal first; direct Metal encouraged when justified
6. **Minimal glue:** POSIX-compatible `/bin/sh`
7. **Ecosystem exceptions:** Permitted with explicit rationale (e.g., Bun for npm-ecosystem tooling distributed as a compiled Homebrew binary)

### 2. Toolchain Layering & Dependency Hygiene

- `mise` pins portable runtimes and cross-cutting CLI tools (`cue`, `shellcheck`, `shfmt`, `ast-grep`, `gitleaks`, `actionlint`, `duckdb`, `sops`, `age`), added just-in-time as phases and workspaces activate:
  - `py/`: `mise` → `uv` → Python
  - `ex/`: `mise` → `erlang` + `elixir` → `mix`
  - `rs/`: `mise` → `rust` → `cargo` (single version owner)
  - `js/`: `mise` → `bun`
- **JavaScript tooling (clarified in #406):** Prefer Bun over Node.js. Use
  `npm.package_manager = "bun"` to install mise's `npm:` tools. Invoke tools with
  `bun run --bun <tool>` when their launcher selects Node.js. Document any tool
  that requires Node.js in its owning workspace. See the [mise npm backend](https://mise.jdx.dev/dev-tools/backends/npm).
- **Native OS dependencies:** Contextual `Brewfile`s (root or per-package, installed via `brew bundle --file=...`) declare macOS-native system libraries (`ffmpeg`, `libvips`, etc.) as **direct, loose requirements** only.
- **Package-manager CLI rule:** Add, remove, or upgrade dependencies through native CLI commands (`mise use`, `uv add`, `cargo add`, `bun add`, `brew bundle`) rather than hand-editing version pins or lockfiles. Keep direct constraints loose and commit lockfiles for reproducible builds.

### 3. Canonical Formats & Schema Pipeline

Favor consistency across `tau` over runtime-specific formats; deviate only when an external tool mandates a format.

- **Schemas, constraints & channels:** CUE (`.cue`) → exported to **JSON Schema (2020-12)** IR for cross-language validators and codegen.
- **Human-edited app/tool configs:** TOML (`.toml`).
- **Doc front matter & GitHub Actions:** YAML (strictly validated).
- **Machine interchange, control plane & fixtures:** JSON (`.json`).
- **Logs, CI telemetry & event streams:** JSONL (`.jsonl`).
- **OLAP rollups:** Parquet (or JSONL); **OLTP state:** SQLite (or Postgres); **Secrets:** SOPS + age.
- **Binary wire (when measured):** CBOR or Protobuf behind a serializer adapter.

### 4. Editor Ergonomics

VS Code opens `tau/` at the top level using committed `.vscode/settings.json` and `.vscode/extensions.json`, wiring polyglot LSP roots just-in-time as each workspace activates.
