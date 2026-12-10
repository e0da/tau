---
id: tep-0008
kind: tep
status: draft
title: Hosts as Desired State
applies_to: repo
depends_on:
  - tep-0000
  - tep-0002
  - tep-0003
  - tep-0004
  - tep-0007
occurrences:
  - date: 2026-12-10
    ref: https://github.com/e0da/tau/blob/main/docs/teps/0008-hosts-as-desired-state.md
    note: "A host that runs private CI needed server settings (never sleep, restart after power loss, wake on network) applied by hand. Nothing recorded which settings it should have, or noticed when one changed."
glossary:
  - term: Desired state
    definition: "What a host should be: its settings, services, packages and checkouts, as data. `tau host sync` makes the host match it; `--check` reports the drift."
  - term: Host role
    definition: "A named set of desired state for one purpose, such as server or workstation. Hosts and roles are many-to-many: a host has any number of roles, and a role applies to any number of hosts."
  - term: Privileged step
    definition: "A step of a sync that needs administrator rights. It is never run unattended: the sync prints it for a person to run and reports it as drift until it is done."
---

# TEP-0008: Hosts as Desired State

## Summary

Two resources, **host** (a machine, as the glossary already defines it) and **role**, and the many-to-many assignment between them. A host gets the `sync` verb. `tau host sync <host>` makes the host match its **desired state**, idempotently, and `tau host sync <host> --check` reports drift and fails, so it runs nightly as a check. Desired state is data, not a script per machine: a host's desired state is the merge of all its **roles** (server, workstation, and any others) plus its own values, with TEP-0002's rules: two roles that set the same key conflict unless one declares an override with a reason, and a guarantee can't be overridden. tau holds the machinery and the drivers. An overlay holds the roles' and hosts' values. **Privileged steps** are isolated and handed to a person; everything else runs unattended.

## Motivation

The maintainer's questions: how to manage the settings applied to a machine, and how to generalize that so it isn't specific to one host.

The first case is a host that runs private CI. It must never sleep, must restart after a power failure, and must wake on network access. Those settings were applied by hand with `pmset`. Nothing records them, nothing notices when an OS update or a change by hand resets one, and the next server would be set up from memory. The same applies to its launchd jobs, Homebrew packages and repo checkouts.

## Requirements

