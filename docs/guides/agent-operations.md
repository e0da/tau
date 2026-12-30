---
id: guide-agent-operations
kind: guide
status: active
title: Running a Team of Agents
applies_to: repo
depends_on:
  - guide-pr-review
---

# Running a Team of Agents

How the maintainer runs several long-lived agent sessions at once: who talks to the maintainer, how work is recovered when it stalls, and how each agent is defined and retired.

## Starting or resuming a lane

1. Resolve the target repository and read its `AGENTS.md` following [TEP-0](../teps/0-tau-and-overlays.md). Use a repository checkout in that trust boundary.
2. Recover the assignment and latest written handoff. For a Tau wake, confirm the receiving pane's identity, drain its inbox with that pane's explicit `REX_BLOCK`, and acknowledge the handoff. A role label can still belong to the previous session.
3. Verify the repo, stack, PR head, latest review and checks against GitHub. Resume pending reviews or checks from that state. For integration use [#494](https://github.com/e0da/tau/issues/494) and the [review routing procedure](pr-review.md#route-the-review).

## The coordinator

- **One channel.** A **coordinator** session is the single channel between the maintainer and the working agents. It decides logistics only: assigning, waking, restarting, re-running checks, and routing to review. It answers from settled records and cites them.
- **Everything else is the maintainer's.** Scope, design, anything visible outside the repos, anything irreversible or costly, and any unverified claim go to the maintainer as a short decision card.
- **No standing director.** The maintainer holds that authority. For a deep conversation, the maintainer goes straight to the owning agent's session.
- **Disposable.** The coordinator's state lives in a written ledger. It reads the ledger, statuses and check results, never source files or long logs, and restarts fresh when its context grows. Agents the maintainer worked with directly catch the coordinator up through the ledger.

## Recovering work

- **Recover through the existing system.** The coordinator never investigates a problem itself. It escalates in this order:
  1. back to the owning agent;
  2. refer the maintainer to the owner;
  3. start a fresh owner with a clean context;
  4. bring a card to the maintainer and record a miss.
- **Native wake/steer only.** Use the native harness wake/steer bridge to wake or steer a joined agent. Terminal composer input (such as Rex pane typing) is strictly restricted to initial onboarding/bootstrap or a confirmed communications outage last resort — never an eager fallback, and it never counts as wake acceptance success.
- A problem the system couldn't recover is a miss. Its fix is a routing rule backed by a test, so the same stall recovers on its own next time.

## Defining and retiring agents

- **Five parameters.** Every agent definition states its model class, effort, tools, instructions and context. The default is a strong model at low effort with its context loaded up front. Raise effort only on evidence.
- **Sessions retire** at the end of a task, at a context threshold, or at a maximum age. Each role gets a retro on a fixed cadence, and the retro produces proposals.
