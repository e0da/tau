Feature: Local plan utilization

  Scenario: Sample quota windows and project burn
    Given two local quota snapshots from Claude, Codex and Gemini
    When I sample each snapshot through the CLI
    Then status shows the latest reading per window
    And project estimates burn and exhaustion from the stored readings
    And the original observations are still in the history

  Scenario: A broken source leaves other harnesses available
    Given Claude has a usable quota cache and the other harnesses have no usable data
    When I sample the local quotas through the CLI
    Then Claude has a reading and the other harnesses are unavailable
