Feature: Declarative Classifier and Self-Review Classifier Ladder
  As a maintainer, I can run declarative calibrated classifiers inside a
  deterministic-first self-review ladder bound to the exact PR head SHA,
  so that high-confidence rule checks block reliably while uncertain or
  offline runs degrade safely without false passes.

  Scenario: Confident prediction is accepted without abstention
    Given a declarative classifier task with min_confidence 0.80 and abstain_label "abstain"
    When the classifier predicts label "violation" with max_prob 0.94
    Then the decision is not abstained
    And the predicted label is "violation"

  Scenario: Uncertain prediction abstains to abstain_label
    Given a declarative classifier task with min_confidence 0.80 and abstain_label "abstain"
    When the classifier predicts label "violation" with max_prob 0.62
    Then the decision is abstained
    And the predicted label is "abstain"

  Scenario: Fallback router delegates below route_threshold
    Given a declarative classifier task with route_threshold 0.85
    When the primary classifier returns max_prob 0.72
    Then fallback delegation is triggered

  Scenario: Calibrated blocking rung blocks on confident violation
    Given a classifier rung calibrated with precision 0.97 and recall 0.96 against bar 0.95
    And deterministic rungs have passed
    When the classifier rung returns a confident violation
    Then the rung blocks the ladder

  Scenario: Uncalibrated or below-bar rung runs strictly in advisory mode
    Given a classifier rung with precision 0.91 and recall 0.96 against bar 0.95
    And deterministic rungs have passed
    When the classifier rung returns a confident violation
    Then the rung runs in advisory mode and does not block

  Scenario: Calibrated blocking rung that abstains advises and escalates without blocking
    Given a classifier rung calibrated with precision 0.98 and recall 0.97 against bar 0.95
    And deterministic rungs have passed
    When the classifier rung abstains on an uncertain diff
    Then the rung does not block
    And the rung emits an advisory warning and escalates to cold review

  Scenario: Deterministic rung failure halts before invoking classifier rungs
    Given a ladder with deterministic rungs followed by classifier rungs
    When a deterministic rung fails
    Then the ladder halts with failure
    And zero classifier rungs are invoked

  Scenario: Content-hash cache hit skips re-invocation and misses on diff or rule change
    Given a cached evaluation for content_hash "sha-a", rule_hash "rule-1", and cache_scope "public"
    When the ladder evaluates content_hash "sha-a", rule_hash "rule-1", and cache_scope "public"
    Then the cache hits and skips classifier invocation
    When the ladder evaluates content_hash "sha-b", rule_hash "rule-1", and cache_scope "public"
    Then the cache misses and invokes the classifier
    When the ladder evaluates content_hash "sha-a", rule_hash "rule-2", and cache_scope "public"
    Then the cache misses and invokes the classifier

  Scenario: Cache scope partitions never cross-contaminate
    Given a cached evaluation for content_hash "sha-a", rule_hash "rule-1", and cache_scope "private:ring-a"
    When the ladder evaluates content_hash "sha-a", rule_hash "rule-1", and cache_scope "public"
    Then the cache misses and never returns the private partition entry
    When the ladder evaluates content_hash "sha-a", rule_hash "rule-1", and cache_scope "principal"
    Then the cache misses and never returns the private partition entry

  Scenario: Unavailable classifier backend keeps deterministic rungs fail-closed and never claims passed
    Given the local classifier backend is unavailable
    And deterministic rungs have passed
    When tau gate ladder run executes
    Then deterministic rungs remain fail-closed
    And classifier rungs report status "unavailable"
    And the ladder never reports "passed"

  Scenario: tau pr ready refuses stale ladder pass from an older head SHA
    Given the latest green ladder run was recorded for head SHA "aaa1111"
    And the current PR head SHA is "bbb2222"
    When tau pr ready runs on the PR
    Then tau pr ready refuses the transition with a stale-ladder error

  Scenario: tau pr ready allows an exact current head SHA green ladder
    Given the latest green ladder run was recorded for head SHA "bbb2222" with zero unavailable required rungs
    And the current PR head SHA is "bbb2222"
    When tau pr ready runs on the PR
    Then tau pr ready allows the transition
