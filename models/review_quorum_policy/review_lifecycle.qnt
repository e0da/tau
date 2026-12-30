module review_lifecycle {
  import review_quorum_policy.* from "./review_quorum_policy"

  type CheckInput = {
    check: str,
    producer: str,
    definition: int,
    inputs: int,
    effective_base: int,
    policy: int
  }

  type CheckVerdict = { input: CheckInput, passed: bool }

  type MergeEvidence = {
    required: Set[CheckInput],
    reported: Set[CheckVerdict],
    requirements_verified: bool,
    mergeable: bool,
    lower_layers_eligible: bool
  }

  pure def current_packet(st: PrState, packet_head: int): bool =
    st.head_id > 0 and packet_head == st.head_id

  pure def can_publish_ready(st: PrState, packet_head: int): bool =
    st.status == "draft" and current_packet(st, packet_head)

  action publish_ready(packet_head: int): bool = all {
    can_publish_ready(pr, packet_head),
    pr' = { ...pr, status: "ready", was_ready: true }
  }

  pure def all_current_checks_pass(evidence: MergeEvidence): bool = all {
    evidence.requirements_verified,
    evidence.required.forall(input => all {
      evidence.reported.contains({ input: input, passed: true }),
      not(evidence.reported.contains({ input: input, passed: false }))
    })
  }

  pure def can_merge(st: PrState, packet_head: int, evidence: MergeEvidence): bool = all {
    st.status == "ready",
    current_packet(st, packet_head),
    all_current_checks_pass(evidence),
    has_disjoint_merge_quorum(st),
    st.open_threads == 0,
    st.unresolved_decisions == 0,
    not(has_active_changes_requested(st)),
    evidence.mergeable,
    evidence.lower_layers_eligible
  }

  pure val required_check: CheckInput = {
    check: "test", producer: "trusted", definition: 1, inputs: 1, effective_base: 1, policy: 1
  }

  pure val pending: MergeEvidence = {
    required: Set(required_check), reported: Set(),
    requirements_verified: true, mergeable: true, lower_layers_eligible: true
  }

  pure val green: MergeEvidence = {
    ...pending, reported: Set({ input: required_check, passed: true })
  }

  pure val red: MergeEvidence = {
    ...pending, reported: Set({ input: required_check, passed: false })
  }

  run readyWithPendingOrRedChecksAndNoReviewsTest =
    init.then(open_draft_pr("integrator_bot", 0, false))
      .expect(not(can_publish_ready(pr, 0)) and not(can_publish_ready(pr, 2)))
      .expect(can_publish_ready(pr, 1))
      .then(publish_ready(1))
      .expect(pr.status == "ready" and pr.reviews.keys().size() == 0)
      .expect(not(can_merge(pr, 1, pending)) and not(can_merge(pr, 1, red)))

  run approvalsFirstTest =
    init.then(open_draft_pr("integrator_bot", 0, false)).then(publish_ready(1))
      .then(reviewer_approve("bot_r1")).then(reviewer_approve("human_1"))
      .expect(not(can_merge(pr, 1, pending)) and not(can_merge(pr, 1, red)))
      .expect(can_merge(pr, 1, green))

  run checksFirstTest =
    init.then(open_draft_pr("integrator_bot", 0, false)).then(publish_ready(1))
      .expect(not(can_merge(pr, 1, green)))
      .then(reviewer_approve("bot_r1")).expect(not(can_merge(pr, 1, green)))
      .then(reviewer_approve("human_1")).expect(can_merge(pr, 1, green))
      .expect(not(can_merge({
        ...pr, reviews: pr.reviews.put("bot_r1", { head_id: 0, verdict: "APPROVED" })
      }, 1, green)))
      .expect(not(can_merge(pr, 1, { ...green, lower_layers_eligible: false })))
      .expect(not(can_merge(pr, 1, { ...green, mergeable: false })))

  run amendmentKeepsHistoryAndRequiresCurrentEvidenceTest =
    init.then(open_draft_pr("integrator_bot", 0, false)).then(publish_ready(1))
      .then(reviewer_approve("bot_r1")).then(reviewer_approve("human_1"))
      .expect(not(can_merge(pr, 1, red)))
      .then(push_fixup_commit)
      .expect(pr.reviewed_heads.contains(1) and pr.retained_heads.contains(1))
      .expect(not(can_merge(pr, 1, green)))
      .expect(not(can_merge(pr, 2, { ...green, required: Set({ ...required_check, inputs: 2 }) })))
      .then(reviewer_approve("bot_r1")).then(reviewer_approve("human_1"))
      .expect(not(can_merge(pr, 2, { ...green, required: Set({ ...required_check, inputs: 2 }) })))
      .expect(can_merge(pr, 2, {
        ...green,
        required: Set({ ...required_check, inputs: 2 }),
        reported: Set({ input: { ...required_check, inputs: 2 }, passed: true })
      }))

  run wrongOrAmbiguousCheckEvidenceCannotMergeTest =
    init.then(open_draft_pr("integrator_bot", 0, false)).then(publish_ready(1))
      .then(reviewer_approve("bot_r1")).then(reviewer_approve("human_1"))
      .expect(not(can_merge(pr, 1, { ...green, requirements_verified: false })))
      .expect(not(can_merge(pr, 1, { ...green, required: Set({ ...required_check, producer: "foreign" }) })))
      .expect(not(can_merge(pr, 1, { ...green, required: Set({ ...required_check, definition: 2 }) })))
      .expect(not(can_merge(pr, 1, { ...green, required: Set({ ...required_check, effective_base: 2 }) })))
      .expect(not(can_merge(pr, 1, { ...green, required: Set({ ...required_check, policy: 2 }) })))
      .expect(not(can_merge(pr, 1, { ...green, reported: green.reported.union(red.reported) })))

  run authorAndOpenFeedbackCannotPassTheMergeGateTest =
    init.then(open_draft_pr("human_1", 0, false)).then(publish_ready(1))
      .then(reviewer_approve("bot_r1"))
      .expect(not(can_merge({
        ...pr, reviews: pr.reviews.put("human_1", { head_id: 1, verdict: "APPROVED" })
      }, 1, green)))
      .then(reviewer_approve("human_2")).expect(can_merge(pr, 1, green))
      .expect(not(can_merge({ ...pr, open_threads: 1 }, 1, green)))
      .expect(not(can_merge({ ...pr, unresolved_decisions: 1 }, 1, green)))
      .then(reviewer_request_changes("bot_r2"))
      .expect(not(can_merge({ ...pr, open_threads: 0 }, 1, green)))
}
