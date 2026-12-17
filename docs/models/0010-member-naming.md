---
id: model-0010-member-naming
kind: model
status: draft
title: Formal Model of One Member Name Across the Harness, the Terminal and the Bus
applies_to: repo
depends_on:
  - adr-0003
  - guide-model-to-ship
  - model-0007-bus
evidence:
  - py/tests/test_member_naming_model.py
---

# Formal Model: Member Naming

The Stage 2 model for #466. A session's name is its bus member's label (#459). A join shows that name on every surface a human looks at: the harness title (Claude Code's session title, set at start), and the terminal's block label and color. When the bus is reachable, the name is held as the member's label, and a clash is refused. Verified by an exhaustive explicit-state search, with each invariant holding and a seeded defect producing a counterexample, in `py/tests/test_member_naming_model.py` (`mise run model:check`).

## Why naming can't wait for the bus

A host may have no bus leaf yet, or the hub may be unreachable. Naming must still work, so a join always writes the surfaces. When it can't reach the bus, it says plainly that uniqueness wasn't checked. The clash check then runs as soon as the bus is back. A name is therefore either **checked** (held on the bus) or **unchecked** (shown, not yet held).

## State space

- **Pane:** its name, its title, its block label, and whether the bus has checked the name. Two panes.
- **Bus:** up or down, and can go down once. It holds (label, member) pairs.
- **Steps:**
  - **Join:** choose a name and write the title and label. If the bus is up, claim the label; a clash refusal renames the pane to a free name.
  - **Torn write:** the title is set but the label write fails.
  - **Recheck:** an unchecked name is claimed once the bus is back.
  - **Member check:** a surface that disagrees with the name is rewritten.
  - **Outage:** the bus goes down, and later comes back.

## Invariants

1. **Surfaces agree with the bus down.** A pane that joins while the bus is down still shows its name. *Seeded defect:* naming only through the bus leaves the pane unnamed.
2. **No shared checked label.** Two checked members never hold one name. *Seeded defect:* no clash refusal.
3. **Names settle.** From every reachable state, a state where every name is unique, checked, and agrees on every surface is reachable. *Seeded defects:* an unchecked name is never rechecked after the bus returns, and a torn write is never repaired.

## Scope

Two panes, two names, one outage and one torn write. Invariant 3 is "can still settle" (AG EF): it assumes the bus eventually comes back and `member check` eventually runs. Color has no programmatic path in Claude Code, so the launcher types `/color` once at pane birth (#466). That isn't modelled: it is cosmetic, and it can't clash.
