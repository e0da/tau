module config_precedence {
  pure def resolve(present: Set[int]): int =
    if (present.contains(4)) 4 else if (present.contains(3)) 3
    else if (present.contains(2)) 2 else if (present.contains(1)) 1 else 0

  pure def derivedValue(base: int, explicit: bool): int = if (explicit) 42 else base + 100

  var sources: Set[int]
  var taskA: Set[int]
  var taskB: Set[int]
  var resA: int
  var resB: int
  var derived: int
  var derivedOverride: bool

  action update(shared: Set[int], contextA: Set[int], contextB: Set[int],
                explicit: bool, winnerA: int, winnerB: int, value: int): bool = all {
    sources' = shared, taskA' = contextA, taskB' = contextB, derivedOverride' = explicit,
    resA' = winnerA, resB' = winnerB, derived' = value,
  }

  action init = update(Set(), Set(), Set(), false, 0, 0, 100)
  action step = {
    nondet shared = Set(1, 2, 3).powerset().oneOf()
    nondet contextA = Set(Set(), Set(4)).oneOf()
    nondet contextB = Set(Set(), Set(4)).oneOf()
    nondet explicit = Set(false, true).oneOf()
    val winnerA = resolve(shared.union(contextA))
    update(shared, contextA, contextB, explicit, winnerA, resolve(shared.union(contextB)),
      derivedValue(winnerA, explicit))
  }

  action step_defect_global_leak = {
    val contextA = taskA.union(Set(4))
    val leaked = resolve(sources.union(contextA))
    update(sources, contextA, taskB, derivedOverride, leaked, leaked, derivedValue(leaked, derivedOverride))
  }

  action step_defect_stale_default =
    update(sources, Set(4), taskB, false, resolve(sources.union(Set(4))), resB, derived)

  action step_defect_wrong_precedence =
    update(Set(1, 2), Set(), Set(), false, 1, 2, derivedValue(1, false))

  pure def highest(available: Set[int], winner: int): bool =
    available.contains(winner) and available.forall(rank => rank <= winner)

  val inv_precedence = highest(sources.union(taskA).union(Set(0)), resA)
  val inv_isolation = highest(sources.union(taskB).union(Set(0)), resB)
  val inv_coherence = if (derivedOverride) derived == 42 else derived - 100 == resA
  val inv_all = inv_precedence and inv_coherence and inv_isolation
}
