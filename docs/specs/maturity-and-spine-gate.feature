Feature: Walking Skeleton, Component Maturity, and Spine Enforcement Gate
  As a maintainer directing agents
  I want every system built complete from the start with evidence-computed maturity and hook-enforced gates
  So that effort goes where evidence directs and no incomplete, unmodeled, hedged, or leaky PR ships

  # --- Part 1: Completeness ---

  Scenario: Completeness check passes when every modeled component has a node
    Given a system manifest with modeled components "completeness", "manifest", "report", "gate"
    And every component's node_path exists in the repository (stubs allowed)
    When I run "tau maturity check"
    Then the command exits 0
    And all 4 components are reported as present

  Scenario: Completeness check fails when a modeled component has no node
    Given a system manifest with modeled components "completeness", "manifest", "report", "gate"
    And the node_path for "gate" does not exist in the repository
    When I run "tau maturity check"
    Then the command exits non-zero
    And the diagnostic identifies "gate" as missing its node_path

  # --- Part 2: Maturity Manifest (CUE) & Strictly Computed Level/Confidence ---

  Scenario: Level and confidence are strictly computed from evidence
    Given a valid CUE maturity manifest entry for "report" with:
      | field          | value |
      | has_model      | true  |
      | has_spec       | true  |
      | has_tests      | true  |
      | has_traces     | false |
      | mutation_score | 0     |
      | ci_green_runs  | 1     |
      | evidence_fresh | true  |
    When I run "tau maturity report"
    Then "report" has computed level "tested"
    And "report" has computed confidence 65

  Scenario: Proven level requires full evidence obligations
    Given a valid CUE maturity manifest entry for "gate" with:
      | field          | value |
      | has_model      | true  |
      | has_spec       | true  |
      | has_tests      | true  |
      | has_traces     | true  |
      | mutation_score | 85    |
      | ci_green_runs  | 2     |
      | evidence_fresh | true  |
    When I run "tau maturity report"
    Then "gate" has computed level "proven"
    And "gate" has computed confidence 100

  Scenario: Hand-entered level or confidence is rejected by CUE schema
    Given a maturity manifest entry for "manifest" that explicitly sets "level" or "confidence"
    When I run "tau maturity check"
    Then the command exits non-zero
    And the diagnostic reports a schema violation for disallowed computed fields

  # --- Part 3: Maturity Report & Dashboard Card ---

  Scenario: Maturity report sorts components by lowest confidence first
    Given a maturity manifest with:
      | id           | computed_confidence |
      | gate         | 100                 |
      | report       | 65                  |
      | completeness | 25                  |
      | manifest     | 0                   |
    When I run "tau maturity report --format json"
    Then the command exits 0
    And the components are ordered "manifest", "completeness", "report", "gate"

  # --- Part 4: Gate (a) Max 1 Open Draft PR Unit (Deadlock-Free) ---

  Scenario: Gate (a) allows adding a PR to an existing open draft stack unit
    Given agent "agent_a" has 1 open draft PR in stack unit 1
    When agent "agent_a" creates a new draft PR in stack unit 1
    Then Gate (a) allows the PR creation

  Scenario: Gate (a) blocks creating a second unrelated draft PR unit
    Given agent "agent_a" has 1 open draft PR in stack unit 1
    When agent "agent_a" creates a new draft PR in stack unit 2
    Then Gate (a) refuses the PR creation with a single-draft-unit diagnostic

  Scenario: Gate (a) drains a pre-existing draft pileup via oldest/downstack unit without deadlock
    Given agent "agent_a" has open draft PRs in stack unit 1 and stack unit 2
    And both PRs satisfy Gates (b), (c), and (d)
    When agent "agent_a" marks the PR in stack unit 1 ready
    Then Gate (a) allows the transition to ready
    When agent "agent_a" attempts to mark the PR in stack unit 2 ready before unit 1
    Then Gate (a) refuses the transition until the oldest draft unit is drained

  # --- Part 4: Gate (b) Spine Linkage, Precedent, Completeness, Level-1 Exemption ---

  Scenario: Gate (b) allows a runtime-code PR with model, spec with Precedent, and completeness
    Given a runtime-code PR linking a formal model and a spec containing a "## Precedent" section
    And the completeness check passes
    When the PR is marked ready
    Then Gate (b) allows the transition to ready

  Scenario: Gate (b) blocks a runtime-code PR whose linked spec lacks a Precedent section
    Given a runtime-code PR linking a formal model and a spec without a "## Precedent" section
    And the completeness check passes
    When the PR is marked ready
    Then Gate (b) refuses the transition with a missing-Precedent diagnostic

  Scenario: Gate (b) blocks a runtime-code PR without a linked model or spec
    Given a runtime-code PR with no linked formal model
    When the PR is marked ready
    Then Gate (b) refuses the transition with a missing-spine-artifact diagnostic

  Scenario: Gate (b) refuses Level-1 exemption for a stateful subsystem
    Given a runtime-code PR touching a stateful subsystem
    And the PR claims a Level-1 exemption with a property test
    When the PR is marked ready
    Then Gate (b) refuses the transition because stateful subsystems cannot claim Level-1 exemption

  Scenario: Gate (b) allows Level-1 exemption for a stateless change with rationale and property test
    Given a runtime-code PR touching only stateless pure functions
    And the PR claims a Level-1 exemption with a stateless rationale and property test
    When the PR is marked ready
    Then Gate (b) allows the transition to ready

  # --- Part 4: Gate (c) Anti-Hedging Deferral Scan ---

  Scenario: Gate (c) blocks unquoted scope-deferring wording in PR prose
    Given a PR body containing "stubbed and those references go in a follow-up PR" outside code spans
    And no attributed maintainer quote authorizes the deferral
    When Gate (c) evaluates the PR on create or ready
    Then Gate (c) refuses the PR with an anti-hedging diagnostic

  Scenario: Gate (c) allows deferral wording inside an attributed maintainer quote
    Given a PR body containing a deferral phrase inside an attributed maintainer blockquote
    When Gate (c) evaluates the PR on create or ready
    Then Gate (c) allows the PR

  Scenario: Gate (c) ignores deferral wording inside fenced or inline code spans
    Given a PR body mentioning `for now` in inline code and "follow-up PR" inside a fenced code block
    When Gate (c) evaluates the PR on create or ready
    Then Gate (c) allows the PR

  Scenario: Gate (c) does not false-positive on roadmap milestone labels or threat-model boundaries
    Given a PR body referencing "Phase 5 platform primitives" and "Collusion between key-holders is out of scope"
    When Gate (c) evaluates the PR on create or ready
    Then Gate (c) allows the PR

  # --- Part 4: Gate (d) Public-Repo Outbound Deny-List Filter ---

  Scenario Outline: Gate (d) blocks public-repo outbound actions matching the overlay deny-list
    Given a public target repository and an active overlay deny-list
    When an agent attempts an outbound "<kind>" containing a deny-listed term
    Then Gate (d) fails closed and refuses the outbound action

    Examples:
      | kind    |
      | issue   |
      | pr      |
      | comment |
      | commit  |
      | push    |

  Scenario: Gate (d) allows non-public outbound actions
    Given a non-public target repository
    When an agent attempts an outbound "comment"
    Then Gate (d) allows the outbound action

  # --- Part 4: Hook Bridge (SessionStart Fail-Open) ---

  Scenario: SessionStart hook shows maturity report and fails open on error
    Given a SessionStart hook configured for the active area
    When the maturity manifest is missing or unreadable
    Then the SessionStart hook logs a warning and exits 0 without blocking session startup
