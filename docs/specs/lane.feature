Feature: Agent Lane Reconciliation and Planning
  Pure domain reconciliation of desired and recorded lanes against observed
  reality (panes, worktrees, branches, pull requests, and harness screens).

  Scenario: Miss 1 — lane working tree outside configured agent root is flagged as wrong place
    Given the configured agent root is "/Users/alice/src/agents"
    And a recorded active lane "lane-1" owns worktree "/Users/alice/src/tau"
    When the reconciler observes worktree "/Users/alice/src/tau" on branch "feat/oops"
    Then drift includes "wrong_place" for "/Users/alice/src/tau"
    And the tidy plan contains no destructive action for "/Users/alice/src/tau"

  Scenario: Miss 2 — lane stuck at a harness folder-trust prompt is flagged with screen text
    Given the configured agent root is "/Users/alice/src/agents"
    And a recorded active lane "lane-2" owns pane "pane-trust"
    When the reconciler observes pane "pane-trust" stuck on "trust_prompt" with text "Do you trust the files in this folder?"
    Then drift includes "stuck_harness" for "pane-trust" mentioning "Do you trust the files in this folder?"

  Scenario: Miss 3 — orphaned branches with unpushed commits are reported and never deleted
    Given the configured agent root is "/Users/alice/src/agents"
    And no lanes are recorded
    When the reconciler observes 2 orphaned branches:
      | repo | branch         | unpushed | clean |
      | tau  | feat/unpushed  | 3        | true  |
      | tau  | feat/pushed    | 0        | true  |
    Then drift includes "orphaned_resource" for "tau:feat/unpushed" with unpushed count 3
    And the tidy plan deletes branch "tau:feat/pushed"
    And the tidy plan contains no destructive action for "tau:feat/unpushed"

  Scenario: Finished lane whose PR merged is cleaned up by tidy
    Given the configured agent root is "/Users/alice/src/agents"
    And a recorded active lane "lane-done" owns worktree "/Users/alice/src/agents/tau.done" and branch "tau:feat/done" and PR "tau#42"
    When the reconciler observes PR "tau#42" is merged and worktree "/Users/alice/src/agents/tau.done" is clean with 0 unpushed commits
    Then drift includes "finished_but_held" for "lane-done"
    And the tidy plan removes worktree "/Users/alice/src/agents/tau.done" and branch "tau:feat/done"

  Scenario: WIP cap reports over_cap when PRs awaiting human review reach the limit
    Given the configured agent root is "/Users/alice/src/agents"
    And the WIP cap is 4 PRs awaiting human review
    When the reconciler observes 4 open PRs awaiting human review
    Then drift includes "over_cap"

  Scenario: Retiring a lane with open PRs or unpushed commits requires a handoff owner
    Given a recorded active lane "lane-open" owns PR "tau#99"
    When planning retirement for "lane-open" without a handoff owner while PR "tau#99" is open
    Then retirement is refused because a handoff owner is required
    When planning retirement for "lane-open" with handoff owner "alice" while PR "tau#99" is open
    Then the retire plan writes the handoff before releasing resources
