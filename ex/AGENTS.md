# AGENTS.md — Elixir/OTP Workspace (`ex/`)

Managed by `mise` → `erlang` + `elixir` → `mix`. Commit `ex/mix.lock` for reproducible builds.

## Layout & Boundaries

- Flat Mix monorepo at `ex/lib/tau/{contracts,domain,adapters,app,composition,entrypoints}/` with tests at `ex/test/` (ADR-0002, ADR-0003).
- `domain/` and `contracts/` are pure and Sans-IO (zero DB, network, or process/OTP side effects).
- `adapters/` owns outbound IO (Postgrex/Ecto, NATS JetStream, HTTP clients, env/config).
- `app/` composes `domain/` + `adapters/` into transport-agnostic context modules.
- `entrypoints/` owns thin inbound HTTP/webhook, OTP supervision, and control-plane dispatch; never imports `adapters/` directly.
- Shared cross-runtime contracts and conformance fixtures live in `schemas/` (`schemas/conformance/*.json`).

## Modeling & Style Conventions

- Use Elixir's stdlib `JSON` module (Elixir 1.18+) for JSON interchange unless a streaming/custom decoder is measured as needed.
- Enforce strict formatting (`mix format --check-formatted`), compiler warnings + hexagonal boundaries (`:boundary` via `mix compile --warnings-as-errors`), static analysis (`mix credo --strict`), and `>=90%` test coverage (`mix test --cover`).

## Commands (from repo root)

- Format: `mise run fmt`
- Lint: `mise run lint`
- Typecheck / compile: `mise run typecheck`
- Boundary check (`boundary`): `mise run boundaries`
- Tests (`ExUnit` + `>=90%` coverage): `mise run test`
