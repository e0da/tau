Feature: Assurance gate planning
  As a developer or CI runner
  I want `tau gate plan` to compute a deterministic, sound set of checks for changed files
  So that docs-only or workflow-only changes skip unrelated checks while unknown or infra changes widen safely.

  Scenario: Docs-only change runs only docs:check
    Given changed files "docs/teps/0001-assurance-by-composition.md"
    When I plan the gate for tier "T1"
    Then the planned checks are "docs:check"
    And the skipped checks include "lint", "typecheck", "boundaries", "test", "ci:lint", "mutate"

  Scenario: Workflow-only change runs only ci:lint
    Given changed files ".github/workflows/ci.yml"
    When I plan the gate for tier "T1"
    Then the planned checks are "ci:lint"
    And the skipped checks include "lint", "typecheck", "boundaries", "test", "docs:check", "mutate"

  Scenario: Domain Python change runs Python checks and changed-module mutation
    Given changed files "py/tau/domain/gate.py"
    When I plan the gate for tier "T1"
    Then the planned checks are "lint", "typecheck", "boundaries", "test", "mutate"
    And the skipped checks include "docs:check", "ci:lint"

  Scenario: Infra or unknown file widens conservatively to all core checks
    Given changed files "mise.toml"
    When I plan the gate for tier "T2"
    Then the planned checks are "docs:check", "ci:lint", "lint", "typecheck", "boundaries", "test"
    And the skipped checks include "mutate"
