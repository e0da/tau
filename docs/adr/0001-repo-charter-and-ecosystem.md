---
id: adr-0001
kind: adr
status: accepted
title: Repository Charter, Layering Boundaries, and Distribution
applies_to: repo
---

# ADR-0001: Repository Charter, Layering Boundaries, and Distribution

> **Amended 2026-12-09:** tau is the base layer and names no layer or repository above it. The earlier table of private repositories is removed. Amended in place because the decision (public base, one-way visibility) stands; only its wording changed.

## Decision

`e0da/tau` is the public personal monorepo for software, utilities, services, games, 2D/3D, and ML projects. It is the **base layer**: overlays, public or private, may plug into it. How an overlay plugs in is not settled yet; the rules below hold whatever that shape becomes.

tau uses these public repositories, which sit beneath or beside it:

| Repository | Visibility | Owns | Distribution |
| :--- | :--- | :--- | :--- |
| `e0da/tau` | Public | Open-source software, shared `tau-*` platform packages, governance tooling | `e0da/homebrew-tap` (public) |
| `e0da/actions` | Public | Reusable GitHub Actions workflows pinned by tag/SHA | Consumed by `tau` and any overlay |

## Rules

1. **One-way visibility:** An overlay knows the layer beneath it; tau never references any overlay's names, internals or secrets. That keeps any overlay free to plug in or be removed without a change to tau.
2. **Extend and override:** An overlay may extend tau's behavior and may override it. Override is a first-class case, not a workaround: for example, an overlay may require a different stacking tool than tau's default. tau's defaults stay overridable from above without tau knowing who overrides them.
3. **Deny-lists come from above:** tau's leak checks forbid any overlay's names, internals or secrets, but tau can't know those names. An overlay may supply its own deny-list to tau's checks. No hook for that exists yet (planned); until it does, the overlay runs its deny-list in its own checks.
4. **Upfront classification:** Before starting any package or feature, confirm code/data visibility (public vs. private, personal vs. work-specific), check for reusable existing `tau` modules, and evaluate **Ideal → Correct → Adequate → Balanced** before weighing implementation cost.
5. **Homebrew distribution:** Each distributable artifact emits a distinct Homebrew formula; composable **bundles** (meta-formulas) install curated sets for a seat or role.

## Consequences

- `tau` stays safe to publish under the MIT License without risking private operational leaks.
- An overlay inherits `tau`'s governance and CI without copy-paste drift by pinning `tau-gov` release tags and `e0da/actions`.