- **REQ-1** `tau host sync <host>` makes the host match its desired state. Running it twice changes nothing the second time.
- **REQ-2** `tau host sync <host> --check` changes nothing, prints each difference, and exits non-zero on any drift (TEP-0003's `sync`). It runs nightly on each host as a check.
- **REQ-3** Hosts and roles are many-to-many. A host's desired state is the merge of all its roles, in the order the host declares, plus its own values.
- **REQ-3a** Two of a host's roles that set the same key to different values conflict, and the merge refuses, naming both roles, unless the later one declares an override of that key with a reason. The host's own values override a role's only the same way. The sync records every declared reason.
- **REQ-3c** A role may include other roles. Includes form a directed acyclic graph; a cycle is refused, naming its roles. A role's merged state is its includes, depth-first in the order it lists them, then its own values, with the conflict and guarantee rules of REQ-3a and REQ-3b. A role reached twice (two includes share it) is merged once, at its first position.
- **REQ-3b** A key a role guarantees can't be overridden by another role or by the host. The merge refuses, naming the role that guaranteed it (TEP-0002).
- **REQ-4** tau holds the resource, the merge, and one driver per kind of state. It names no host. The overlay holds the role and host values.
- **REQ-5** A step that needs administrator rights is never run unattended. The sync prints the exact command for a person to run, and `--check` reports it as drift until it is done.
- **REQ-6** Every driver is a port with a fake and a contract suite (TEP-0004, TEP-0007), so the merge and the sync are tested without touching a real machine.

## Model

Two registries, `hosts` and `roles`. The assignment is the host's `roles` list, so a role names no host and can apply to any number of them.

```cue
hosts: [Name=string]: #Host
roles: [Name=string]: #Role

#Host: {
	roles: [...string]                 // the assignment, many-to-many; merged in this order
	values: #State
	overrides?: [string]: string       // key -> reason, overriding a value a role set
}

#Role: {
	values: #State
	includes?: [...string]             // other roles, merged first, depth-first; no cycles
	overrides?: [string]: string       // key -> reason, overriding an earlier role's value
	guarantees?: [...string]           // keys no other role and no host may override
}

#State: {
	power?: {sleep?: "never" | int, autorestart?: bool, womp?: bool}
	jobs?: [Name=string]: {program: [...string], keep_alive?: bool}
	packages?: [...string]
	checkouts?: [Path=string]: {repo: string, ref?: string}
}
```

Roles stay granular, and an aggregate role keeps assignments simple. Example roles an overlay would declare:

- **never-sleep:** `power.sleep: "never"`, a guarantee.
- **autorestart:** `power.autorestart: true`.
- **wake-on-network:** `power.womp: true`.
- **ci-runner:** the runner's launchd job and its checkout.
- **server:** `includes: [never-sleep, autorestart, wake-on-network]`.
- **ci-host:** `includes: [server, ci-runner]`. The private-CI host is assigned this one role.
- **workstation:** the OS defaults; nothing to declare.

### Aggregate roles are roles

An aggregate ("metarole") is a role whose content is mostly includes. A separate type was considered and rejected: it would merge by the same rules, so it adds a second word and a second schema for no new behavior. A host's `roles` list is itself an unnamed aggregate, so one rule covers both. If aggregates ever need something roles can't have, such as refusing values of their own, that is the time to split them.

## Naming (TEP-0003)

- **host:** the registered term *Host* (a machine). The resource reuses it rather than adding "machine", so one word has one meaning.
- **role:** a new resource. The bare word is unused in the registry; the term is registered as *Role* (a named set of desired state) when the resource is built.
- **The assignment** is a field, `host.roles`, not a third resource: it has no data of its own beyond order. A role's `includes` is the same shape between roles.
- **Verbs:** `host sync` and `host sync --check`; `host list`, `host get`, `role list` and `role get` read the registries.

## Drivers

| Kind of state | Driver | Privileged |
| :--- | :--- | :--- |
| `power` | `pmset` (read with `pmset -g`) | Writing it: yes |
| `jobs` | launchd: a user agent's plist and `launchctl bootstrap` | No (user agents only) |
| `packages` | Homebrew (`brew bundle`) | No |
| `checkouts` | git (clone, fetch, check out the ref) | No |

Each driver reads the current state, compares it with the desired state, and returns a plan: a list of steps, each marked privileged or not. `sync` runs the unprivileged steps and prints the privileged ones. `--check` prints the whole plan and runs nothing. A plan is data, so the fake and the contract suite check it without a real machine.

## Placement

- **tau:** the `host` resource, the merge, the drivers, the roles' schema, and the nightly check's wiring. No host names, no role values.
- **The overlay:** each role's values and each host's roles and values, in the overlay that holds private config.
- **First consumer:** the private-CI host, with role server.

## Rigor (TEP-0007)

The nightly `--check` is a new check, so it declares the four tests:

1. **Evidence:** a server that sleeps stops running CI, and a setting reset by an OS update goes unnoticed until a run is missed. That is a real, costly miss.
2. **Deterministic and cheap:** each driver reads current state with one read-only command; the check takes seconds.
3. **Low false positives:** it compares declared values with read values, so a finding is a real difference. A value an OS reports in more than one form is normalized by its driver.
4. **Stable domain:** power settings, launchd, Homebrew and git checkouts change slowly.

Not every setting earns a driver. A setting joins desired state when losing it has cost something, not because it could be declared.

## Considered

- **nix-darwin:** complete, declarative and reproducible, covering packages, defaults and services. Rejected for now because it adds Nix (a second package manager, its language and its store) for a handful of settings on a few hosts. Revisit it when several machines need many packages and many system defaults kept in step, which is the point where tau would be rebuilding it.
- **Ansible:** mature and agentless, but it is built for fleets over SSH, brings its own inventory and YAML language, and runs outside tau's resource model, so its checks wouldn't join tau's report.
- **Imperative scripts:** one script per host is what exists today. It isn't idempotent, can't report drift, and copies the same settings into each host's script.

## Rollout

1. The `host` resource and the merge, with a fake driver. Red checks: a host whose role guarantees `power.sleep` and whose own values override it is refused; a host with two roles that set the same key differently, with no declared override, is refused; a role that includes itself through another is refused.
2. The `power` driver, with privileged steps printed. Then `--check` nightly on the private-CI host.
3. The `jobs`, `packages` and `checkouts` drivers, one per change, each when a host needs it.

## Minimalism test

1. **Value:** it records settings that today live only on the machine, and catches drift that today is found by a missed CI run.
2. **No added steps:** setting up a host becomes one command plus any printed privileged steps, replacing steps done by hand.
3. **Removable:** if the nightly check never finds drift in a year, drop the check and keep `sync` for setting up new hosts. If tau starts rebuilding nix-darwin, switch to it.
