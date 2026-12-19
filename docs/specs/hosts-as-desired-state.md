---
id: spec-hosts-as-desired-state
kind: spec
status: active
title: Hosts as Desired State Specification
applies_to: py
depends_on:
  - tep-8
  - tep-2
  - tep-4
  - model-0012-hosts-as-desired-state
evidence:
  - docs/specs/hosts-as-desired-state.feature
---

# Spec: Hosts as Desired State

`tau host` manages a host's desired state by wrapping Ansible (`ansible-playbook`) with deterministic role-merge validation, strict privilege discipline, classified failure reporting without blind retries, and generic host roles in `tau` parameterized by overlay data.

## Precedent

Every part of this specification builds on existing contracts, schemas, adapters, and verified CLI tools:

| Spec Area | Existing Precedent |
| --- | --- |
| Process execution port | `py/tau/contracts/process.py` — command invocation contract used by adapters to run `ansible-playbook` without raw `subprocess` in `domain/`. |
| Harness adapters & port | `py/tau/contracts/harness.py` and `py/tau/adapters/harness/{antigravity,claude,codex}.py` — per-harness configuration and hook-installation boundaries. |
| Harness-neutral hook bridge (`#560`) | Event-named lefthook groups (`pre-tool-use`, `session-start`) invoked via `tau harness-hook run <event> --harness <harness>`. Hook groups are named by lifecycle event, never by harness name. |
| Architecture, vocabulary & maturity schemas | `schemas/architecture.cue` (TEP-4 component registry), `schemas/vocabulary.cue` (canonical verbs `plan`, `apply`, `check`), and `schemas/maturity.cue` (`#551` component-completeness tracking). |
| Overlay merge & desired-state design | `docs/teps/2-overlays.md` (`ConfigContribution` merge, guarantees, and package union), `docs/teps/8-hosts-as-desired-state.md` (TEP-8 requirements), and `docs/models/0012-hosts-as-desired-state.md` (Apalache-verified Level 2 Quint model). |
| Plan / drift engine | Ansible `ansible-playbook --check --diff` for unprivileged read-only planning and diffing; `ansible-playbook` with interactive `--ask-become-pass` only when privileged drift is applied by a human. |
| Role 4a (`worker_launch_color`) live probe | Verified locally via `--help` and `rex actions`: `agy --help` (`/opt/homebrew/bin/agy`) and `codex --help` (`/opt/homebrew/bin/codex`) expose **no** native session colour/theme CLI flag or env var (`agy --settings` only passes session `settings.json` keys); `claude` was not installed on the probe host. `rex` CLI `--color WHEN` controls CLI output only, and `rex new` / `rex window new` / `rex block new` expose no theme flags; however, `rex actions` exposes `com.superlogical.terminal.set_theme` (`background?, cursor?, foreground?, palette?, scheme?`, invoked via `rex do`). Role 4a therefore sets terminal session themes via `com.superlogical.terminal.set_theme` (using a native harness flag only if a future harness adds one), reading the colour cycle from overlay data with a generic palette default in `tau`—never hard-coded in the role. |

## Architecture & Hexagonal Layout

All 9 canonical components from `model-0012-hosts-as-desired-state` (`#551`) map cleanly onto `tau`'s hexagonal layout:

| Layer | Path | Canonical Component(s) | Responsibility |
| --- | --- | --- | --- |
| Contracts | `py/tau/contracts/host.py` | — | Immutable shapes (`HostPlan`, `HostCheckResult`, `HostApplyResult`, `CheckOutcome`, `FailureCause`, `RoleSpec`, `RoleMergeResult`, `HostDriver` port). |
| Domain | `py/tau/domain/host.py` | `host_domain` | Pure role-key merge validation (REQ-7 / `#297`), privilege-discipline checks (REQ-5), outcome & exit-code classification, and repeated-cause issue trigger logic. Zero I/O. |
| Adapters | `py/tau/adapters/host/ansible.py` | `ansible_driver` | Runs `ansible-playbook` via `tau.contracts.process`, parses check/diff output into `HostCheckResult`, and enforces zero retries. |
| App | `py/tau/app/host/` | — | Transport-agnostic actions `host.plan`, `host.apply`, and `host.check`, coordinating `host_domain`, `ansible_driver`, and issue creation on repeated classified failures. |
| Entrypoints | `py/tau/entrypoints/cli.py` | `host_cli` | Declarative CLI dispatch for `tau host plan <host>`, `tau host apply <host>`, and `tau host check <host>`, rendering output and mapping outcomes to exit codes. |
| Generic Host Roles | `hosts/roles/*` | `role_tau_checkout`, `role_git_credentials`, `role_harness_hooks`, `role_worker_color`, `role_unpushed_work`, `role_nightly_drift` | Generic, public-safe Ansible roles in `tau` parameterized by overlay inventory/group variables. |
| Schemas & Maturity | `schemas/host-role.cue`, `maturity/host.cue` | All 9 components | CUE schema for role metadata (`guarantees`, `overrides`, `packages`, `privileged_keys`) and `#551` maturity manifest tracking all 9 canonical components. |

