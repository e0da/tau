---
id: tep-0007
kind: tep
status: draft
title: Burn-Downs and Derived Verification Structure
applies_to: repo
depends_on:
  - tep-0000
  - tep-0001
  - tep-0003
  - tep-0004
occurrences:
  - date: 2026-12-10
    ref: https://github.com/e0da/tau/pull/263
    note: "TEP-0004's rollout needed a report-only count of contract breaks and layout problems on every PR. It was built as a one-off for one TEP."
  - date: 2026-12-10
    ref: https://github.com/e0da/tau/pull/229
    note: "A check that every app module is a registered resource found one unregistered module. Rules like it start with debt and need a way in that isn't an ignore list."
glossary:
  - term: Burn-down
    definition: "A count of one class of debt, measured by a named check on every PR, with a target of zero or a budget and an owner. At zero the check becomes required and the count's report is deleted."
  - term: Burn-down registry
    definition: "The CUE registry of burn-downs: what each counts, the check that counts it, its target, its owner, and how it meets the four rigor tests."
  - term: Report mode
    definition: "A check run that prints a count of what it would fail on and exits zero, so a rule can measure its debt before it gates."
  - term: Rigor tests
    definition: "The four tests a new check or burn-down declares it meets: evidence, deterministic and cheap, low false positives, stable domain."
makes_stale:
  - tep-0001
  - tep-0004
---

# TEP-0007: Burn-Downs and Derived Verification Structure

## Summary

Every check that starts with debt enters through one mechanism, a **burn-down**: a registered count, reported on every PR, that must not rise and that turns the check into a required gate when it reaches zero. A new check or burn-down earns its place by declaring how it meets four **rigor tests**, so rigor is applied where it pays and not everywhere it could be. The tests tau writes follow from the architecture: a conformance suite per port, a spec scenario per CLI command, model tests only for stable protocols, and coverage and mutation on hotspots instead of a unit test per module. Each test kind maps to one tier and one folder.

The maintainer's framing: the vocabulary's rigor can be brought to everything, but overeager application can cost more than it earns. This TEP is where that tradeoff is decided, case by case, in the open.

## Motivation

1. **Debt gets one-off machinery.** TEP-0004's rollout needed a report-only count on every PR, so #263 built `architecture:burndown` for that TEP alone: its own module, task and CI job. The next rule with debt (TEP-0003's vocabulary checks, the resource registration check in #229) would build another.
2. **Exemptions are scattered and silent.** Today an exemption is an ignore entry in one of several formats, and nothing counts them or asks for a reason. On `main` at the time of writing:

   ```sh
   git grep -c '# noqa' -- 'py/*.py'                                  # 3 lines
   git grep -h '# noqa' -- 'py/*.py' | grep -vE '# noqa: [A-Z0-9, ]+ *[-—]'   # 2 with no reason
   git grep -cE '# (type: ignore|pyright: ignore)' -- 'py/*.py'       # 72 lines
   ```

   Ruff's `per-file-ignores` and import-linter's `ignore_imports` hold more, each in its own format.
3. **Checks are added for tidiness.** Nothing asks a new check to show it would have caught a real miss, so a check can cost more in false positives and upkeep than it saves.
4. **Test placement is per author.** TEP-0004 places tests under `tests/unit/<layer>/` with no rule for which kind a module needs. That invites a unit test per module, which mostly re-asserts the implementation, while ports lack conformance suites and CLI commands lack scenarios.

## Requirements

- **REQ-1** Every burn-down is a registry entry naming what it counts, the check that counts it, its target (zero, or a budget with a reason), and its owner.
- **REQ-2** Every check can run in report mode and print its count.
- **REQ-3** One CI report lists every burn-down's count on each PR, with its change from the base, and flags any rise. It never fails on a count.
- **REQ-4** A burn-down at zero turns its check into a required gate in the same change, and its registry entry is deleted.
- **REQ-5** New debt enters only as a burn-down. A new ignore list, or a new entry in an existing one, without a registered burn-down is refused.
- **REQ-6** A new check or burn-down declares how it meets each rigor test, in the registry, the way an override declares its reason (TEP-0002). The registry check refuses an entry that leaves one undeclared.
- **REQ-7** Each test kind maps to one tier (TEP-0001) and one folder (TEP-0004), and is required by the architecture, not by module count.

## The burn-down registry

`schemas/burndowns.cue` is a TEP-0002 registry: entries are added under owned names and never edited in place by an overlay.

