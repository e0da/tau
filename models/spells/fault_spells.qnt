// Shared pure helpers for the 3-part #FailureMode fault-containment pattern (#648).
//
// Each failure-mode proof demonstrates:
//   1. Unguarded defect action breaks a safety invariant.
//   2. Mitigated action preserves the safety invariant (`invariant_preserved`).
//   3. Mitigated action still reaches non-vacuous progress (`progress_reached`).

module fault_spells {
  /// Non-vacuous progress witness helper: returns true iff `goal_reached` holds
  /// under the mitigated fault scenario.
  pure def progress_reached(goal_reached: bool): bool =
    goal_reached

  /// Safety-preservation helper: returns true iff `safety_holds` remains true
  /// when `fault_injected` occurs (and unconditionally when no fault occurred).
  pure def invariant_preserved(fault_injected: bool, safety_holds: bool): bool =
    if (fault_injected) safety_holds else safety_holds

  run faultSpellsTest = all {
    assert(progress_reached(true)),
    assert(not(progress_reached(false))),
    assert(invariant_preserved(true, true)),
    assert(not(invariant_preserved(true, false))),
    assert(invariant_preserved(false, true)),
  }
}
