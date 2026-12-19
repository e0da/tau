Feature: Decision deck CLI walking skeleton

  Scenario: List active cards by default in table format
    Given a deck file with the scrubbed fixture cards
    When I run "tau deck list"
    Then the command succeeds
    And the stdout contains "c1" and "c4" and "c6"

  Scenario: List cards filtered by state and concern as JSON
    Given a deck file with the scrubbed fixture cards
    When I run "tau deck list --state preparing --concern ui-testing --format json"
    Then the command succeeds
    And the JSON output contains card ids "c4,c6"

  Scenario: Answer an open card appends to ledger and updates deck atomically
    Given a deck file with the scrubbed fixture cards
    When I run "tau deck answer c1 y --note approved-batch"
    Then the command succeeds
    And card "c1" in the deck has state "answered" and answer "y" and note "approved-batch"
    And the ledger contains a "card.answered" event for card "c1" with answer "y"

  Scenario: Refusing to answer an already-answered or unknown card
    Given a deck file with the scrubbed fixture cards
    And card "c1" is already answered
    When I run "tau deck answer c1 n"
    Then the command fails
    And stderr contains "already answered"
    When I run "tau deck answer missing-id y"
    Then the command fails
    And stderr contains "not found"

  Scenario: Ledger append failure leaves deck untouched on answer
    Given a deck file with the scrubbed fixture cards
    And the ledger path is unwritable
    When I run "tau deck answer c1 y"
    Then the command fails
    And card "c1" in the deck still has state "open"

  Scenario: Validate passes on a clean deck
    Given a deck file with the scrubbed fixture cards
    When I run "tau deck validate"
    Then the command succeeds

  Scenario: Validate reports every error in one pass without short-circuiting
    Given a deck file with multiple invalid lines and policy violations
    And a policy file with forbidden kinds, policy rules, and required evidence
    When I run "tau deck validate" with that policy
    Then the command fails
    And stderr reports malformed JSONL, duplicate id, missing required field, invalid state, forbidden kind, policy rule match, missing required evidence, and outbound kind mismatch

  Scenario: Add refuses a forbidden kind and logs card.refused
    Given an empty deck file
    And a policy file with forbidden kinds, policy rules, and required evidence
    When I run "tau deck add --id c10 --kind status-ping --concern core --ask Ping" with that policy
    Then the command fails
    And the deck has 0 cards
    And the ledger contains a "card.refused" event for card "c10"

  Scenario: Add settles a policy-matched card without creating it and logs policy.settled
    Given an empty deck file
    And a policy file with forbidden kinds, policy rules, and required evidence
    When I run "tau deck add --id c11 --kind merge --concern core --ask 'Auto-merge green dependabot PR'" with that policy
    Then the command succeeds
    And stdout contains "settled"
    And the deck has 0 cards
    And the ledger contains a "policy.settled" event for card "c11"

  Scenario: Add enforces required evidence and outbound draft-yes invariant
    Given an empty deck file
    And a policy file with forbidden kinds, policy rules, and required evidence
    When I run "tau deck add --id c12 --kind estimate --concern core --ask 'Size migration'" with that policy
    Then the command fails
    And the deck has 0 cards
    When I run "tau deck add --id c13 --kind merge --concern core --ask 'External reply' --outbound" with that policy
    Then the command fails
    And the deck has 0 cards

  Scenario: Add creates a valid card and logs card.sent
    Given an empty deck file
    And a policy file with forbidden kinds, policy rules, and required evidence
    When I run "tau deck add --id c14 --kind estimate --concern core --ask 'Size migration' --evidence-json '{\"find_out\":\"a\",\"places\":\"b\",\"prove\":\"c\"}'" with that policy
    Then the command succeeds
    And the deck has 1 card with id "c14"
    And the ledger contains a "card.sent" event for card "c14"
