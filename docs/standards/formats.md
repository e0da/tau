---
id: standard-formats
kind: standard
status: active
title: Canonical Formats and Schema Pipeline
applies_to: repo
depends_on:
  - adr-0002
---

# Canonical Formats & Schema Pipeline

Favor **consistency across `tau`** wherever we own the format. Deviate only when an external tool mandates a specific format (`package.json`, `mix.exs`, `.github/workflows/*.yml`).

| Use Case | Canonical Format | Notes |
| :--- | :--- | :--- |
| Schemas, constraints & channels | **CUE** (`.cue`) | Algebraic lattice; exports JSON Schema, JSON, and YAML natively. |
| Human-edited app/tool configs | **TOML** (`.toml`) | Matches `mise.toml`, `pyproject.toml`, `Cargo.toml`; comments supported, unambiguous types. |
| Doc front matter & GitHub Actions | **YAML** | Required by Markdown/GitHub conventions; strictly validated by CUE / `actionlint`. |
| Machine interchange, control plane, fixtures | **JSON** (`.json`) | Strict, universal; validated against exported JSON Schema (2020-12). |
| Logs, CI telemetry, event streams, traces | **JSONL** (`.jsonl`) | Append-only, streamable, `jq`/DuckDB/OTel native. |
| Analytical / OLAP rollups | **Parquet** (or JSONL) | Columnar, compressed, DuckDB-native. |
| Transactional / OLTP state | **SQLite** (or Postgres) | Single-file ACID across Python/Elixir/Rust; Postgres for multi-node services. |
| Encrypted secrets | **SOPS + age** | Never commit unencrypted secrets or `.env` files. |
| High-throughput binary wire (measured only) | **CBOR** or **Protobuf** | Sits behind a pluggable serializer adapter in `adapters/`. |

## Schema Export Pipeline

1. Author canonical schemas in `schemas/*.cue`.
2. Export universal JSON Schema (2020-12) IR via `mise run schemas:export`.
3. Generate language-native types or validate directly against the exported IR; keep transport serialization pluggable behind `adapters/`.

## Structured Text & Code Generation (Templates)

Prefer **standalone template files** (e.g., `templates/<name>.<ext>.tmpl`) over manual string concatenation or inline multi-line strings whenever generating structured text, code, or config (Homebrew formulas, Markdown documents, workflows, configs). Load template assets in `adapters/` (e.g., `importlib.resources.files(...)` in Python) and pass the template text into pure `domain/` renderers.

| Substrate | Simple Substitution (Default) | Complex Templates (Loops / Conditionals) |
| :--- | :--- | :--- |
| **Python (`py/`)** | `string.Template` (stdlib, zero deps, pure `domain/`-safe) | `jinja2` |
| **Elixir (`ex/`)** | `EEx` (stdlib) | `EEx` (stdlib) |
| **Rust (`rs/`)** | `minijinja` | `minijinja` (or `askama` for compile-time checked templates) |
| **JS / Bun (`js/`)** | Tagged template helpers | `eta` |
