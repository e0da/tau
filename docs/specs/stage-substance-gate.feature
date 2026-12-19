Feature: Mechanical Stage-Substance Gate (#584)
  As a maintainer, I can run tau spine check on a spec and Gherkin feature so
  that unsourced requirements, missing precedent, unmapped requirements, and
  fake-only feature files fail mechanically at stage checks.

  @REQ-10
  Scenario: Reject spec with unsourced requirements
    Given a spec with a requirements table where REQ-2 has source "TBD"
    And a feature with a @live scenario covering REQ-1 and REQ-2
    When evaluate_stage_substance runs
    Then the check fails with REQ-2 in unsourced_requirements

  @REQ-10
  Scenario: Reject spec with missing or placeholder Precedent section
    Given a spec with sourced requirements REQ-1 and a blank Precedent section
    And a feature with a @live scenario covering REQ-1
    When evaluate_stage_substance runs
    Then the check fails reporting missing populated Precedent

  @REQ-10
  Scenario: Reject feature with zero real-system scenarios
    Given a spec with sourced requirement REQ-1 and populated Precedent
    And a feature covering REQ-1 with only fake-harness scenarios
    When evaluate_stage_substance runs
    Then the check fails with zero real_system_scenarios

  @real-system @REQ-10
  Scenario: RED-GREEN replay of real repo specs (#574 fails RED, #583 passes GREEN)
    Given the real repository files docs/specs/classifier-ladder.md and docs/specs/classifier-ladder.feature
    When evaluate_stage_substance runs on stack #574 artifacts
    Then the check fails RED catching missing sourced requirements and zero real-system scenarios
    Given the real repository files docs/specs/multimodal-parallel-ladder.md and docs/specs/multimodal-parallel-ladder.feature
    When evaluate_stage_substance runs on #583 artifacts
    Then the check passes GREEN with zero unsourced requirements and named @live scenarios
