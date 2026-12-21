module causal_graph {
  pure val nodes = 0.to(5)
  pure val edges = tuples(nodes, nodes).filter(edge => edge._1 < edge._2)
  pure def downstream(start: Set[int], graph: Set[(int, int)]): Set[int] =
    1.to(5).fold(start, (seen, _) =>
      seen.union(graph.filter(edge => seen.contains(edge._1)).map(edge => edge._2)))
  pure def reachable(graph: Set[(int, int)]): Set[(int, int)] =
    nodes.fold(graph, (paths, k) => paths.union(tuples(nodes, nodes).filter(pair =>
      paths.contains((pair._1, k)) and paths.contains((k, pair._2)))))

  var graph: Set[(int, int)]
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

  action init = all {
    graph' = Set(), broken' = Set(), matches' = Set(), anchors' = Set(), verdictInput' = (0, 0), verdictBinding' = (0, 0),
  }
  action step = {
    nondet links = edges.powerset().oneOf()
    nondet failures = nodes.powerset().oneOf()
    nondet positions = 0.to(6).powerset().oneOf()
    nondet inputs = tuples(Set(0, 1), Set(0, 1)).oneOf()
    all {
      graph' = links, broken' = failures, matches' = positions,
      anchors' = anchor(positions, true),
      verdictInput' = inputs, verdictBinding' = bindVerdict(inputs, true),
    }
  }

  val inv_propagation = {
    val paths = reachable(graph)
    downstream(broken, graph) == broken.union(paths.filter(edge =>
      broken.contains(edge._1)).map(edge => edge._2))
  }
  val inv_acyclic = reachable(graph).forall(edge => edge._1 < edge._2)
  val inv_unique_anchor = if (matches.size() == 1) anchors == matches else (anchors.size() == 0)
  // The pair models the digest input under the legacy collision-free assumption.
  val inv_verdict_binding = tuples(Set(0, 1), Set(0, 1)).forall(edit =>
    (edit._1 != verdictInput._1 or edit._2 != verdictInput._2) implies bindVerdict(edit, true) != verdictBinding)
  val inv_defect_witnesses = {
    val chain = Set((0, 1), (1, 2))
    val weakCycle = Set((0, 1), (1, 0))
    val ranks = Map(0 -> 0, 1 -> 0)
    and {
      reachabilityWitness(chain),
      reachable(weakCycle).contains((0, 0)),
      weakCycle.forall(edge => ranks.get(edge._1) <= ranks.get(edge._2)),
      anchor(Set(1, 3), false) == Set(1),
      bindVerdict((0, 0), false) == bindVerdict((0, 1), false),
    }
  }

  pure def reachabilityWitness(chain: Set[(int, int)]): bool =
    reachable(chain).contains((0, 2)) and
      not(chain.filter(edge => edge._1 == 0).map(edge => edge._2).contains(2))

  val inv_all = inv_propagation and inv_acyclic and inv_unique_anchor and inv_verdict_binding and inv_defect_witnesses
}
