---
id: adr-0001
kind: adr
status: accepted
title: Repository Charter, Overlay Boundaries, and Distribution
applies_to: repo
---

# ADR-0001: Repository Charter, Overlay Boundaries, and Distribution

> Terms updated by TEP-0003 (#209): private overlay → overlay, kept private.

## Decision

`e0da/tau` is the public personal monorepo for software, utilities, services, games, 2D/3D, and ML projects. It is the **base**: overlays, public or private, may plug into it. How an overlay plugs in is not settled yet; the rules below hold whatever that shape becomes.

tau and its public companion repositories:

| Repository | Visibility | Owns | Distribution |
| :--- | :--- | :--- | :--- |
| `e0da/tau` | Public | Open-source software, the shared `tau` platform package, governance tooling | `e0da/homebrew-tap` (public) |
| `e0da/actions` | Public | Reusable GitHub Actions workflows pinned by tag/SHA | Consumed by `tau` and any overlay |

## Rules

1. **One-way visibility:** An overlay knows what is beneath it; tau never references any overlay's names, internals or secrets. That keeps any overlay free to plug in or be removed without a change to tau.
2. **Extend and override:** An overlay may extend tau's behavior and may override it. Override is a first-class case, not a workaround: for example, an overlay may require a different stacking tool than tau's default. Every tau rule may be overridden from above, with a stated reason, except the few tau marks as constraints; tau never knows who overrides it.
3. **Deny-lists come from above:** tau's leak checks forbid any overlay's names, internals or secrets, but tau can't know those names. An overlay may supply its own deny-list to tau's checks. No hook for that exists yet (planned); until it does, the overlay runs its deny-list in its own checks.
4. **Upfront classification:** Before starting any package or feature, confirm code/data visibility (public vs. private, personal vs. work-specific), check for reusable existing `tau` modules, and evaluate **Ideal → Correct → Adequate → Balanced** before weighing implementation cost.
5. **Homebrew distribution:** Each distributable artifact emits a distinct Homebrew formula; composable **bundles** (meta-formulas) install curated sets for a seat or role.

## Consequences

- `tau` stays safe to publish under the MIT License without risking private operational leaks.
- An overlay inherits `tau`'s governance and CI without copy-paste drift by pinning `tau` (a commit, which a release tag may name) and `e0da/actions`.
