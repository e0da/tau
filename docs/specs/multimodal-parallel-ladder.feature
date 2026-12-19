Feature: Multimodal Parallel Classifier Ladder and Stage-Substance Gate
  As a maintainer, I can run tau classify, tau gate ladder, tau pr ready, and
  tau spine check against a native multimodal /v1/systemone server with bounded
  parallel per-file PR classification and mechanical stage-substance checks, so
  that text and vision classifiers are verified on real artifacts without fake-only
  passes.

  @REQ-1 @REQ-2
  Scenario: Evaluate noul, choice, and score questions over /v1/systemone
    Given a native /v1/systemone classifier task with noul, choice, and score primitives
    When tau classify posts the state and questions to POST /v1/systemone
    Then noul returns p_yes in [0, 1]
    And choice and score return probability vectors summing to 1.0 with abstention bounds preserved

  @live @REQ-1 @REQ-3 @REQ-9
  Scenario: Classify real PR scope-hedging fixtures in a multi-question /v1/systemone bundle against live qev serve
    Given a live qev serve endpoint configured via TAU_LIVE_SYSTEMONE_URL
    And the 16 real PR scope-hedging fixtures from config/classifiers/scope_hedging.cue
    When tau gate ladder evaluates a multi-question /v1/systemone bundle over each shared fixture state
    Then every declared question is returned in exact declared order
    And measured precision, recall, ECE/Brier, and per-request latency are recorded

  @live @REQ-1 @REQ-7 @REQ-9
  Scenario: Evaluate real dashboard PNG screenshot and caption via multimodal /v1/systemone
    Given a live multimodal qev serve endpoint configured via TAU_LIVE_SYSTEMONE_URL
    And real PNG screenshots from docs/assets/dashboard-demo/ paired with matching and mismatched captions
    When screenshot_caption evaluates each image and caption via POST /v1/systemone with <image:0> media
    Then calibrated noul verdicts and latency metrics are recorded on the real PNG fixtures

  @REQ-4
  Scenario: Refuse classification when GET /v1/models is unreachable or serves a different model than expected_model
    Given a classifier rung pinned to expected_model "OneJev1.6-4B"
    When GET /v1/models is unreachable or serves "OneJev1.6-9B"
    Then the rung reports status "unavailable" or "wrong_model"
    And the rung never reports "passed"

  @REQ-5
  Scenario: Batch evaluation bounds in-flight requests to max_concurrency and preserves input order
    Given a batch of 6 classification items with max_concurrency 2
    When the batch executes against a concurrent /v1/systemone server with variable latency
    Then peak in-flight requests never exceed 2
    And emitted results match the exact input item order

  @REQ-6
  Scenario: TEP-8 inference_server role renders qev serve command and verifies /v1/models without overlay names
    Given the generic TEP-8 role hosts/roles/inference_server/ parameterized with overlay data
    When the role is planned and rendered
    Then it invokes qev serve --gguf with a /v1/models health check
    And the role contains zero overlay or personal host names

  @REQ-7
  Scenario: Advisory screenshot_caption rung remains non-blocking below 0.95 precision/recall and promotes only when both bars pass
    Given the screenshot_caption vision rung configured with blocking false
    When measured precision is 0.92 and recall is 0.97
    Then the rung remains strictly advisory and does not block
    When measured precision is 0.96 and recall is 0.96 on a calibrated rung
    Then the rung satisfies the promotion bar

  @REQ-8
  Scenario: tau pr ready rejects UI PR without inline visual evidence and accepts UI PR with inline screenshot or video
    Given a pull request touching UI surface files
    When tau pr ready checks a PR body with no inline image or video evidence
    Then tau pr ready refuses readiness with a visual-evidence error
    When tau pr ready checks a PR body containing inline screenshot or video evidence
    Then the visual-evidence check passes

  @REQ-10
  Scenario: tau spine check fails RED on stack #574 unsourced/fake-only artifacts and passes GREEN on #583 artifacts
    Given the repository's docs/specs/classifier-ladder.md and docs/specs/classifier-ladder.feature
    When tau spine check evaluates them
    Then the check fails RED reporting missing sourced requirements and zero real-system scenarios
    Given docs/specs/multimodal-parallel-ladder.md and docs/specs/multimodal-parallel-ladder.feature
    When tau spine check evaluates them
    Then the check passes GREEN reporting "none" unsourced requirements and named @live scenarios

  @live @REQ-3 @REQ-5 @REQ-11
  Scenario: Classify each file patch of a real merged tau PR in parallel and route low-confidence files to review
    Given a live qev serve endpoint configured via TAU_LIVE_SYSTEMONE_URL
    And the 17 file patches of real merged PR e0da/tau#582
    When tau classify pr 582 runs bounded parallel multi-question /v1/systemone bundles (change_kind, needs_test, risk)
    Then results are emitted in exact PR file order with in_flight <= max_concurrency
    And every abstained, low-confidence, or high-risk file is routed to human review
