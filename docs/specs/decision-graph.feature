Feature: Decision graph composition algebra, Quint verification, and strangler-fig validation

  As a maintainer, I can compose single reliable decisions (System One questions,
  deterministic checks, heuristics, or human review) into a verified decision graph,
  so that complex judgements decompose into small tunable parts that can be validated
  and migrated via strangler-fig shadow testing.

  @REQ-1
  Scenario: Evaluate decision leaves with 3-valued verdicts and separate concentration confidence and max_prob metadata
    Given a System One leaf with concentration confidence 50 below min_confidence 60 and max_prob 75
    And a human leaf resolving an escalated decision
    When each leaf is evaluated
    Then the System One leaf emits abstain while preserving separate confidence and max_prob fields
    And the human leaf emits pass or fail and never abstains

  @REQ-2
  Scenario: Compose 3-valued verdicts across all 7 combinators under Strong Kleene and selective-functor semantics
    Given leaves returning pass, fail, or abstain verdicts
    When all, any, k-of-n, sequence, branch, map, and fallback compose those verdicts
    Then all is fail-dominant, any is pass-dominant, and k-of-n matches all at k=n and any at k=1
    And sequence short-circuits on fail with identical verdict to all and non-increasing cost
    And branch enters only statically declared targets and fallback terminates in a decision or human

  @REQ-3
  Scenario: Verify all 8 decision-graph laws with Apalache and catch all 8 seeded defects
    Given docs/models/decision-graph/decision_graph.qnt and decision_graph_defects.qnt
    When Apalache verifies inv_all to depth 5 and checks each seeded defect action
    Then Apalache reports NoError on decision_graph.qnt
    And every seeded defect action violates its target law invariant

  @REQ-4
  Scenario: Evaluate tau pr ready and decomposed risk worked examples in the same algebra
    Given the 5-condition tau pr ready all sign-off graph
    And the 5-leaf decomposed risk graph with deterministic combiner and fallback to human_review
    When both graphs are evaluated across pass, fail, and abstain leaf combinations
    Then tau pr ready passes iff all 5 conditions pass and abstains when none fail and at least one abstains
    And decomposed risk routes abstained combinations to human_review so every path terminates in pass or fail

  @live @REQ-5
  Scenario: Benchmark decomposed risk against single risk on held-out cases before enabling migration
    Given a live OneJev1.6-9B /v1/systemone server at TAU_LIVE_SYSTEMONE_URL
    And the held-out pr_file_review eval_cases
    When the 5-leaf decomposed risk graph and baseline single risk question are evaluated head-to-head
    Then the migration gate passes only if decomposed risk beats single risk on the same held-out cases

  @REQ-6
  Scenario: Run strangler-fig shadow differential testing without altering live decisions and keep TEP-3 glossary in sync
    Given a legacy decision path wrapped by a shadow decision graph
    And schemas/vocabulary.cue defining Decision leaf and Decision combinator
    When shadow evaluation runs on real inputs and GLOSSARY.md is regenerated
    Then the legacy path remains authoritative until cutover and only reproducible disagreements are logged as findings
    And GLOSSARY.md stays in sync with zero collisions against rung or route
