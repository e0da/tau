Feature: Spike-trunk peel workflow (tau git peel and git-peel)
  As a developer or agent peeling shippable PRs off a spike trunk,
  I can run tau git peel {new,fix,sync,status} (and the git-peel wrapper)
  so that peeling, review fixes, and post-merge syncing are repeatable and safe.

  Scenario: Extract a peel from a spike trunk and re-base trunk onto it
    Given a git repository with a spike trunk changing "a.txt" and "b.txt"
    When I peel "peel-a" from "spike" onto "main" for paths "a.txt" with message "feat: peel a"
    Then branch "peel-a" contains "a.txt" from the spike and not "b.txt"
    And branch "spike" still has the full spike tree for "a.txt" and "b.txt"
    And "peel-a" is an ancestor of "spike"

  Scenario: Stack a second peel on top of an existing peel
    Given a git repository with a spike trunk changing "a.txt" and "b.txt"
    And I peel "peel-a" from "spike" onto "main" for paths "a.txt" with message "feat: peel a"
    When I peel "peel-b" from "spike" onto "peel-a" for paths "b.txt" with message "feat: peel b"
    Then branch "peel-b" contains "a.txt" and "b.txt" from the spike
    And "peel-a" is an ancestor of "peel-b"
    And "peel-b" is an ancestor of "spike"

  Scenario: Append a review fix while retaining the original peel revision
    Given a git repository with a spike trunk changing "a.txt" and "b.txt"
    And I peel "peel-a" from "spike" onto "main" for paths "a.txt" with message "feat: peel a"
    And I record the current tip of "peel-a"
    And I edit "a.txt" to "a-fixed" on "spike"
    When I fix "peel-a" from "spike" for paths "a.txt"
    Then branch "peel-a" has "a.txt" equal to "a-fixed"
    And the recorded tip is the parent of "peel-a"

  Scenario: Sync spike trunk after a peel is squash-merged into main
    Given a git repository with a spike trunk changing "a.txt" and "b.txt"
    And I peel "peel-a" from "spike" onto "main" for paths "a.txt" with message "feat: peel a"
    And "peel-a" is squash-merged into "main"
    When I sync "spike" onto "main" after "peel-a"
    Then "main" is an ancestor of "spike"
    And branch "spike" still has the full spike tree for "a.txt" and "b.txt"

  Scenario: Inspect peel status for a spike trunk
    Given a git repository with a spike trunk changing "a.txt" and "b.txt"
    And I peel "peel-a" from "spike" onto "main" for paths "a.txt" with message "feat: peel a"
    When I inspect peel status for "spike" against "main"
    Then the status reports "peel-a" in the peel chain and "b.txt" as remaining
