Feature: PR Body Gate
  Reject pull requests whose body lacks the bold-slot "I can" user-story opener or required template sections.

  Scenario: A complete PR body passes the gate
    Given a PR body with a bold-slot "I can" opener and all required sections
    When I validate the PR body
    Then validation succeeds with no errors

  Scenario: A PR body opening with "As an" and technical acronyms passes the gate
    Given a PR body opening with "As an **overlay maintainer**, I can **load the pinned CUE schema**, so that **PRs stay in sync**." and all required sections
    When I validate the PR body
    Then validation succeeds with no errors

  Scenario: A PR body using "I want" instead of "I can" is rejected
    Given a PR body opening with "As a **maintainer**, I want **gates**, so that **PRs are complete**." and all required sections
    When I validate the PR body
    Then validation fails mentioning the user-story opener

  Scenario: A PR body using ALL CAPS boilerplate is rejected
    Given a PR body opening with "AS A **maintainer**, I CAN **rely on gates**, SO THAT **PRs are complete**." and all required sections
    When I validate the PR body
    Then validation fails mentioning the user-story opener

  Scenario: A PR body without bold slot contents is rejected
    Given a PR body opening with "As a maintainer, I can rely on gates, so that PRs are complete." and all required sections
    When I validate the PR body
    Then validation fails mentioning the user-story opener

  Scenario: A PR body missing a required template section is rejected
    Given a PR body with a bold-slot "I can" opener missing the "Verification" section
    When I validate the PR body
    Then validation fails mentioning "Verification"

  Scenario: A PR body with an empty required template section is rejected
    Given a PR body with a bold-slot "I can" opener and an empty "Principles Cited" section
    When I validate the PR body
    Then validation fails mentioning "Principles Cited"

  Scenario: tau pr ready refuses a PR with an incomplete body even when checks and approval are green
    Given an approved green draft PR with an incomplete body
    When I run tau pr ready on the PR
    Then tau pr ready fails with exit code 1
