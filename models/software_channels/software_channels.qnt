module software_channels {
  pure val channels = Set("alpha", "beta", "stable")
  pure val inheritance = Set(("alpha", "beta"), ("beta", "stable"))
  pure val priority = Map("context" -> 3, "alpha" -> 2, "beta" -> 1, "stable" -> 0)

  var edges: Set[(str, str)]
  var present: Set[str]
  var source: str

  pure def reachable(graph: Set[(str, str)]): Set[(str, str)] =
    channels.fold(graph, (paths, via) => paths.union(tuples(channels, channels).filter(pair =>
      paths.contains((pair._1, via)) and paths.contains((via, pair._2)))))

  pure def resolve(available: Set[str]): str =
    if (available.contains("context")) "context"
    else if (available.contains("alpha")) "alpha"
    else if (available.contains("beta")) "beta"
    else "stable"

  action update(graph: Set[(str, str)], available: Set[str], winner: str): bool = all {
    edges' = graph, present' = available, source' = winner,
  }

  action init = update(inheritance, Set("stable"), "stable")
  action step = {
    nondet overrides = Set("context", "alpha", "beta").powerset().oneOf()
    nondet graph = inheritance.powerset().oneOf()
    val candidates = reachable(graph).filter(edge => edge._1 == "alpha").map(edge => edge._2)
      .union(Set("alpha", "context"))
    val available = overrides.intersect(candidates).union(Set("stable"))
    update(graph, available, resolve(available))
  }

  action step_defect_cycle = update(edges.union(Set(("stable", "alpha"))), present, source)
  action step_defect_alpha_before_context =
    update(inheritance, Set("context", "alpha", "stable"), "alpha")

  val inv_acyclic = reachable(edges).forall(pair => pair._1 != pair._2)
  val inv_precedence = present.contains(source) and
    present.forall(candidate => priority.get(candidate) <= priority.get(source))
  val inv_all = inv_precedence and inv_acyclic
}
