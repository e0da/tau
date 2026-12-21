module software_channels {
  pure def resolve(present: Set[int], contextFirst: bool): int =
    if (contextFirst and present.contains(3)) 3 else if (present.contains(2)) 2
    else if (present.contains(3)) 3
    else if (present.contains(1)) 1 else 0

  var overrides: Set[int]
  action init = overrides' = Set()
  action step = {
    nondet selected = Set(1, 2, 3).powerset().oneOf()
    overrides' = selected
  }

  val inv_precedence = {
    val source = resolve(overrides, true)
    val available = overrides.union(Set(0))
    available.contains(source) and available.forall(rank => rank <= source)
  }
  pure val inheritance = Set((3, 2), (2, 1), (1, 0))
  val inv_acyclic = inheritance.forall(edge => edge._1 > edge._2)
  val inv_defect_witnesses = resolve(Set(2, 3), false) != 3
  val inv_all = inv_precedence and inv_acyclic and inv_defect_witnesses
}
