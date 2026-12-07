Feature: Release Build CLI
  Build wheel, sdist, Homebrew formula, and release notes for an exposed CLI in flat py/tau.

  Scenario: Build release artifacts, formula, and notes for an exposed CLI
    Given the flat py/tau repository exposes "chatgpt-export" in pyproject scripts
    When I build a release for tag "chatgpt-export/v0.1.0"
    Then the output directory contains a wheel, an sdist tarball, and "chatgpt-export.rb"
    And the Homebrew formula pins the exact sdist SHA-256 and tests "chatgpt-export"
    And the release notes header matches "# chatgpt-export v0.1.0"

  Scenario: Reject an unknown CLI target before building artifacts
    Given the flat py/tau repository exposes "chatgpt-export" in pyproject scripts
    When I attempt to build a release for tag "unknown-cli/v0.1.0"
    Then the build fails with an unknown CLI target error
    And no artifacts are created in the output directory

  Scenario: Reject a malformed release tag before building artifacts
    Given the flat py/tau repository exposes "chatgpt-export" in pyproject scripts
    When I attempt to build a release for tag "chatgpt-export-v0.1.0"
    Then the build fails with an invalid release tag error
    And no artifacts are created in the output directory
