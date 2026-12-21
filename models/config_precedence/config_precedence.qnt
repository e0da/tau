module config_precedence {
  pure def resolve(present: Set[int], envFirst: bool): int =
    if (present.contains(4)) 4 else if (present.contains(3)) 3
    else if (envFirst and present.contains(2)) 2
    else if (present.contains(1)) 1 else if (present.contains(2)) 2 else 0

  pure def derivedValue(base: int, explicit: bool): int = if (explicit) 42 else base + 100

  var sources: Set[int]
  var taskA: Set[int]
  var taskB: Set[int]
  var derivedOverride: bool

  action init = all {
    sources' = Set(), taskA' = Set(), taskB' = Set(), derivedOverride' = false,
  }
  action step = {
    nondet shared = Set(1, 2, 3).powerset().oneOf()
    nondet contextA = Set(Set(), Set(4)).oneOf()
    nondet contextB = Set(Set(), Set(4)).oneOf()
    nondet explicit = Set(false, true).oneOf()
    all {
      sources' = shared, taskA' = contextA, taskB' = contextB, derivedOverride' = explicit,
    }
  }

  val baseA = resolve(sources.union(taskA), true)
  val baseB = resolve(sources.union(taskB), true)
  val derived = derivedValue(baseA, derivedOverride)
  val inv_precedence = {
    val available = sources.union(taskA).union(Set(0))
    available.contains(baseA) and available.forall(rank => rank <= baseA)
  }
  val inv_coherence = if (derivedOverride) derived == 42 else derived - 100 == baseA
  val inv_isolation = (taskB.size() == 0) implies baseB == resolve(sources, true)
  val inv_defect_witnesses = and {
    resolve(Set(1, 2), false) != 2,
    derivedValue(resolve(Set(), true), false) != derivedValue(resolve(Set(4), true), false),
    resolve(Set(4), true) != resolve(Set(), true),
  }
  val inv_all = inv_precedence and inv_coherence and inv_isolation and inv_defect_witnesses
}
