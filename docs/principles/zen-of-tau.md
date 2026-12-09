---
id: principle-zen-of-tau
kind: principle
status: proposed
title: The Zen of Tau
applies_to: repo
depends_on:
  - principle-engineering
---

# The Zen of Tau

These principles are written for AI agents, not people.

An agent is not a person. It starts each session with no memory. It copies the nearest example it loaded. Its typing is free; human review attention is the scarce resource. It is fluently wrong. It routes around obstacles easily. It anchors on its first hypothesis. It reads text literally. It is cheap to run in parallel, but its context is bounded.

Each principle below carries a short "why for agents" line.

## 1. What isn't written doesn't exist.

*Why for agents:* the next session starts with no memory. Only the repo carries over.

## 2. Fix the problem, not the path around it.

A workaround is a new concept. It needs a written reason and an owner.

Example: `mise` failed once to install `uv`, so an agent installed `uv` from Homebrew. Now the repo had two ways to get `uv`, and nobody noticed. That breaks the Principle of Least Surprise.

*Why for agents:* routing around an obstacle is easy for an agent, and the detour is invisible to the next reader.

## 3. Read the local rules before copying an example.

The nearest example is often the old way.

*Why for agents:* an agent copies what it loaded first. The rules say what is current; the example may not.

## 4. One obvious way.

A second way spreads.

*Why for agents:* agents copy what they see. Every extra way gets copied too.

## 5. Never trust your own "done".

Proof comes from outside the agent: a test, a script, or a verifier with no shared context.

*Why for agents:* an agent is fluently wrong. Its confidence is not evidence.

## 6. Make failure loud.

A skipped check is a failure, never a pass.

*Why for agents:* an agent reads a quiet result as success, and moves on.

## 7. Spend the human's attention, not the agent's typing.

Optimize for review. Small diffs, clear receipts, one concern per change.

*Why for agents:* typing is free for an agent. Review is the human's scarce resource.

## 8. Every rule carries its reason.

*Why for agents:* an agent reads rules literally. Without the reason, it cannot tell the edge cases.

## 9. Turn each miss into a check.

A test, a lint, a schema, or a gate. A note alone is not enough.

*Why for agents:* the next session will not remember the miss. A check will catch it.

## 10. Keep the scope narrow.

*Why for agents:* context is bounded, and an agent anchors on its first hypothesis. A narrow task leaves room to see when that hypothesis is wrong. Parallel agents are cheap; wide ones are not.

## 11. Layers inherit, then overlay.

One or more layers may overlay tau. Their exact shape (stacks or graphs) is not settled.

A layer knows and documents only the layers beneath it, never those above. So tau names no layer above it.

A layer may extend these principles. It may never contradict them.

*Why for agents:* an agent reads every name it finds as a dependency. Naming an upper layer would leak it downward.

## Sources

Distilled from the Zen of Python (PEP 20), Ruby's Principle of Least Surprise, the Rails Doctrine, the Unix philosophy, Go Proverbs and the Zen of Zig, filtered for agents.

- **Kept:** one obvious way, least surprise, explicit over implicit, errors never pass silently, do one thing well.
- **Flipped:** Go's "a little copying is better than a little dependency". Copying is free for agents but costs review, so prefer one shared piece.
- **Dropped:** programmer happiness, and taste that is not written down. Neither reaches an agent.
