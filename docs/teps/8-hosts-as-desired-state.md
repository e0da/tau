---
id: tep-8
kind: tep
status: draft
title: Hosts as Desired State
applies_to: repo
depends_on:
  - tep-11
  - tep-2
  - tep-3
  - tep-4
  - tep-7
occurrences:
  - date: 2026-12-10
    ref: https://github.com/e0da/tau/pull/296
    note: "A host that runs private CI needed server settings (never sleep, restart after power loss, wake on network) applied by hand. Nothing recorded which settings it should have, or noticed when one changed."
glossary:
  - term: Desired state
    definition: "What a host should be: its settings, services, packages and checkouts, declared as Ansible roles and inventory. `tau host apply` makes the host match it; `tau host check` fails on any drift."
  - term: Host role
    definition: "An Ansible role that declares one piece of a host's desired state, such as never sleeping. An aggregate role is a role whose content is its dependencies. Hosts and roles are many-to-many through inventory groups."
  - term: Privileged step
    definition: "A task that needs administrator rights. It runs only in an apply a person starts, which prompts for the password; it is never stored. Until then, `tau host check` reports it as drift."
---

# TEP-8: Hosts as Desired State

## Summary

tau **adopts Ansible** as the engine for a host's desired state and adds a thin wrapper: `tau host plan <host>`, `tau host apply <host>` and `tau host check <host>`. `check` runs nightly and fails on any drift. Desired state is data, not a script per machine: granular **host roles** (never-sleep, autorestart, wake-on-lan, plus generic workstation/agent host roles) compose into aggregate roles through role dependencies, and a host gets its roles from the inventory groups it belongs to, so hosts and roles are many-to-many. tau holds the wrapper, the general rules, and the generic host roles (roles 1–5). Overlays supply inventory, host names, credential sources, colour cycles, and overlay-specific modules/roles as data. OpenTofu stays the tool for cloud and API resources.

The maintainer's questions: how to manage the settings applied to a machine, and how to generalize that so it isn't specific to one host.

## Motivation

The first case is a host that runs private CI. It must never sleep, must restart after a power failure, and must wake on network access. Those settings were applied by hand with `pmset`. Nothing recorded them, nothing noticed when an OS update or a change by hand reset one, and the next server would be set up from memory. The same applies to its launchd jobs, Homebrew packages and repo checkouts.

## The spike

Before this TEP was written, a spike ran the design against the real host (macOS 26, ansible-core 2.22 installed with uv, community.general 14.1.0):

- Granular roles `never_sleep`, `autorestart` and `wake_on_lan`; an aggregate role `server` whose only content is its dependencies on them; an inventory group `server` holding the host; one throwaway launchd user agent.
- `ansible-playbook --check --diff` (the plan) ran without administrator rights and showed exactly the three power keys that differed, as a before and after diff. After a person ran the privileged apply, the plan showed 0 changes.
- The launchd agent applied, re-planned with 0 changes, was removed, and re-planned with 0 changes. Nothing else on the host was touched.

macOS gaps it found, and how each is handled:

1. **No `pmset` module.** A `command` task is skipped in check mode, so a plan can't see power drift. A small module (about 40 lines) reads `pmset -g custom`, reports a diff in check mode, and writes only the keys that differ.
2. **`community.general.launchd` isn't idempotent for an interval agent.** The agent is "stopped" between runs, so `state: started` reports a change every time. A read-only `launchctl print` probe, then `launchctl bootstrap` or `bootout` only when needed, is idempotent.
3. **The same module fails in check mode** on a plist an earlier task in the plan would create. The probe pattern avoids it.
4. **`--check` exits 0 on drift.** `tau host check` reads the run's result and fails when any task would change.
5. **Role names must use underscores** (`never_sleep`). ansible-core's ssh-agent module imports `cryptography`'s DSA primitives, which prints a deprecation warning on every run. The overlay silences only that warning, by message, base class and module (`PYTHONWARNINGS` can't name `cryptography`'s own class, because it is parsed before site-packages load), and removes the filter when ansible-core stops importing DSA.

## Requirements

- **REQ-1** `tau host plan <host>` runs Ansible in check and diff mode and prints the plan. It never needs administrator rights.
- **REQ-2** `tau host apply <host>` runs the roles. Running it twice changes nothing the second time.
- **REQ-3** `tau host check <host>` runs the plan and exits non-zero when any task would change. It runs nightly on each host as a check.
- **REQ-4** Hosts and roles are many-to-many: a host's roles are the roles of every inventory group it is in. A role may depend on other roles; an aggregate role is a role whose content is its dependencies.
- **REQ-5** A task that needs administrator rights runs only in an apply a person starts, which prompts for the password (`--ask-become-pass`). The password is never stored or piped. The plan reads without it, so the task shows as drift until it is applied.
- **REQ-6** tau holds the wrapper, the rules below, and the generic host roles (roles 1–5: tau checkout, git credentials, harness hooks, worker launch colour, unpushed-work detection, and nightly drift wiring). It names no host, overlay, or credential secret. Overlays supply inventory, host names, credential sources, colour cycle, and overlay-specific roles/modules as data.
- **REQ-7** Role key merging aligns with TEP-2 `ConfigContribution` (`#297`): `guarantees` maps `[key]: reason` (each reason non-empty), undeclared same-key overrides are refused even on equal values, a key marked as guaranteed cannot be overridden, and list keys (`packages`) union with deduplication. See Merge rules for how this is checked.
- **REQ-8** Failures are classified and never retried (`retries == 0`). `ProbeFailed` (exit 1) is a distinct state from `Drift` (exit 4) and `Clean` (exit 0). Repeating the same classified failure cause twice opens an issue.
- **REQ-9** Unpushed-work detection is event-first (`SessionEnd`, `pre-push` where the harness provides an event), with a scheduled scan as backstop only. Credential-less pushes fail loud.

