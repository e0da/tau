Feature: Publish a reviewable revision and collect merge evidence in parallel
  As a maintainer, I can review a published revision while CI and independent
  review run, so that I can give feedback immediately and merge only when
  the current stack meets its required checks and approvals.

  # Tau #854, Model 0026 review_lifecycle. Current CLI bindings are in pr-ready-gate.feature.
  Scenario: A current packet can make an upper draft Ready without CI or reviews
    Given the lifecycle witness "readyWithPendingOrRedChecksAndNoReviewsTest"
    When the Ready and merge transitions are evaluated
    Then the model permits Ready without reviews or green CI, rejects absent or stale packets, and blocks merge on pending or red CI

  Scenario: Reviews can finish before required CI
    Given the lifecycle witness "approvalsFirstTest"
    When the Ready and merge transitions are evaluated
    Then the model requires passing current checks before both approvals can authorize merge

  Scenario: Required CI can finish before the reviews
    Given the lifecycle witness "checksFirstTest"
    When the Ready and merge transitions are evaluated
    Then the model requires both current approvals, an eligible lower stack, and a mergeable PR

  Scenario: An amendment retains the prior reviews and needs current evidence
    Given the lifecycle witness "amendmentKeepsHistoryAndRequiresCurrentEvidenceTest"
    When the Ready and merge transitions are evaluated
    Then the model retains prior reviewed revisions and requires a current packet, checks and both approvals for merge

  Scenario: Missing, stale or contradictory required check evidence cannot authorize merge
    Given the lifecycle witness "wrongOrAmbiguousCheckEvidenceCannotMergeTest"
    When the Ready and merge transitions are evaluated
    Then the model rejects unknown requirements, a mismatched producer, definition, effective base or policy, and contradictory verdicts

  Scenario: Self-approval and unresolved feedback cannot authorize merge
    Given the lifecycle witness "authorAndOpenFeedbackCannotPassTheMergeGateTest"
    When the Ready and merge transitions are evaluated
    Then the model rejects an author quorum vote, an unresolved thread or decision, and an active change request

  Scenario: Ready requires validation of the current packet and its metadata
    Given the lifecycle witness "unvalidatedPacketCannotPublishTest"
    When the Ready and merge transitions are evaluated
    Then the model rejects absent, invalid and stale validation after a same-head edit until the current metadata is validated

  Scenario: Merge resolves current required checks and reuses proven equivalent evidence
    Given the lifecycle witness "obsoleteRequirementsCannotAuthorizeMergeTest"
    When the Ready and merge transitions are evaluated
    Then the model rejects obsolete requirement scope and old head-sensitive reports while accepting unchanged per-check inputs
