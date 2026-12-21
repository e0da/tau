module causal_graph {
  pure val nodes = 0.to(5)
  pure val edges = tuples(nodes, nodes).filter(edge => edge._1 < edge._2)
  pure def oneHop(seen: Set[int], graph: Set[(int, int)]): Set[int] =
    seen.union(graph.filter(edge => seen.contains(edge._1)).map(edge => edge._2))

  pure def downstream(start: Set[int], graph: Set[(int, int)]): Set[int] =
    1.to(5).fold(start, (seen, _) => oneHop(seen, graph))
  pure def reachable(graph: Set[(int, int)]): Set[(int, int)] =
    nodes.fold(graph, (paths, k) => paths.union(tuples(nodes, nodes).filter(pair =>
      paths.contains((pair._1, k)) and paths.contains((k, pair._2)))))

  var graph: Set[(int, int)]
  var propagated: Set[int]
  var broken: Set[int]
  var matches: Set[int]
  var anchors: Set[int]
  var verdictInput: (int, int)
  var verdictBinding: (int, int)

  pure def bindVerdict(input: (int, int), includeQuotes: bool): (int, int) =
    (input._1, if (includeQuotes) input._2 else 0)

  pure def anchor(positions: Set[int], requireUnique: bool): Set[int] =
    if (positions.size() == 1 or not(requireUnique))
      positions.filter(p => positions.forall(q => p <= q))
    else Set()

  action update(links: Set[(int, int)], failures: Set[int], affected: Set[int],
                positions: Set[int], selected: Set[int], inputs: (int, int),
                binding: (int, int)): bool = all {
    graph' = links, broken' = failures, propagated' = affected,
    matches' = positions, anchors' = selected, verdictInput' = inputs, verdictBinding' = binding,
  }

  action init = update(Set(), Set(), Set(), Set(), Set(), (0, 0), (0, 0))

  action step = {
    nondet early = edges.filter(edge => edge._1 < 2).powerset().oneOf()
    nondet late = edges.filter(edge => edge._1 >= 2).powerset().oneOf()
    val links = early.union(late)
    nondet failures = nodes.powerset().oneOf()
    nondet positions = 0.to(6).powerset().oneOf()
    nondet inputs = tuples(Set(0, 1), Set(0, 1)).oneOf()
    update(links, failures, downstream(failures, links), positions, anchor(positions, true),
      inputs, bindVerdict(inputs, true))
  }

  action step_defect_one_hop = {
    val chain = Set((0, 1), (1, 2))
    val failures = Set(0)
    update(chain, failures, oneHop(failures, chain), matches, anchors, verdictInput, verdictBinding)
  }
  action step_defect_cycle =
    update(Set((0, 1), (1, 0)), Set(), Set(), matches, anchors, verdictInput, verdictBinding)
  action step_defect_ambiguous_anchor =
    update(graph, broken, propagated, Set(1, 3), anchor(Set(1, 3), false), verdictInput, verdictBinding)
  action step_defect_missing_quote =
    update(graph, broken, propagated, matches, anchors, (0, 1), bindVerdict((0, 1), false))

  val inv_propagation = {
    val paths = reachable(graph)
    propagated == broken.union(paths.filter(edge =>
      broken.contains(edge._1)).map(edge => edge._2))
  }
  val inv_acyclic = reachable(graph).forall(edge => edge._1 != edge._2)
  val inv_unique_anchor = if (matches.size() == 1) anchors == matches else (anchors.size() == 0)
  // The pair models the digest input under the legacy collision-free assumption.
  val inv_verdict_binding = tuples(Set(0, 1), Set(0, 1)).forall(edit =>
    (edit._1 != verdictInput._1 or edit._2 != verdictInput._2) implies bindVerdict(edit, true) != verdictBinding)
  val inv_all = inv_propagation and inv_acyclic and inv_unique_anchor and inv_verdict_binding
}
