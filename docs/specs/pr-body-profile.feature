Feature: Declarative PR Body Profile
  Support selecting a PR body profile (`software_pr` or `research_paper`) via `pr.body_profile`
  while preserving universal PR hygiene checks and failing closed on unknown profiles.

  Scenario: Default software_pr profile preserves the user-story and required sections contract
    Given a valid software PR body
    When I validate the PR body with profile "software_pr"
    Then validation succeeds with no errors

  Scenario: Default software_pr profile rejects a research paper PR body
    Given a valid research paper PR body
    When I validate the PR body with profile "software_pr"
    Then validation fails mentioning "As a/an **...**, I can **...**, so that **...**."

  Scenario: research_paper profile accepts a valid finding-first paper PR body
    Given a valid research paper PR body
    When I validate the PR body with profile "research_paper"
    Then validation succeeds with no errors

  Scenario: research_paper profile accepts a valid paper PR body with visual evidence when HTML changed
    Given a valid research paper PR body with inline visual evidence
    And the changed files include "artifacts/atlas.html"
    When I validate the PR body with profile "research_paper"
    Then validation succeeds with no errors

  Scenario: research_paper profile accepts GitHub blob permalinks in Defenses
    Given a valid research paper PR body citing a GitHub blob permalink in Defenses
    When I validate the PR body with profile "research_paper"
    Then validation succeeds with no errors

  Scenario: research_paper profile rejects missing TL;DR opener
    Given a research paper PR body missing the TL;DR opener
    When I validate the PR body with profile "research_paper"
    Then validation fails mentioning "TL;DR"

  Scenario: research_paper profile rejects missing Abstract paragraph
    Given a research paper PR body missing the Abstract paragraph
    When I validate the PR body with profile "research_paper"
    Then validation fails mentioning "Abstract"

  Scenario: research_paper profile rejects missing conclusion section
    Given a research paper PR body missing the conclusion section
    When I validate the PR body with profile "research_paper"
    Then validation fails mentioning "Discussion"

  Scenario: research_paper profile rejects missing Reproduce section
    Given a research paper PR body missing the Reproduce section
    When I validate the PR body with profile "research_paper"
    Then validation fails mentioning "Reproduce"

  Scenario: research_paper profile rejects missing Defenses section
    Given a research paper PR body missing the Defenses section
    When I validate the PR body with profile "research_paper"
    Then validation fails mentioning "Defenses"

  Scenario: research_paper profile rejects Defenses without path:line or none added
    Given a research paper PR body with an unnamed Defenses entry
    When I validate the PR body with profile "research_paper"
    Then validation fails mentioning "Defenses"

  Scenario: research_paper profile rejects required headings hidden in HTML comments
    Given a research paper PR body with required sections hidden in HTML comments
    When I validate the PR body with profile "research_paper"
    Then validation fails mentioning "Discussion"
    And validation fails mentioning "Reproduce"
    And validation fails mentioning "Defenses"

  Scenario: research_paper profile ignores Defenses heading inside a fenced code block
    Given a research paper PR body with Defenses only inside a fenced code block
    When I validate the PR body with profile "research_paper"
    Then validation fails mentioning "Defenses"

  Scenario: research_paper profile rejects Reproduce containing only nested Defenses
    Given a research paper PR body whose Reproduce section contains only Defenses
    When I validate the PR body with profile "research_paper"
    Then validation fails mentioning "Reproduce"

  Scenario: research_paper profile preserves UI visual evidence gate when HTML changed
    Given a valid research paper PR body
    And the changed files include "artifacts/atlas.html"
    When I validate the PR body with profile "research_paper"
    Then validation fails mentioning "visual evidence"

  Scenario: research_paper profile rejects disallowed LaTeX macro in inline math
    Given a research paper PR body with disallowed inline math macro
    When I validate the PR body with profile "research_paper"
    Then validation fails mentioning "\operatorname"

  Scenario: research_paper profile rejects disallowed LaTeX macro in display math
    Given a research paper PR body with disallowed display math macro
    When I validate the PR body with profile "research_paper"
    Then validation fails mentioning "\operatorname"

  Scenario: research_paper profile rejects disallowed LaTeX macro in fenced math block
    Given a research paper PR body with disallowed fenced math macro
    When I validate the PR body with profile "research_paper"
    Then validation fails mentioning "\operatorname"

  Scenario: research_paper profile accepts supported math and code snippets mentioning disallowed macros
    Given a research paper PR body with supported math and code snippets mentioning disallowed macros
    When I validate the PR body with profile "research_paper"
    Then validation succeeds with no errors

  Scenario: software_pr profile does not reject LaTeX math macros
    Given a valid software PR body containing a LaTeX math macro
    When I validate the PR body with profile "software_pr"
    Then validation succeeds with no errors

  Scenario: Unknown pr.body_profile fails closed instead of falling back
    Given a valid software PR body
    When I validate the PR body with profile "unknown_profile"
    Then validation fails mentioning "unknown_profile"
