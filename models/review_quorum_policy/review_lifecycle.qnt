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

  type PacketIdentity = { head: int, metadata: int }
  type RequirementScope = { head: int, effective_base: int, policy: int, definition: int }
  type MergeEvidence = {
    resolved_for: Set[RequirementScope],
    reported: Set[CheckVerdict],
    mergeable: bool,
    lower_layers_eligible: bool
  }
  type Lifecycle = {
    metadata: int,
    validated_packets: Set[PacketIdentity],
    effective_base: int,
    policy: int,
    check_definition: int
  }

  var lifecycle: Lifecycle

  pure def packet_identity(st: PrState, ctx: Lifecycle): PacketIdentity =
    { head: st.head_id, metadata: ctx.metadata }

  pure def current_packet(st: PrState, ctx: Lifecycle): bool =
    st.head_id > 0 and ctx.validated_packets.contains(packet_identity(st, ctx))

  pure def can_publish_ready(st: PrState, ctx: Lifecycle): bool =
    st.status == "draft" and current_packet(st, ctx)

  action initialize = all {
    init,
    lifecycle' = { metadata: 1, validated_packets: Set(), effective_base: 1, policy: 1, check_definition: 1 }
  }

  action without_metadata_change(change: bool): bool = all {
    change,
    lifecycle' = lifecycle
  }

  // The validator event receives the outcome for the captured title, body, and scope.
  action validate_packet(captured: PacketIdentity, valid: bool): bool = all {
    pr.status == "draft" or pr.status == "ready",
    pr' = pr,
    lifecycle' = {
      ...lifecycle,
      validated_packets:
        if (captured != packet_identity(pr, lifecycle)) lifecycle.validated_packets
        else if (valid) Set(captured)
        else Set()
    }
  }

  action edit_packet_metadata = all {
    pr' = pr,
    lifecycle' = { ...lifecycle, metadata: lifecycle.metadata + 1 }
  }

  action publish_ready: bool = without_metadata_change(all {
    can_publish_ready(pr, lifecycle),
    pr' = { ...pr, status: "ready", was_ready: true }
  })

  pure def requirement_scope(st: PrState, ctx: Lifecycle): RequirementScope =
    { head: st.head_id, effective_base: ctx.effective_base, policy: ctx.policy, definition: ctx.check_definition }

  pure def required_checks(scope: RequirementScope): Set[CheckInput] = Set(
    {
      check: "test", producer: "trusted", definition: scope.definition,
      inputs: scope.head, effective_base: scope.effective_base, policy: scope.policy
    },
    {
      check: "lint", producer: "trusted", definition: scope.definition,
      inputs: 1, effective_base: 0, policy: scope.policy
    }
  )

  pure def all_current_checks_pass(scope: RequirementScope, evidence: MergeEvidence): bool = all {
    evidence.resolved_for == Set(scope),
    required_checks(scope).forall(input => all {
      evidence.reported.contains({ input: input, passed: true }),
      not(evidence.reported.contains({ input: input, passed: false }))
    })
  }

  pure def can_merge(st: PrState, ctx: Lifecycle, evidence: MergeEvidence): bool = all {
    st.status == "ready",
    current_packet(st, ctx),
    all_current_checks_pass(requirement_scope(st, ctx), evidence),
    has_disjoint_merge_quorum(st),
    st.open_threads == 0,
    st.unresolved_decisions == 0,
    not(has_active_changes_requested(st)),
    evidence.mergeable,
    evidence.lower_layers_eligible
  }

  pure val original_scope: RequirementScope = { head: 1, effective_base: 1, policy: 1, definition: 1 }

  pure val pending: MergeEvidence = {
    resolved_for: Set(original_scope), reported: Set(),
    mergeable: true, lower_layers_eligible: true
  }

  pure val green: MergeEvidence = {
    ...pending, reported: required_checks(original_scope).map(input => ({ input: input, passed: true }))
  }

  pure val red: MergeEvidence = {
    ...pending, reported: required_checks(original_scope).map(input => ({ input: input, passed: false }))
  }

  action draft_by(author: str): bool = without_metadata_change(open_draft_pr(author, 0, false))
  action valid_current_packet = validate_packet(packet_identity(pr, lifecycle), true)
  action approve_as(reviewer: str): bool = without_metadata_change(reviewer_approve(reviewer))

  run unvalidatedPacketCannotPublishTest =
    initialize.then(draft_by("integrator_bot"))
      .expect(not(can_publish_ready(pr, lifecycle)))
      .then(validate_packet(packet_identity(pr, lifecycle), false))
      .expect(not(can_publish_ready(pr, lifecycle)))
      .then(valid_current_packet).expect(can_publish_ready(pr, lifecycle))
      .then(validate_packet({ head: 1, metadata: 2 }, true))
      .then(edit_packet_metadata).expect(not(can_publish_ready(pr, lifecycle)))
      .then(validate_packet({ head: 1, metadata: 1 }, true))
      .expect(not(can_publish_ready(pr, lifecycle)))
      .then(valid_current_packet).then(publish_ready)
      .expect(pr.status == "ready")

  run readyWithPendingOrRedChecksAndNoReviewsTest =
    initialize.then(draft_by("integrator_bot")).then(valid_current_packet)
      .then(publish_ready)
      .expect(pr.status == "ready" and pr.reviews.keys().size() == 0)
      .expect(not(can_merge(pr, lifecycle, pending)) and not(can_merge(pr, lifecycle, red)))

  run approvalsFirstTest =
    initialize.then(draft_by("integrator_bot")).then(valid_current_packet).then(publish_ready)
      .then(approve_as("bot_r1")).then(approve_as("human_1"))
      .expect(not(can_merge(pr, lifecycle, pending)) and not(can_merge(pr, lifecycle, red)))
      .expect(can_merge(pr, lifecycle, green))

  run checksFirstTest =
    initialize.then(draft_by("integrator_bot")).then(valid_current_packet).then(publish_ready)
      .expect(not(can_merge(pr, lifecycle, green)))
      .then(approve_as("bot_r1")).expect(not(can_merge(pr, lifecycle, green)))
      .then(approve_as("human_1")).expect(can_merge(pr, lifecycle, green))
      .expect(not(can_merge({
        ...pr, reviews: pr.reviews.put("bot_r1", { head_id: 0, verdict: "APPROVED" })
      }, lifecycle, green)))
      .expect(not(can_merge(pr, lifecycle, { ...green, lower_layers_eligible: false })))
      .expect(not(can_merge(pr, lifecycle, { ...green, mergeable: false })))

  run amendmentKeepsHistoryAndRequiresCurrentEvidenceTest =
    initialize.then(draft_by("integrator_bot")).then(valid_current_packet).then(publish_ready)
      .then(approve_as("bot_r1")).then(approve_as("human_1"))
      .expect(not(can_merge(pr, lifecycle, red)))
      .then(without_metadata_change(push_fixup_commit))
      .expect(pr.reviewed_heads.contains(1) and pr.retained_heads.contains(1))
      .expect(not(current_packet(pr, lifecycle)))
      .then(valid_current_packet)
      .expect(not(can_merge(pr, lifecycle, green)))

  run obsoleteRequirementsCannotAuthorizeMergeTest =
    initialize.then(draft_by("integrator_bot")).then(valid_current_packet).then(publish_ready)
      .then(without_metadata_change(push_fixup_commit)).then(valid_current_packet)
      .then(approve_as("bot_r1")).then(approve_as("human_1"))
      .expect(all {
        not(can_merge(pr, lifecycle, green)),
        not(can_merge(pr, lifecycle, { ...green, resolved_for: Set(requirement_scope(pr, lifecycle)) })),
        val scope = requirement_scope(pr, lifecycle)
        val fresh = required_checks(scope).filter(input => input.check == "test")
        val reused = green.reported.filter(report => report.input.check == "lint")
        can_merge(pr, lifecycle, {
          ...green, resolved_for: Set(scope),
          reported: reused.union(fresh.map(input => ({ input: input, passed: true })))
        })
      })

  run wrongOrAmbiguousCheckEvidenceCannotMergeTest =
    initialize.then(draft_by("integrator_bot")).then(valid_current_packet).then(publish_ready)
      .then(approve_as("bot_r1")).then(approve_as("human_1"))
      .expect(not(can_merge(pr, lifecycle, { ...green, resolved_for: Set() })))
      .expect(not(can_merge(pr, lifecycle, {
        ...green, reported: green.reported.map(report => ({
          ...report, input: { ...report.input, producer: "foreign" }
        }))
      })))
      .expect(not(can_merge(pr, { ...lifecycle, check_definition: 2 }, green)))
      .expect(not(can_merge(pr, { ...lifecycle, effective_base: 2 }, green)))
      .expect(not(can_merge(pr, { ...lifecycle, policy: 2 }, green)))
      .expect(not(can_merge(pr, lifecycle, { ...green, reported: green.reported.union(red.reported) })))

  run authorAndOpenFeedbackCannotPassTheMergeGateTest =
    initialize.then(draft_by("human_1")).then(valid_current_packet).then(publish_ready)
      .then(approve_as("bot_r1"))
      .expect(not(can_merge({
        ...pr, reviews: pr.reviews.put("human_1", { head_id: 1, verdict: "APPROVED" })
      }, lifecycle, green)))
      .then(approve_as("human_2")).expect(can_merge(pr, lifecycle, green))
      .expect(not(can_merge({ ...pr, open_threads: 1 }, lifecycle, green)))
      .expect(not(can_merge({ ...pr, unresolved_decisions: 1 }, lifecycle, green)))
      .then(without_metadata_change(reviewer_request_changes("bot_r2")))
      .expect(not(can_merge({ ...pr, open_threads: 0 }, lifecycle, green)))
}
