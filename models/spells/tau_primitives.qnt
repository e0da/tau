// Shared tau domain primitives aligned 1-to-1 with schemas/vocabulary.cue (#648).
//
// Provides canonical sum types and pure combinators for 3-valued verdicts (K_3),
// OntoClean store roles/scopes, PR review verdicts, change kinds, leases,
// compare-and-set revisions, and monotonic sequences.

module tau_primitives {
  /// Three-valued verdict under Strong Kleene (K_3) logic.
  type Verdict3 =
    | Pass
    | Fail
    | Abstain

  /// OntoClean store role aligned with schemas/vocabulary.cue `store` primitive.
  type StoreRole =
    | Owner
    | Mirror
    | Cache
    | Outbox

  /// Visibility and durability scope of a store.
  type StoreScope =
    | ProcessScope
    | MachineScope
    | FleetScope

  /// Pull request review verdict.
  type ReviewVerdict =
    | Approved
    | ChangesRequested
    | Commented
    | Dismissed

  /// Classification of a diff or commit change kind.
  type ChangeKind =
    | NoChange
    | NoCodeChange
    | TrivialRebase
    | Rework

  /// Strong Kleene (K_3) conjunction: Fail dominates, Pass is identity, else Abstain.
  pure def k3_and(a: Verdict3, b: Verdict3): Verdict3 =
    match a {
      | Fail => Fail
      | Pass => b
      | Abstain =>
        match b {
          | Fail => Fail
          | _ => Abstain
        }
    }

  /// Strong Kleene (K_3) disjunction: Pass dominates, Fail is identity, else Abstain.
  pure def k3_or(a: Verdict3, b: Verdict3): Verdict3 =
    match a {
      | Pass => Pass
      | Fail => b
      | Abstain =>
        match b {
          | Pass => Pass
          | _ => Abstain
        }
    }

  /// Strong Kleene (K_3) negation: flips Pass/Fail and preserves Abstain.
  pure def k3_not(a: Verdict3): Verdict3 =
    match a {
      | Pass => Fail
      | Fail => Pass
      | Abstain => Abstain
    }

  /// Return true iff a lease expiring at `lease_expires_at` can be reclaimed at `now`.
  pure def can_reclaim_lease(now: int, lease_expires_at: int): bool =
    now >= lease_expires_at

  /// Return true iff a compare-and-set (CAS) write expecting `expected_rev` succeeds at `current_rev`.
  pure def cas_succeeds(current_rev: int, expected_rev: int): bool =
    current_rev == expected_rev

  /// Return true iff `next_seq` strictly advances `prev_seq`.
  pure def is_monotonic_advance(prev_seq: int, next_seq: int): bool =
    next_seq > prev_seq

  run k3TruthTablesTest = all {
    assert(k3_and(Pass, Pass) == Pass),
    assert(k3_and(Pass, Abstain) == Abstain),
    assert(k3_and(Abstain, Pass) == Abstain),
    assert(k3_and(Fail, Abstain) == Fail),
    assert(k3_and(Abstain, Fail) == Fail),
    assert(k3_and(Fail, Pass) == Fail),

    assert(k3_or(Fail, Fail) == Fail),
    assert(k3_or(Fail, Abstain) == Abstain),
    assert(k3_or(Abstain, Fail) == Abstain),
    assert(k3_or(Pass, Abstain) == Pass),
    assert(k3_or(Abstain, Pass) == Pass),
    assert(k3_or(Pass, Fail) == Pass),

    assert(k3_not(Pass) == Fail),
    assert(k3_not(Fail) == Pass),
    assert(k3_not(Abstain) == Abstain),
  }

  run leaseCasMonotonicTest = all {
    assert(not(can_reclaim_lease(9, 10))),
    assert(can_reclaim_lease(10, 10)),
    assert(can_reclaim_lease(11, 10)),

    assert(cas_succeeds(4, 4)),
    assert(not(cas_succeeds(5, 4))),

    assert(is_monotonic_advance(1, 2)),
    assert(not(is_monotonic_advance(2, 2))),
    assert(not(is_monotonic_advance(3, 2))),
  }
}
