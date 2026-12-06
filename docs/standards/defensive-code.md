---
id: standard-defensive-code
kind: standard
status: active
title: Defensive Code Standard and Anti-Patterns
applies_to: repo
depends_on:
  - adr-0003
---

# Defensive Code Standard

Unrequested defensive code hides failures, adds untested paths, and inflates working memory.

## The Four-Requirement Test

Every `try/catch`, validation, guard branch, default value, optional parameter or field, fallback, or retry must name the requirement it serves. Only four count:

1. **A spec line** asking for that behavior.
2. **A trust boundary** (request input, CLI args, external API, file/config read at startup).
3. **An integrity invariant** enforced at the layer that owns it.
4. **An observed failure** (a test or production error proving the case occurs).

If none of the four applies, delete the branch. Record all added defenses in the PR's `Defense:` receipt.

## Anti-Patterns to Reject

| Anti-Pattern | Better Pattern |
| :--- | :--- |
| **Catch-and-swallow / log-and-continue** (`except Exception: return None`) | Catch only at the owning boundary (`entrypoints/` or `adapters/`) with a specific type and named recovery; otherwise let it propagate. |
| **Speculative fallbacks** (unrequested defaults or legacy fallback paths) | Make fallbacks explicit spec decisions; delete superseded paths. |
| **Gratuitous optionality** (`str \| None = None` when callers always know) | Make parameters required; earn optionality from real domain absence or DSL/public ergonomics. |
| **Redundant interior validation** (re-validating inside `domain/`) | **Parse, don't validate** once at the trust boundary into strict domain types. |
| **Scattered env/config reads** (`os.environ.get(...)` in logic) | Import-fence raw env reads to the `env` adapter; query typed contextual Config. |
| **Defensive shape probing** (`hasattr` / `None` checks on internal data) | Use strict schemas/sum types and fail loudly on impossible states. |
| **Shotgun retries without a policy** | Retry only idempotent operations at the IO `adapters/` boundary under a spec'd backoff budget. |
| **Over-mocked vacuous tests** | Test real `domain/` behavior at deep seams + contract-tested `adapters/`. |
| **Nested or compound feature flags** | Strictly boolean, flat `if flag: new else: old` optimized for deletion. |
