Feature: Guarded PR ready mergeability and thin lefthook bridge
  As the maintainer, I can rely on tau pr ready to block conflicting PRs
  and on tau hook <event> to bridge agent harness hooks through lefthook,
  so that every harness hook is layered, pinned, and blocks reliably.

  Scenario: tau pr ready refuses a conflicting draft PR
    Given an approved green draft PR with a valid body and mergeable "CONFLICTING"
    When tau pr ready runs on that PR
    Then tau pr ready refuses the transition with a mergeability error

  Scenario: tau pr ready refuses a draft PR with unknown mergeability
    Given an approved green draft PR with a valid body and mergeable "UNKNOWN"
    When tau pr ready runs on that PR
    Then tau pr ready refuses the transition with a mergeability error

  Scenario: tau pr ready marks a mergeable draft PR ready
    Given an approved green draft PR with a valid body and mergeable "MERGEABLE"
    When tau pr ready runs on that PR
    Then tau pr ready marks the PR ready

  Scenario: tau pr ready refuses a three_principal draft PR with check-run-only tau / review and no visible COMMENT review
    Given a check-run-only three_principal draft PR with a valid body and mergeable "MERGEABLE"
    When tau pr ready runs on that PR
    Then tau pr ready refuses the transition with a review visibility error

  Scenario: tau pr ready succeeds from an overlay checkout without schemas/system_model.cue
    Given an overlay checkout without schemas/system_model.cue
    And an approved green draft PR with a valid body and mergeable "MERGEABLE"
    When tau pr ready runs on that PR from the overlay checkout
    Then tau pr ready marks the PR ready

  Scenario: tau pr ready fails closed when targeting a different repo from an overlay checkout
    Given an overlay checkout without schemas/system_model.cue
    And an approved green draft PR with a valid body and mergeable "MERGEABLE"
    When tau pr ready runs on that PR targeting "e0da/tau" from the overlay checkout
    Then tau pr ready refuses the transition with a missing system model error

  Scenario: tau pr ready fails closed when targeting a repo from a non-git directory
    Given a non-git working directory without schemas/system_model.cue
    And an approved green draft PR with a valid body and mergeable "MERGEABLE"
    When tau pr ready runs on that PR targeting "e0da/tau" from the non-git directory
    Then tau pr ready refuses the transition with a missing system model error

  Scenario: tau pr ready in review_quorum mode fails closed from an overlay checkout without schemas/system_model.cue
    Given an overlay checkout without schemas/system_model.cue
    And an approved green draft PR with a valid body and mergeable "MERGEABLE"
    When tau pr ready runs on that PR in review_quorum mode from the overlay checkout
    Then tau pr ready refuses the transition with a missing system model error

  Scenario: tau pr ready marks a mergeable draft PR ready when merge state is BLOCKED with REVIEW_REQUIRED
    Given a green draft PR with mergeable "MERGEABLE", merge state "BLOCKED", and review decision "REVIEW_REQUIRED"
    When tau pr ready runs on that PR
    Then tau pr ready marks the PR ready

  Scenario: tau pr ready refuses a mergeable draft PR when merge state is BLOCKED without REVIEW_REQUIRED
    Given a green draft PR with mergeable "MERGEABLE", merge state "BLOCKED", and review decision "APPROVED"
    When tau pr ready runs on that PR
    Then tau pr ready refuses the transition with a mergeability error

  Scenario: tau pr ready refuses a draft PR whose merge state is BEHIND
    Given a green draft PR with mergeable "MERGEABLE", merge state "BEHIND", and review decision "REVIEW_REQUIRED"
    When tau pr ready runs on that PR
    Then tau pr ready refuses the transition with a mergeability error

  Scenario: tau pr merge refuses a ready PR whose merge state is BLOCKED
    Given an approved green ready PR with mergeable "MERGEABLE" and merge state "BLOCKED"
    When tau pr merge runs on that PR
    Then tau pr merge refuses the merge with a merge state error

  Scenario: tau hook maps lefthook exit 1 to Claude Code blocking exit 2
    Given lefthook exits 1 with stderr "blocked by ready-gate" for "pre-tool-use"
    When tau hook runs for event "pre-tool-use" with harness "claude" and stdin "{}"
    Then the bridge exits 2 with stderr containing "blocked by ready-gate"

  Scenario: tau hook passes stdout through when lefthook exits 0
    Given lefthook exits 0 with stdout "{\"ok\": true}" for "pre-tool-use"
    When tau hook runs for event "pre-tool-use" with harness "claude" and stdin "{\"tool_name\":\"Bash\"}"
    Then the bridge exits 0 with stdout "{\"ok\": true}" and forwards stdin to lefthook

  Scenario: tau hook fails open when target hook does not exist in lefthook config
    Given lefthook exits 1 with stderr "Error: hook pre-tool-use doesn't exist in the config" for "pre-tool-use"
    When tau hook runs for event "pre-tool-use" with harness "claude" and stdin "{}"
    Then the bridge fails open with exit 0 and stderr containing "doesn't exist in the config"

  Scenario: tau hook fails open when lefthook config is missing with non-zero exit
    Given lefthook exits 1 with stderr "No config files with names [\"lefthook\"] have been found" for "pre-tool-use"
    When tau hook runs for event "pre-tool-use" with harness "claude" and stdin "{}"
    Then the bridge fails open with exit 0 and stderr containing "No config files"

  Scenario: tau hook fails open when lefthook reports missing config on stdout
    Given lefthook exits 0 with stdout "No config files with names [\"lefthook\"] have been found" for "pre-tool-use"
    When tau hook runs for event "pre-tool-use" with harness "claude" and stdin "{}"
    Then the bridge fails open with exit 0 and stderr containing "No config files"

  Scenario: tau hook fails open outside a git repository
    Given lefthook exits 128 with stdout "fatal: not a git repository (or any of the parent directories): .git" for "pre-tool-use"
    When tau hook runs for event "pre-tool-use" with harness "claude" and stdin "{}"
    Then the bridge fails open with exit 0 and stderr containing "not a git repository"