## Generic Host Roles (Roles 1–5 + Nightly Drift)

Generic roles live in `tau` (`hosts/roles/*`). Overlays supply inventory, host names, credential sources, and colour cycles as data.

1. **`role_tau_checkout`**: Ensures the host's `tau` checkout is present at the configured path and clean on the expected branch/ref.
2. **`role_git_credentials`**: Configures git credential helpers from overlay-supplied credential sources. Never stores plaintext secrets in repo or role files; credential-less push attempts fail loud.
3. **`role_harness_hooks`**: Strictly **harness-neutral**. Converges event-named hook groups (`pre-tool-use`, `session-start`) once for each harness the host runs (`antigravity`, `codex`, `claude`) through each harness's adapter (`py/tau/adapters/harness/{antigravity,codex,claude}.py`), dispatching to `tau harness-hook run <event> --harness <harness>`. Hook groups are **never** created under a harness-named group (e.g., never a `claude` or `codex` hook group).
4. **`role_worker_color` (Role 4a)**: Configures per-session worker launch colours via Rex's `com.superlogical.terminal.set_theme` action (`background`, `cursor`, `foreground`, `palette`, `scheme`). Reads the colour cycle from overlay inventory/group data and falls back to a generic default palette defined in `tau`; no overlay-specific colours are hard-coded in the role.
5. **`role_unpushed_work`**: Configures unpushed-work detection **event-first** (`SessionEnd` and `pre-push` hooks where the harness provides lifecycle events), with a scheduled scan configured strictly as a backstop when events are unavailable or missed.
6. **`role_nightly_drift`**: Wires the host's nightly unprivileged `tau host check <host>` job.

## Exit Codes & Outcome Classification

| Outcome | Exit Code | Meaning |
| --- | --- | --- |
| `Clean` | `0` | Host matches desired state (or `apply` converged with zero errors). |
| `ProbeFailed` | `1` | Probe, Ansible invocation, or host connection failed. Distinct from `Drift`. |
| `InvalidInput` | `2` | Invalid host target, schema violation, or refused role-key merge conflict. |
| `Drift` | `4` | Unprivileged probe succeeded and detected one or more tasks that would change. |

## Core Invariants & Behavioral Rules

1. **Convergence & Idempotency (REQ-2)**: `tau host apply <host>` converges live host state to desired state. A consecutive second `tau host apply <host>` with no intervening external drift produces `0` changes.
2. **Privilege & Read-Only Probe Discipline (REQ-5)**:
   - Every privileged key has a corresponding read-only probe so `plan` and `check` can observe drift without administrator rights.
   - `tau host plan <host>` and `tau host check <host>` never invoke privilege escalation (`become`).
   - Passwords are never stored on disk or piped over stdin.
   - Privileged tasks run only during an interactive `tau host apply <host>` started by a human (`--ask-become-pass`); non-interactive privileged `apply` is refused.
3. **Role-Key Merge & Guarantees (REQ-7 / `#297`)**:
   - `guarantees` maps `[key]: reason`, where every `reason` is a non-empty string.
   - Any role attempting to override a guaranteed key is refused (`InvalidInput`, exit `2`).
   - Any undeclared same-key override between two roles on the same host is refused **even when both roles set equal values**; overrides require an explicit declaration with a non-empty reason.
   - List keys such as `packages` merge via deduplicated set union.
4. **Failure Classification, Zero Retries, and Repeated-Cause Escalation (REQ-8)**:
   - Failures are classified by cause (`FailureCause`) and **never retried** (`retries == 0`).
   - A failed probe always produces `ProbeFailed` (exit `1`), never `Drift` (exit `4`) or `Clean` (exit `0`).
   - Repeating the same classified failure cause twice (`count >= 2`) automatically opens a tracking issue.
5. **Event-First Unpushed-Work Detection & Loud Credential-Less Push (REQ-9)**:
   - When a harness exposes lifecycle events (`SessionEnd`, `pre-push`), event-driven unpushed-work detection fires first; the scheduled scan runs only as a backstop.
   - Any git push attempted without valid credentials fails loud with a non-zero exit and explicit diagnostic rather than hanging or silently succeeding.
6. **Completeness (`#551`)**: `maturity/host.cue` tracks all 9 canonical components (`host_cli`, `host_domain`, `ansible_driver`, `role_tau_checkout`, `role_git_credentials`, `role_harness_hooks`, `role_worker_color`, `role_unpushed_work`, `role_nightly_drift`).
