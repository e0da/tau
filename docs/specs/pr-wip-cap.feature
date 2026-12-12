Feature: PR Work-In-Progress Cap
  Limit concurrent PR units waiting on human review per repo so unmerged PRs do not pile up.

  Scenario: A stacked chain of open PRs counts as one PR unit
    Given a repo with a 3-PR stack waiting on human review and 1 standalone PR waiting on human review
    When I check the repo WIP with the default cap
    Then the repo has 2 units waiting on human review under cap 4
    And the repo is not at the WIP cap

  Scenario: Draft-only units do not count as waiting on human review
    Given a repo with 3 standalone PRs waiting on human review and 2 draft PRs
    When I check the repo WIP with the default cap
    Then the repo has 3 units waiting on human review under cap 4
    And the repo is not at the WIP cap

  Scenario: Task dispatch is refused while waiting units are at the WIP cap
    Given a repo with 4 standalone PRs waiting on human review
    And an empty mailbox
    When capcom dispatches task "start next slice" to lane10
    Then dispatch is refused with a WIP cap message
    And lane10's inbox has no unread mail

  Scenario: Non-task mail is still delivered while at the WIP cap
    Given a repo with 4 standalone PRs waiting on human review
    And an empty mailbox
    When capcom sends note "PR #355 approved" to lane10
    Then lane10 reads "PR #355 approved"

  Scenario: Opening a PR through tau is refused while at the WIP cap and allowed below it
    Given a repo with 4 standalone PRs waiting on human review
    When I try to open a PR through tau
    Then opening the PR is refused with a WIP cap message
    Given a repo with 3 standalone PRs waiting on human review
    When I try to open a PR through tau
    Then opening the PR succeeds

  Scenario: A configured WIP cap overrides the default of 4
    Given a repo with 2 standalone PRs waiting on human review
    When I check the repo WIP with configured cap 2
    Then the repo has 2 units waiting on human review under cap 2
    And the repo is at the WIP cap
