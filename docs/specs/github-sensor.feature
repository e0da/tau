Feature: The GitHub sensor and the Claude harness hook
  The sensor turns changes on GitHub into bus messages. An event only wakes it; a
  reconcile keeps the cache right. The harness hook injects undrained messages into
  the agent's turn and fails open. Each scenario maps to one invariant of
  model-0009-github-sensor, and each is checked against its seeded defect.

  Scenario: A change made while the event stream is down still reaches the cache
    When the sensor model explores changes across a disconnect
    Then the cache can always catch up with GitHub
    And without any reconcile a change is lost

  Scenario: A version reaches a member at most once
    When the sensor model explores a reconcile that republishes a version
    Then no version is injected twice
    And deduping on the message id injects a version twice

  Scenario: The agent works only on the newest head it was told about
    When the sensor model explores a late event arriving after a reconcile
    Then the agent never works on a stale head
    And letting the last delivered head win works on a stale head

  Scenario: A failed bus read never blocks the agent's turn
    When the sensor model explores a hook whose bus read fails
    Then the turn is never blocked
    And failing closed blocks the turn

  Scenario: Only a known-public change reaches a public topic
    When a change is routed by its visibility
    Then a private change goes to a private topic
    And a change of unknown visibility is refused
    And defaulting unknown visibility to public leaks it

  Scenario: The sensor's message schema refuses a change it can't route or order
    When each conformance fixture is checked against the closed schema
    Then every accept fixture validates
    And every reject fixture fails, including a missing or null visibility and a missing order