```cue
#Burndown: {
	counts:  string & !=""         // what one unit of debt is
	check:   string & !=""         // the command that counts it, in report mode
	target:  0 | {budget: int & >0, reason: string & !=""}
	owner:   string & !=""
	rigor:   #Rigor
	report_only?: true             // never becomes a required gate
}

#Rigor: {
	evidence:      string & !=""   // the real or costly miss it catches
	deterministic: string & !=""   // why it is deterministic and how cheap it runs
	precision:     string & !=""   // why its false positives are rare
	stable:        string & !=""   // why its domain won't churn under it
}
```

A count only falls. The report compares each count with the base's, so a PR that raises one is flagged in review, and the burn-down's owner decides whether the rise is accepted.

## The four rigor tests

A check that fails any of these costs more than it earns, so it is not added:

1. **Evidence.** It catches a real miss (cite it) or a costly one (say what it costs). Tidiness alone is not evidence.
2. **Deterministic and cheap.** Same input, same result, within its tier's budget (TEP-0001).
3. **Low false positives.** A finding is almost always worth fixing. A check whose findings are routinely exempted fails this test.
4. **Stable domain.** What it checks changes slowly. A check over a domain still being designed waits until the design settles.

The declarations are checked for presence, not judged by a machine. Review judges them, the same way it judges an override's reason.

## Derived verification structure

Which tests exist follows from the architecture, so a new port or command brings its tests with it and nothing else is mandated:

| Test kind | Required for | Tier | Folder |
| :--- | :--- | :--- | :--- |
| Conformance suite | Each port: one suite, run against every driver and the fake | T2 (fake and changed drivers); T4 (every real driver) | `tau/testing/conformance/<port>.py` |
| Fake | Each port | (used by the others) | `tau/testing/fakes/<port>.py` |
| Spec scenario | Each CLI command: at least one Given/When/Then scenario | T1 (changed); T2 (all) | `tests/specs/` |
| Model test | Protocols marked `stable` in the architecture registry only | T1 (changed models); T4 (full exploration) | `tests/models/` |
| Unit test | Not mandated. Written where coverage or mutation on a hotspot shows a gap | T1 | `tests/unit/<layer>/` |
| Coverage and mutation | Hotspots: modules ranked by churn and defects | T2 (coverage); T4 (mutation) | (reports) |

This amends TEP-0001's tier table (each tier's contents are derived from this table) and TEP-0004's layout (tests are placed by kind, and `tests/unit/` holds only tests a hotspot earned).

## Initial burn-downs

| Burn-down | Counts | Target | Gates at zero |
| :--- | :--- | :--- | :--- |
| `architecture` | TEP-0004's contract breaks and layout problems (`architecture:check --report`, today #263's `architecture:burndown`) | 0 | yes |
| `exemptions` | Check exemptions (`noqa`, type-checker ignores, per-file ignores, import-linter ignores) without a reason | 0 | yes |
| `nits` | Open issues labelled `nit` | budget, owner-set | no |
| `decision-guidance` | Standing decisions that name no guidance file, or name one that doesn't exist | 0 | yes |
| `vocabulary` | Identifiers and defined terms that break TEP-0003's derivation. Prose is never counted | 0 | yes |
| `open-pr-age` | Days the oldest open PR has been open | report only | never |
| `slow-tests` | Tests over their tier's per-test budget | report only | never |

The vocabulary burn-down is limited to identifiers and defined terms on purpose: a prose check would fail the false-positive and stable-domain tests.

## What this reconsiders

- **`architecture:burndown` (#263)** becomes the first registry entry, run as `architecture:check --report`. Its module, task and CI job fold into the one report.
- **Ignore lists** stop being a place debt can hide: each becomes a counted burn-down or is emptied.
- **TEP-0004's `tests/unit/<layer>/`** no longer implies a unit test per module.

## Rollout

1. The registry schema, with `architecture` as its only entry, and report mode for `architecture:check`. The red check: a registry entry missing a rigor declaration fails `cue vet`.
2. The one CI report, replacing #263's job.
3. The `exemptions` burn-down, and REQ-5's refusal of an unregistered new ignore.
4. The remaining initial burn-downs, one per change.
5. TEP-0001's tier table and TEP-0004's layout updated to point at the derived structure.

## Minimalism test

1. **Value:** it replaces per-TEP burn-down machinery (#263) and scattered, uncounted ignore lists, and it stops checks that cost more than they catch.
2. **No added steps:** a check's author already writes its ignore list; a registry entry replaces it. A PR author reads one report instead of several.
3. **Removable:** each burn-down deletes itself at zero. If the registry ever holds only report-only entries, fold the report into CI telemetry and delete the registry.
