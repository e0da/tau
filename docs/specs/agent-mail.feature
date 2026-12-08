Feature: Agent Mail
  Coding agents message each other through a file mailbox, never through each other's composer.

  Scenario: Sent messages are drained once, oldest first
    Given an empty mailbox
    When claude sends "first" to gemini
    And claude sends "second" to gemini
    And gemini drains its inbox
    Then gemini reads "first" then "second"
    And draining gemini's inbox again reads nothing

  Scenario: A partly written message is never delivered
    Given an empty mailbox
    When a message to gemini is still being written
    Then gemini's inbox has no unread mail

  Scenario: The listener returns at once for mail that arrived while it was down
    Given an empty mailbox
    When claude sends "while you were away" to gemini
    And gemini watches its inbox with a 0 second timeout
    Then the watch reports mail waiting without timing out

  Scenario: The listener times out and records a heartbeat
    Given an empty mailbox
    When gemini watches its inbox with a 0 second timeout
    Then the watch times out
    And gemini's heartbeat is recorded

  Scenario: A silent peer with unread mail raises an alarm
    Given an empty mailbox
    And claude's heartbeat is an hour old
    When gemini sends "are you there" to claude
    And gemini watches its inbox with a 0 second timeout
    Then the watch raises an alarm for claude

  Scenario: A heartbeat still being written is ignored
    Given an empty mailbox
    And claude's heartbeat is still being written
    When gemini sends "are you there" to claude
    And gemini watches its inbox with a 0 second timeout
    Then the watch raises an alarm for claude

  Scenario: Two readers draining at once deliver each message once
    Given an empty mailbox
    When claude sends "only once" to gemini
    And another reader takes gemini's mail first
    Then gemini's inbox has no unread mail
  Scenario: A tool step steers a busy agent with its unread mail
    Given an empty mailbox
    When gemini sends "change course" to claude
    And claude's harness calls the steering hook
    Then the hook injects "change course"
    And claude's inbox has no unread mail

  Scenario: Going idle is refused while mail is unread
    Given an empty mailbox
    And claude's listener is running
    When gemini sends "one more thing" to claude
    And claude's harness calls the stop hook
    Then the hook refuses to go idle and injects "one more thing"

  Scenario: Going idle without a listener is refused once
    Given an empty mailbox
    When claude's harness calls the stop hook
    Then the hook refuses to go idle and reminds claude to start its listener
    When claude's harness calls the stop hook again while already continuing
    Then the hook allows going idle

  Scenario: Going idle with a listener and no mail is allowed
    Given an empty mailbox
    And claude's listener is running
    When claude's harness calls the stop hook
    Then the hook allows going idle

  Scenario: Antigravity PreInvocation steers a busy agent with its unread mail
    Given an empty mailbox
    When claude sends "pivot now" to gemini
    And gemini's antigravity harness calls PreInvocation
    Then the antigravity hook injects "pivot now"
    And gemini's inbox has no unread mail

  Scenario: Antigravity Stop refuses idle while mail is unread
    Given an empty mailbox
    And gemini's listener is running
    When claude sends "hold on" to gemini
    And gemini's antigravity harness calls Stop
    Then the antigravity hook continues with "hold on"

  Scenario: Antigravity Stop on USER_CANCELED passes through without draining mail
    Given an empty mailbox
    When claude sends "for later" to gemini
    And gemini's antigravity harness calls Stop with reason USER_CANCELED
    Then the hook allows going idle
    When gemini drains its inbox
    Then gemini reads "for later"
