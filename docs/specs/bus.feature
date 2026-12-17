Feature: The Bus
  Agents and tools publish to topics, subscribe to them, track state and trigger commands, across machines over NATS.

  Background:
    Given a running NATS leaf

  Scenario: A direct message reaches the labelled member once
    Given member "alpha" has joined with label "builder"
    And member "beta" has joined with label "reviewer"
    When "builder" sends "please review" to "reviewer"
    Then "reviewer" drains "please review"
    And draining "reviewer" again yields nothing

  Scenario: A topic fans out to every subscriber
    Given member "alpha" has joined with label "builder"
    And member "beta" has joined with label "reviewer"
    And "builder" and "reviewer" subscribe to "room.tau"
    When "builder" publishes "hello room" to "room.tau"
    Then "builder" drains "hello room"
    And "reviewer" drains "hello room"

  Scenario: Sending to a label nobody holds fails and names it
    Given member "alpha" has joined with label "builder"
    When "builder" sends "anyone?" to "ghost"
    Then the send fails naming "ghost"

  Scenario: A direct message reaches a member whose pattern matches its label
    Given member "alpha" has joined with label "builder"
    And member "beta" has joined with label "reviewer"
    And "reviewer" subscribes to "label.*"
    When "builder" sends "anyone?" to "ghost"
    Then "reviewer" drains "anyone?"

  Scenario: Publishing to a topic nobody watches succeeds
    Given member "alpha" has joined with label "builder"
    When "builder" publishes "for later" to "notes.unwatched"
    Then the publish succeeds

  Scenario: A label already held by a live member is refused
    Given member "alpha" has joined with label "builder"
    When member "beta" joins with label "builder"
    Then the join fails naming "builder"

  Scenario: A redelivered message is taken once
    Given member "alpha" has joined with label "builder"
    And member "beta" has joined with label "reviewer"
    When "builder" sends "only once" to "reviewer"
    And the transport redelivers it after its dedupe window
    Then "reviewer" drains "only once"
    And draining "reviewer" again yields nothing

  Scenario: The listener returns at once when messages wait
    Given member "alpha" has joined with label "builder"
    And member "beta" has joined with label "reviewer"
    When "builder" sends "while you were away" to "reviewer"
    And "reviewer" watches with a 0 second timeout
    Then the watch reports messages waiting

  Scenario: Leaving removes every subscription
    Given member "alpha" has joined with label "builder"
    And member "beta" has joined with label "reviewer"
    When "reviewer" leaves
    And "builder" sends "still there?" to "reviewer"
    Then the send fails naming "reviewer"

  Scenario: State changes are published only when the value changes
    Given member "alpha" has joined with label "builder"
    And "builder" subscribes to "state.pr.70"
    When "builder" updates "pr.70" with '{"status":"open"}'
    And "builder" updates "pr.70" with '{"status":"open"}'
    And "builder" updates "pr.70" with '{"status":"merged"}'
    Then "builder" drains '{"status":"open"}' then '{"status":"merged"}'
    And getting "pr.70" yields '{"status":"merged"}'

  Scenario: Updates to different fields from the same revision both land
    Given member "alpha" has joined with label "builder"
    When "builder" updates "pr.71" with '{"review":"pass"}' while another writer updates it with '{"ci":"green"}'
    Then getting "pr.71" yields '{"ci":"green","review":"pass"}'

  Scenario: A null in an update removes that field
    Given member "alpha" has joined with label "builder"
    When "builder" updates "pr.72" with '{"review":"pass","ci":"green"}'
    And "builder" updates "pr.72" with '{"ci":null}'
    Then getting "pr.72" yields '{"review":"pass"}'

  Scenario: Two subscribes at once both hold
    Given member "alpha" has joined with label "builder"
    When "builder" subscribes to "room.a" while it also subscribes to "room.b"
    Then the subscriptions of "builder" include "room.a" and "room.b"

  Scenario: A host's hub and leaf run from the configs tau renders
    Given this host's bus settings name the leaf domain "t9"
    When its hub and leaf start from what "tau bus server render" prints
    Then a client of the leaf reaches the hub's JetStream domain
