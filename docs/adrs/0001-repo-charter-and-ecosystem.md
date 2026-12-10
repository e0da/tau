---
id: adr-0001
kind: adr
status: accepted
title: Repository Charter, Ecosystem Boundaries, and Distribution
applies_to: repo
---

# ADR-0001: Repository Charter, Ecosystem Boundaries, and Distribution

> Terms updated by TEP-0003 (#209): private overlay → overlay, kept private.

## Decision

`e0da/tau` is the public personal monorepo for software, utilities, services, games, 2D/3D, and ML projects. It operates within a five-repository ecosystem with a strict one-way visibility boundary:

| Repository | Visibility | Owns | Distribution |
| :--- | :--- | :--- | :--- |
| `e0da/tau` | Public | Open-source software, shared `tau-*` platform packages, governance tooling | `e0da/homebrew-tap` (public) |
| `e0da/theta` | Private | Thin overlay on `tau`, kept private, for private software (consumes `e0da/actions` and tag-pinned `tau-gov`/`tau-core`; never duplicates `tau` guidance) | `e0da/homebrew-theta` (private) |
| `e0da/psi` | Private | Personal configuration, data, and datasets (non-software) | Private sync |
| `e0da/ops` | Private | Terraform, Tailscale, Cloudflare (`*.e0da.io`), Synology NAS (`illmatic`), SOPS + age secrets | Deployed infra |
| `e0da/actions` | Public | Reusable GitHub Actions workflows pinned by tag/SHA | Consumed by `tau`, `theta`, `ops` |

## Rules

1. **One-way visibility:** `theta` may depend on public `tau` and `e0da/actions`. Public repos (`tau`, `e0da/actions`) must never reference private `theta`, `psi`, or `ops` internals or secrets.
2. **Upfront classification:** Before starting any package or feature, confirm code/data visibility (public vs. private, personal vs. work-specific), check for reusable existing `tau` modules, and evaluate **Ideal → Correct → Adequate → Balanced** before weighing implementation cost.
3. **Homebrew distribution:** Each distributable artifact emits a distinct Homebrew formula; composable **bundles** (meta-formulas) install curated sets for a seat or role.

## Consequences

- `tau` stays safe to publish under the MIT License without risking private operational leaks.
- `theta` inherits `tau`'s governance and CI without copy-paste drift by pinning `tau-gov` release tags and `e0da/actions`.
