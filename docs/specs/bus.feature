Feature: The Bus
  Agents and tools publish to topics, subscribe to them, track state and trigger commands, across machines over NATS.

  Background:
    Given a running NATS leaf

  Scenario: A direct message reaches the labelled endpoint once
    Given endpoint "alpha" has joined with label "builder"
    And endpoint "beta" has joined with label "reviewer"
    When "builder" sends "please review" to "reviewer"
    Then "reviewer" drains "please review"
    And draining "reviewer" again yields nothing

  Scenario: A topic fans out to every subscriber
    Given endpoint "alpha" has joined with label "builder"
    And endpoint "beta" has joined with label "reviewer"
    And "builder" and "reviewer" subscribe to "room.tau"
    When "builder" publishes "hello room" to "room.tau"
    Then "builder" drains "hello room"
    And "reviewer" drains "hello room"

  Scenario: Sending to a label nobody holds fails and names it
    Given endpoint "alpha" has joined with label "builder"
    When "builder" sends "anyone?" to "ghost"
    Then the send fails naming "ghost"

  Scenario: Publishing to a topic nobody watches succeeds
    Given endpoint "alpha" has joined with label "builder"
    When "builder" publishes "for later" to "notes.unwatched"
    Then the publish succeeds

  Scenario: A label already held by a live endpoint is refused
    Given endpoint "alpha" has joined with label "builder"
    When endpoint "beta" joins with label "builder"
    Then the join fails naming "builder"

  Scenario: A redelivered message is taken once
    Given endpoint "alpha" has joined with label "builder"
    And endpoint "beta" has joined with label "reviewer"
    When "builder" sends "only once" to "reviewer"
    And the transport redelivers it after its dedupe window
    Then "reviewer" drains "only once"
    And draining "reviewer" again yields nothing

  Scenario: The listener returns at once when messages wait
    Given endpoint "alpha" has joined with label "builder"
    And endpoint "beta" has joined with label "reviewer"
    When "builder" sends "while you were away" to "reviewer"
    And "reviewer" watches with a 0 second timeout
    Then the watch reports messages waiting

  Scenario: Leaving removes every subscription
    Given endpoint "alpha" has joined with label "builder"
    And endpoint "beta" has joined with label "reviewer"
    When "reviewer" leaves
    And "builder" sends "still there?" to "reviewer"
    Then the send fails naming "reviewer"

  Scenario: State changes are published only when the value changes
    Given endpoint "alpha" has joined with label "builder"
    And "builder" subscribes to "state.pr.70"
    When "builder" sets "pr.70" to "open"
    And "builder" sets "pr.70" to "open"
    And "builder" sets "pr.70" to "merged"
    Then "builder" drains "open" then "merged"
    And getting "pr.70" yields "merged"

  Scenario: A stale state write is retried, not lost
    Given endpoint "alpha" has joined with label "builder"
    When two writers set "counter" from the same revision
    Then both writes are reflected in the history of "counter"
