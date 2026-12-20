Feature: Unified CI Runner (`tau ci run`)
  As a maintainer of tau and consumer overlays
  I want `tau ci run` to run lockfile, config-merge, and repo checks in every overlay and fail loudly when repo checks are missing
  So that no consumer overlay can pass CI while running zero checks

  Scenario: tau repository executes repo checks
    Given a tau repository
    When `tau ci run` executes
    Then the stages run in exact order:
      | argv           |
      | mise run check |
    And the exit code is 0

  Scenario: overlay repository with run string executes all three stages in order
    Given an overlay repository with mise.toml defining `[tasks.check]` with `run = "pytest"`
    When `tau ci run` executes
    Then the stages run in exact order:
      | argv                        |
      | uv lock --check             |
      | tau overlay pin check       |
      | tau overlay sync --validate |
      | mise run check              |
    And the exit code is 0

  Scenario: overlay repository with run list executes all three stages in order
    Given an overlay repository with mise.toml defining `[tasks.check]` with `run = ["lint", "test"]`
    When `tau ci run` executes
    Then the stages run in exact order:
      | argv                        |
      | uv lock --check             |
      | tau overlay pin check       |
      | tau overlay sync --validate |
      | mise run check              |
    And the exit code is 0

  Scenario: overlay repository with depends list executes all three stages in order
    Given an overlay repository with mise.toml defining `[tasks.check]` with `depends = ["lint", "test"]`
    When `tau ci run` executes
    Then the stages run in exact order:
      | argv                        |
      | uv lock --check             |
      | tau overlay pin check       |
      | tau overlay sync --validate |
      | mise run check              |
    And the exit code is 0

  Scenario: overlay repository stops on first failing stage and returns its exit code
    Given an overlay repository with a valid `[tasks.check]`
    And stage `uv lock --check` fails with exit code 4
    When `tau ci run` executes
    Then only `uv lock --check` is executed
    And the exit code is 4

  Scenario: overlay repository missing mise.toml fails loudly before running stages
    Given an overlay repository with no mise.toml
    When `tau ci run` executes
    Then zero stages are executed
    And the exit code is 2
    And stderr reports an actionable diagnostic mentioning `mise.toml` and `[tasks.check]`

  Scenario: overlay repository whose mise.toml omits [tasks.check] fails loudly
    Given an overlay repository with mise.toml omitting `[tasks.check]`
    When `tau ci run` executes
    Then zero stages are executed
    And the exit code is 2
    And stderr reports an actionable diagnostic mentioning `[tasks.check]`

  Scenario: overlay repository whose [tasks.check] has empty run and empty depends fails loudly
    Given an overlay repository with mise.toml defining `[tasks.check]` with empty `run` and empty `depends`
    When `tau ci run` executes
    Then zero stages are executed
    And the exit code is 2
    And stderr reports an actionable diagnostic mentioning `[tasks.check]`

  Scenario: running outside tau and any overlay exits 5
    Given a directory outside tau and any overlay
    When `tau ci run` executes
    Then zero stages are executed
    And the exit code is 5

  Scenario: reusable workflow and stage plans stay aligned on repo checks
    Given `.github/workflows/tau-ci.yml` and the CI stage plans
    Then `.github/workflows/tau-ci.yml` invokes `tau ci run`
    And both `RepoKind.TAU` and `RepoKind.OVERLAY` plans include `mise run check`
