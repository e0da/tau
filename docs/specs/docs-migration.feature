Feature: Big-bang docs migration and no-prose-docs check

  Scenario: Classify critical core files vs migrated docs
    Given a repository containing:
      | path                                | content                                      |
      | README.md                           | # Repo                                       |
      | AGENTS.md                           | # Agents                                     |
      | CLAUDE.md                           | # Claude                                     |
      | LICENSE                             | MIT                                          |
      | SECURITY.md                         | # Security                                   |
      | CONTRIBUTING.md                     | # Contributing                               |
      | .claude/rules/style.md              | # Style                                      |
      | .github/PULL_REQUEST_TEMPLATE.md    | ## Summary                                   |
      | .github/ISSUE_TEMPLATE/bug.md       | # Bug                                        |
      | .github/CODEOWNERS                  | * @e0da                                      |
      | docs/specs/example.feature          | Feature: Example                             |
      | docs/guides/workflow.md             | # Workflow                                   |
      | docs/adrs/0001-arch.md              | # Architecture                               |
      | docs/guides/already.md              | Moved to #42.                                |
    When I build the docs migration inventory
    Then "README.md" is classified as "core"
    And "AGENTS.md" is classified as "core"
    And "CLAUDE.md" is classified as "core"
    And "SECURITY.md" is classified as "core"
    And "CONTRIBUTING.md" is classified as "core"
    And ".claude/rules/style.md" is classified as "core"
    And ".github/PULL_REQUEST_TEMPLATE.md" is classified as "core"
    And ".github/ISSUE_TEMPLATE/bug.md" is classified as "core"
    And "docs/guides/workflow.md" is classified as "migrate" with kind "documentation"
    And "docs/adrs/0001-arch.md" is classified as "migrate" with kind "adr"
    And "docs/guides/already.md" is classified as "pointer"

  Scenario: Keep docs referenced by path in code, tests, scripts, or hooks in core
    Given a repository containing:
      | path                        | content                                                |
      | docs/guides/used-by-code.md | # Used by code                                         |
      | docs/guides/unused.md       | # Unused                                               |
      | py/tests/test_doc.py        | PATH = "docs/guides/used-by-code.md"                   |
    When I build the docs migration inventory
    Then "docs/guides/used-by-code.md" is classified as "core"
    And "docs/guides/unused.md" is classified as "migrate" with kind "documentation"

  Scenario: Two-pass migration is idempotent and rewrites intra-doc links and pointers
    Given a repository containing:
      | path                    | content                                                |
      | README.md               | See [Workflow](docs/guides/workflow.md).               |
      | docs/guides/workflow.md | # Workflow\n\nSee [ADR](../adrs/0001-arch.md).         |
      | docs/adrs/0001-arch.md  | # Architecture\n\nSee [Workflow](../guides/workflow.md). |
    When I run docs migration in live mode
    Then 3 issues exist in the issue store
    And the root index issue lists "docs/guides/workflow.md" and "docs/adrs/0001-arch.md"
    And the file "docs/guides/workflow.md" is a valid one-line pointer
    And the file "docs/adrs/0001-arch.md" is a valid one-line pointer
    And "README.md" links to the migrated issue number
    When I run docs migration in live mode again
    Then 3 issues exist in the issue store
    And the root index issue lists "docs/guides/workflow.md" and "docs/adrs/0001-arch.md"

  Scenario: No-prose-docs check rejects unmigrated prose under docs/
    Given a repository containing:
      | path                     | content                  |
      | docs/guides/migrated.md  | Moved to #10.            |
      | docs/guides/new-prose.md | # New unmigrated prose   |
      | docs/specs/spec.feature  | Feature: Spec            |
    When I run the no-prose-docs check
    Then the check fails with violation on "docs/guides/new-prose.md"
    And the check has no violation on "docs/guides/migrated.md"