## Mapping onto Ansible

| Design element | Ansible |
| :--- | :--- |
| Host | An inventory host; the registered term *Host* (a machine) |
| Role | A role |
| Aggregate role | A role whose `meta/main.yml` lists dependencies and that has no tasks |
| Assignment, many-to-many | Inventory groups: a host in several groups gets each group's roles |
| Merge order | Role dependencies run depth-first, in the order listed. A role reached twice runs once (Ansible's default without `allow_duplicates`) |
| Plan | `ansible-playbook --check --diff` |
| Apply | `ansible-playbook`, with `--ask-become-pass` when a privileged task is due |
| Drift check | The plan, failing when any task reports a change |
| Cycle refused | Ansible refuses a recursive role dependency |

## Merge rules

Ansible has no conflict rule between roles: two roles that set the same setting both run, and the last one wins. `tau host` enforces TEP-2 `ConfigContribution` (`#297`) merge semantics before execution:

- `guarantees` maps `[key]: reason`, where every reason is a non-empty string; guaranteed keys cannot be overridden by any other role.
- Undeclared same-key overrides are refused even when both roles specify equal values; an override must be explicitly declared with a non-empty reason.
- List keys such as `packages` merge via deduplicated set union.

## Placement

- **tau:** `tau host plan|apply|check`, the rules above, the nightly check's wiring, and generic host roles (roles 1–5: tau checkout, git credentials, harness hooks, worker launch colour with a generic default palette, unpushed-work detection, and nightly drift). No host names, overlay names, or inventory.
- **Overlays:** inventory, host names, credential sources, colour cycle data, overlay-specific roles, any host-OS modules (`pmset`, the launchd pattern), and pinned Ansible collections.
- **OpenTofu** stays the tool for cloud and API resources. Ansible covers what runs on a host.
- **First consumer:** the private-CI host, in the `server` group.

## Rigor (TEP-7)

The nightly `tau host check` is a new check, so it declares the four tests:

1. **Evidence:** a server that sleeps stops running CI, and a setting reset by an OS update goes unnoticed until a run is missed. That is a real, costly miss.
2. **Deterministic and cheap:** each task reads current state with a read-only command; the spike's plan took seconds.
3. **Low false positives:** a finding is a real difference between declared and read state. The spike's plan showed exactly the keys that differed.
4. **Stable domain:** power settings, launchd, Homebrew and git checkouts change slowly.

Not every setting earns a role. A setting joins desired state when losing it has cost something, not because it could be declared.

## Considered

- **Build tau's own drivers and merge** (this TEP's first draft): a `host` and `role` model in CUE, a driver port per kind of state, and TEP-2's merge. Rejected: it rebuilds what Ansible already provides (idempotent tasks, check and diff, roles, dependencies and inventory), and the spike showed Ansible's gaps on macOS are small enough to fill with one module and one pattern.
- **Terraform or OpenTofu for hosts:** the right tool for cloud and API resources, and kept for those. There is no good provider for a macOS host's own settings.
- **pyinfra:** Python-native and agentless, and close to what's needed, but smaller, with fewer macOS modules, so more of its gaps would be filled by hand.
- **nix-darwin:** complete, declarative and reproducible, but it adds Nix (a second package manager, its language and its store) for a handful of settings on a few hosts. Revisit it when several machines need many packages and many system defaults kept in step.
- **Puppet, Chef and Salt:** built for fleets, with an agent or a server to run. More machinery than a few hosts need.
- **Imperative scripts:** what existed. They aren't idempotent, can't report drift, and copy the same settings into each host's script.

## Rollout

1. The overlay's roles, inventory and `pmset` module, from the spike. Red check: `tau host check` on the private-CI host fails while its power settings differ.
2. `tau host plan|apply|check`, wrapping `ansible-playbook` and failing `check` on any change. Green: the same check passes after the privileged apply.
3. `tau host check` nightly on each host.
4. Roles for jobs, packages and checkouts, each when a host needs it.

## Minimalism test

1. **Value:** it records settings that today live only on the machine, and catches drift that today is found by a missed CI run.
2. **No added steps:** setting up a host becomes one apply plus a password prompt when a privileged task is due, replacing steps done by hand.
3. **Removable:** if the nightly check never finds drift in a year, drop it and keep `apply` for setting up new hosts. If several machines come to need many packages and defaults kept in step, revisit nix-darwin.
