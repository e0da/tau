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

  Scenario: Bridge wakes an idle harness on its owning endpoint via native turn/start
    Given member "alpha" has joined with label "builder"
    And member "beta" has joined with label "reviewer"
    And "reviewer" is bound to native harness "codex" thread "thr-idle" on owning endpoint "sock-reviewer" in state "idle"
    When "builder" sends "please review" to "reviewer"
    And the native bridge runs one wake/steer cycle for "reviewer"
    Then the bridge for "reviewer" records separate watcher_exit, native "turn/start", and drain ACK for "please review"
    And "reviewer" is rearmed with no terminal composer injection

  Scenario: Bridge steers an active harness on its owning endpoint via native turn/steer
    Given member "alpha" has joined with label "builder"
    And member "beta" has joined with label "reviewer"
    And "reviewer" is bound to native harness "codex" thread "thr-active" on owning endpoint "sock-reviewer" in state "active" with turn "turn-1"
    When "builder" sends "adjust lint" to "reviewer"
    And the native bridge runs one wake/steer cycle for "reviewer"
    Then the bridge for "reviewer" records separate watcher_exit, native "turn/steer", and drain ACK for "adjust lint"
    And "reviewer" is rearmed with no terminal composer injection

  Scenario: Restarted watcher recovers mail that arrived while unarmed via level check
    Given member "alpha" has joined with label "builder"
    And member "beta" has joined with label "reviewer"
    And "reviewer" is bound to native harness "codex" thread "thr-rearm" on owning endpoint "sock-reviewer" in state "idle"
    When "builder" sends "arrived during restart" to "reviewer" while its watcher is down
    And the watcher restarts and the native bridge runs one wake/steer cycle for "reviewer"
    Then the bridge for "reviewer" records separate watcher_exit, native "turn/start", and drain ACK for "arrived during restart"
    And "reviewer" is rearmed with no terminal composer injection

  Scenario: Bridge falls back from a stale active turn to native turn/start on the owning endpoint
    Given member "alpha" has joined with label "builder"
    And member "beta" has joined with label "reviewer"
    And "reviewer" is bound to native harness "codex" thread "thr-stale" on owning endpoint "sock-reviewer" in state "stale_turn" with turn "turn-old"
    When "builder" sends "turn ended mid-steer" to "reviewer"
    And the native bridge runs one wake/steer cycle for "reviewer"
    Then the bridge for "reviewer" records stale-turn rejection, frontier re-read, native "turn/start", and drain ACK for "turn ended mid-steer"
    And "reviewer" is rearmed with no terminal composer injection

  Scenario: Bridge deduplicates transport redelivery and notifies the harness at most once
    Given member "alpha" has joined with label "builder"
    And member "beta" has joined with label "reviewer"
    And "reviewer" is bound to native harness "codex" thread "thr-dedupe" on owning endpoint "sock-reviewer" in state "idle"
    When "builder" sends "deliver once" to "reviewer"
    And the native bridge runs one wake/steer cycle for "reviewer"
    And the transport redelivers it after its dedupe window
    And the native bridge runs one wake/steer cycle for "reviewer"
    Then the bridge for "reviewer" records native delivery count 1 for "deliver once"
    And draining "reviewer" again yields nothing
    And "reviewer" is rearmed with no terminal composer injection

  Scenario: Bridge refuses turn/start on notLoaded non-owning daemon and raises an alarm without draining
    Given member "alpha" has joined with label "builder"
    And member "beta" has joined with label "reviewer"
    And "reviewer" is bound to native harness "codex" thread "thr-missing" on owning endpoint "sock-reviewer" in state "notLoaded"
    When "builder" sends "do not misroute" to "reviewer"
    And the native bridge runs one wake/steer cycle for "reviewer"
    Then the bridge for "reviewer" refuses native wake with an alarm and zero native start/steer calls
    And "reviewer" still has "do not misroute" undrained with no terminal composer injection
