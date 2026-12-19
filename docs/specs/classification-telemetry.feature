Feature: Classification score soundness, rubrics, and scope-isolated telemetry

  As a maintainer, I can trust score confidence, PR file classification rubrics,
  and scope-isolated classification telemetry, so that PR routing is accurate
  and improves from measured outcomes instead of guesswork.

  @REQ-1
  Scenario: Compute symmetric center-MAD score_confidence and render unambiguous E=level/max, c=conf PR table
    Given a 4-level score distribution [0.8, 0.2, 0.0, 0.0] and its mirror [0.0, 0.0, 0.2, 0.8]
    When score_confidence and format_pr_review_table evaluate the distribution
    Then both mirror distributions yield center-MAD confidence 0.80 matching flide/formats/answers.py
    And the PR review table formats Risk with modal label, expected level E=level/3, and confidence c=conf

  @live @REQ-1 @REQ-2
  Scenario: Evaluate pr_file_review held-out eval_cases against live OneJev1.6-9B and report per-question precision, recall, and abstention rate
    Given a live OneJev1.6-9B /v1/systemone server at TAU_LIVE_SYSTEMONE_URL
    And the pr_file_review.cue bundle with concrete score rubrics, disjoint change_kind labels, and held-out eval_cases
    When each question is evaluated over its dev and held-out eval_cases
    Then per-question precision, recall, accuracy, abstention rate, ECE, and Brier score are reported honestly

  @live @REQ-2
  Scenario: Classify PR #582 file patches as an illustration against live OneJev1.6-9B with clear expected-level and confidence formatting
    Given a live OneJev1.6-9B /v1/systemone server at TAU_LIVE_SYSTEMONE_URL
    And the unified diff of merged PR #582
    When tau classify pr classifies all 17 file patches with structured state JSON
    Then every file receives a deterministic route and unambiguous E=level/max, c=conf Risk formatting

  @REQ-3
  Scenario: Record classification telemetry in cache_scope-isolated JSONL stores without private-to-public leakage
    Given classifications executed under public, private:<ring>, and principal cache scopes
    When telemetry records are persisted to the JSONL store
    Then each record is written only to its matching cache_scope partition and never leaks into public

  @REQ-4
  Scenario: Join automatic GitHub outcomes strictly within the same cache_scope and allow manual correction overrides
    Given recorded classification telemetry and harvested GitHub PR review outcomes
    When outcomes are joined on (pr_head, file_path, task_name) or (content_hash, task_name)
    Then joins occur strictly within the same cache_scope and manual corrections supersede prior outcomes

  @REQ-5
  Scenario: Promote confirmed outcome-joined records idempotently into CUE eval_cases with provenance
    Given confirmed outcome-joined telemetry records with source record IDs
    When promote-cases runs multiple times over the same records
    Then each promoted case ID appears at most once with provenance metadata in CUE eval_cases

  @REQ-6
  Scenario: Verify Quint model 0015 invariants with Apalache and reconcile TEP-3 vocabulary in GLOSSARY.md
    Given the extended Quint model 0015 and reconciled schemas/vocabulary.cue
    When Apalache checks inv_all and tau regenerates GLOSSARY.md
    Then Apalache reports NoError, every seeded defect violates its target invariant, and GLOSSARY.md stays in sync
